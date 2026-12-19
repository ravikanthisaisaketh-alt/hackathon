"""Predictive Resource Allocation (9.4 #8) — extends the pairwise hospital redistribution (agents/resources.py) to a
state-wide recommender that decides for MANY districts at once.

Two questions, both answered from the latest pipeline run (stored risk, demand and stock), with no pipeline re-run:

1. LIMITED-BUDGET DEPLOYMENT. "We have N medical teams and M supply units — where should they go?"
   Each district gets a PRIORITY from four things the brief asks for:
       priority = severity x (base + w_exposure x population_exposure + w_gap x resource_gap) x travel_factor
     severity            risk score now / next 7 days (0..1); a district below the eligibility level gets nothing
     population exposure district population relative to the largest district (people who could be affected)
     resource gap        projected bed / ICU / medicine shortfall from the demand forecast (how little is available locally)
     travel factor       1 - distance_weight x (km from the dispatch hub / reference km): far districts are slower to reach
   Density plays NO part (it only breaks exact ties, as everywhere else in the system).
   Four strategies are computed side by side so officials can see the trade-off:
     equal_spread     the same number to every eligible district (ignores how severe each one is)
     population       in proportion to population across ALL districts (ignores risk altogether)
     worst_first      fill the highest-priority district to its need, then the next
     risk_weighted    greedy on priority with diminishing returns (each extra team in a district adds less than the
                      last), which is the exact optimum for that separable concave objective
2. NETWORK REBALANCING OF MEDICINES. Districts that will run short under projected demand are matched with
   low-risk districts holding surplus stock anywhere within a distance limit, all districts considered together
   (not just adjacent pairs). Compared strategies: nearest_first (ignore risk) vs risk_weighted (serve the most
   threatened districts first).

Everything is advisory. All weights are configurable and every output carries its assumptions.
"""
from __future__ import annotations

import copy
import heapq
import math
import statistics

from .common import LEVELS
from .geospatial import km

DEFAULT_PARAMS: dict = {
    "teams": 12,                       # medical / rapid-response teams available
    "supply_units": 2500,              # generic outbreak-response supply units (ORS, IV fluids, test kits, ...)
    "supply_lot": 50,                  # units are dispatched in lots of this size
    "min_level": "High Alert",         # districts below this risk level are not eligible (falls back to Watch if nobody qualifies)
    "max_teams_per_district": 4,
    "hub_district_id": None,           # where teams / supplies are dispatched from (None = central hub: NTR)
    "weights": {"exposure": 0.30, "gap": 0.30},    # the remainder (0.40 by default) is the base weight
    "distance_weight": 0.15,           # share of priority that a maximally distant district loses
    "distance_ref_km": 600.0,
    "decay": 0.70,                     # diminishing returns: the k-th team in a district is worth decay^(k-1) of the first
    "units_per_flagged_case": 1.0,     # supply units needed per case the risk level says may occur this week
    "level_teams": {"Watch": 1, "High Alert": 2, "Critical": 3},     # teams a district of that level needs (+1 if large)
    "network": {"max_km": 150.0, "low_days": 7.0, "target_days": 14.0, "donor_max_level": "Watch", "max_moves": 60,
                "release_pct": 50.0},      # share of a donor's surplus stock that may be released (donors keep a buffer)
}
LEVEL_PARAM_ORDER = ("Watch", "High Alert", "Critical")
BOUNDS = {"teams": (0, 500), "supply_units": (0, 1_000_000), "supply_lot": (1, 5000), "max_teams_per_district": (1, 50), "exposure": (0.0, 1.0), "gap": (0.0, 1.0),
          "distance_weight": (0.0, 1.0), "distance_ref_km": (50.0, 2000.0), "decay": (0.1, 1.0), "units_per_flagged_case": (0.0, 100.0),
          "max_km": (10.0, 1000.0), "low_days": (1.0, 60.0), "target_days": (2.0, 90.0), "max_moves": (1, 500), "release_pct": (0.0, 100.0), "level_teams": (0, 20), "hub_district_id": (1, 10_000)}
STRATEGIES = ("risk_weighted", "worst_first", "equal_spread", "population")
STRATEGY_INFO = {
    "risk_weighted": {"label": "Balanced by seriousness", "how": "Gives each team to the district where it helps most, remembering that extra teams in the same district help less than the first."},
    "worst_first": {"label": "Most serious first", "how": "Fully covers the most serious district first, then the next, until nothing is left."},
    "equal_spread": {"label": "Equal shares", "how": "The same number to every district that qualifies, however serious each one is."},
    "population": {"label": "By population", "how": "Shared across ALL districts by population; how serious the situation is is ignored."},
}
NET_STRATEGIES = ("risk_weighted", "nearest_first")
NET_INFO = {"risk_weighted": {"label": "Most threatened first", "how": "Serves the most threatened districts first, each taking stock from the nearest neighbouring district with spare."},
            "nearest_first": {"label": "Nearest first", "how": "Makes the shortest moves first, whichever district they serve; seriousness is ignored."}}


def merge_params(overrides: dict | None) -> dict:
    """DEFAULTS overlaid with `overrides` (deep). ValueError on unknown keys, wrong types or out-of-range values."""
    P = copy.deepcopy(DEFAULT_PARAMS)

    def apply(dst: dict, src: dict, path: str = ""):
        for k, v in src.items():
            if k not in dst:
                raise ValueError(f"Unknown allocation setting '{path}{k}'")
            if k in ("min_level", "donor_max_level"):
                if v not in LEVELS:
                    raise ValueError(f"'{path}{k}' must be one of {', '.join(LEVELS)}")
                dst[k] = v
            elif isinstance(dst[k], dict):
                if not isinstance(v, dict):
                    raise ValueError(f"'{path}{k}' must be an object")
                apply(dst[k], v, f"{path}{k}.")
            else:
                if k == "hub_district_id" and v is None:
                    dst[k] = None
                    continue
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise ValueError(f"'{path}{k}' must be a number")
                lo, hi = BOUNDS[k] if k in BOUNDS else (None, None)
                if lo is not None and not (lo <= v <= hi):
                    raise ValueError(f"'{path}{k}' = {v} is outside the allowed range {lo}–{hi}")
                dst[k] = v
    apply(P, overrides or {})
    if P["weights"]["exposure"] + P["weights"]["gap"] > 1.0:
        raise ValueError("weights.exposure + weights.gap must not exceed 1 (the remainder is the base weight)")
    for k in ("teams", "supply_units", "supply_lot", "max_teams_per_district", "max_moves"):
        sec = P["network"] if k == "max_moves" else P
        sec[k] = int(sec[k])
    if P["network"]["target_days"] <= P["network"]["low_days"]:
        raise ValueError("network.target_days must be greater than network.low_days")
    return P


def param_lines(P: dict) -> list[str]:
    w = P["weights"]
    return [
        f"Budget: {P['teams']} medical teams (at most {P['max_teams_per_district']} per district) and {P['supply_units']} supply units (dispatched in lots of {P['supply_lot']}).",
        f"Eligible districts: risk level {P['min_level']} or higher, now or in the 7-day outlook (if none qualify, Watch and above are used).",
        f"Priority = risk severity × ({1 - w['exposure'] - w['gap']:.2f} base + {w['exposure']:.2f} × population exposure + {w['gap']:.2f} × resource gap) × travel factor.",
        f"Travel factor: a district {P['distance_ref_km']:g} km or more from the dispatch hub loses {P['distance_weight'] * 100:g}% of its priority (straight-line distance).",
        f"Diminishing returns: each extra team in the same district is worth {P['decay']:.0%} of the one before it.",
        f"Teams a district needs: Watch {P['level_teams']['Watch']}, High Alert {P['level_teams']['High Alert']}, Critical {P['level_teams']['Critical']} (+1 for a large district); supplies needed = projected flagged cases × {P['units_per_flagged_case']:g}.",
        f"Medicine rebalancing: only between ADJACENT districts within {P['network']['max_km']:g} km; a district is short below {P['network']['low_days']:g} days of cover (target {P['network']['target_days']:g}); donors are {P['network']['donor_max_level']} risk or lower.",
        "Population density is not used (it only breaks exact ties). Population exposure is the district's population relative to the largest district.",
        "These are planning recommendations, not predictions. Needs, weights and budgets are adjustable; clinical and logistical judgement applies.",
    ]


# --------------------------------------------------------------------------------------------------- inputs
def _eff_rank(d: dict) -> int:
    return max(LEVELS.index(d["level"]), LEVELS.index(d["level_7d"]))


GAP_SCORE = {"shortfall": 1.0, "watch": 0.5, "none": 0.1}


def prepare(districts: list[dict], P: dict) -> tuple[list[dict], dict]:
    """Attach severity, exposure, gap, distance, priority and needs to each district. Pure."""
    hub = next((d for d in districts if d["id"] == P["hub_district_id"]), None) or next((d for d in districts if d.get("code") == "NTR"), None) or districts[0]
    max_pop = max(d["pop"] for d in districts) or 1
    med_pop = statistics.median(d["pop"] for d in districts)
    min_rank = LEVELS.index(P["min_level"])
    if not any(_eff_rank(d) >= min_rank for d in districts):
        min_rank = LEVELS.index("Watch")
    w = P["weights"]
    base = 1.0 - w["exposure"] - w["gap"]
    rows = []
    for d in districts:
        rank = _eff_rank(d)
        level = LEVELS[rank]
        sev = max(d["score"], d["score_7d"]) / 100.0
        exposure = d["pop"] / max_pop
        gap = GAP_SCORE.get(d["gap_level"], 0.1)
        dist = 0.0 if d["id"] == hub["id"] else km((hub["lat"], hub["lon"]), (d["lat"], d["lon"]))
        tf = 1.0 - P["distance_weight"] * min(1.0, dist / P["distance_ref_km"])
        priority = sev * (base + w["exposure"] * exposure + w["gap"] * gap) * tf if rank >= 1 else 0.0
        need_teams = 0
        if rank >= 1:
            need_teams = min(P["max_teams_per_district"], P["level_teams"][level] + (1 if d["pop"] > 1.25 * med_pop else 0))
        need_units = int(math.ceil(d.get("flagged_cases", 0) * P["units_per_flagged_case"])) if rank >= 1 else 0
        rows.append({**d, "rank": rank, "eff_level": level, "eligible": rank >= min_rank, "severity": round(sev, 3), "exposure": round(exposure, 3), "gap": gap,
                     "distance_km": round(dist), "travel_factor": round(tf, 3), "priority": round(priority, 4), "need_teams": need_teams, "need_units": need_units,
                     "why": _why(d, level, sev, exposure, gap, dist, hub["name"])})
    return rows, {"hub": hub["name"], "hub_id": hub["id"], "eligible_from": LEVELS[min_rank]}


def _why(d: dict, level: str, sev: float, exposure: float, gap: float, dist: float, hub: str) -> str:
    bits = [f"{level} (score {max(d['score'], d['score_7d']):.0f})", f"{d['pop'] / 1e6:.1f} M people"]
    bits.append({"shortfall": "projected bed/medicine shortfall", "watch": "capacity under watch", "none": "capacity adequate"}.get(d["gap_level"], "capacity unknown"))
    bits.append(f"{dist:.0f} km from {hub}" if dist else f"dispatch hub ({hub})")
    return "; ".join(bits)


# --------------------------------------------------------------------------------------------------- allocation strategies
def _tie(r: dict):
    return (-r["priority"], -r["density"], r["id"])


def _greedy(budget: int, lot: int, rows: list[dict], cap: dict[int, int], decay: float) -> dict[int, int]:
    """Max-benefit allocation of `budget` units in lots: benefit of the k-th lot in i is priority_i x decay^(k-1). Greedy on marginal
    gain is exactly optimal for this separable concave objective."""
    alloc = {r["id"]: 0 for r in rows}
    heap = [(-r["priority"], r["density"] * -1, r["id"], r) for r in rows if r["priority"] > 0 and cap[r["id"]] > 0]
    heapq.heapify(heap)
    left = budget
    while left > 0 and heap:
        _, _, _, r = heapq.heappop(heap)
        i = r["id"]
        q = min(lot, left, cap[i] - alloc[i])
        if q <= 0:
            continue
        alloc[i] += q
        left -= q
        if alloc[i] < cap[i]:
            k = alloc[i] / lot
            heapq.heappush(heap, (-(r["priority"] * decay ** k), -r["density"], i, r))
    return alloc


def allocate(rows: list[dict], P: dict, kind: str, strategy: str, budget: int | None = None) -> dict[int, int]:
    """kind: 'teams' | 'supply'. Returns {district_id: units}."""
    if kind == "teams":
        budget = P["teams"] if budget is None else budget
        lot, capk, cap_all = 1, "need_teams", P["max_teams_per_district"]
    else:
        budget = P["supply_units"] if budget is None else budget
        lot, capk, cap_all = P["supply_lot"], "need_units", None
    elig = sorted((r for r in rows if r["eligible"] and r[capk] > 0), key=_tie)
    alloc = {r["id"]: 0 for r in rows}
    if not any(r[capk] > 0 for r in rows):          # no district has any risk signal: nothing to deploy, whatever the strategy
        return alloc
    if strategy == "population":
        pool = sorted((r for r in rows if r["pop"] > 0), key=lambda r: (-r["pop"], r["id"]))
        total = sum(r["pop"] for r in pool)
        caps = {r["id"]: (cap_all if cap_all is not None else max(r["need_units"], lot) * 2) for r in pool}   # per-district ceiling still applies
        raw = {r["id"]: budget * r["pop"] / total for r in pool}
        for r in pool:
            alloc[r["id"]] = min(caps[r["id"]], int(raw[r["id"]] // lot) * lot)
        left = budget - sum(alloc.values())
        for r in sorted(pool, key=lambda r: (-(raw[r["id"]] - alloc[r["id"]]), r["id"])):
            if left < lot and kind == "supply" or left <= 0:
                break
            q = min(lot, left, caps[r["id"]] - alloc[r["id"]])
            if q > 0:
                alloc[r["id"]] += q
                left -= q
        return alloc
    if not elig:
        return alloc
    cap = {r["id"]: (min(r[capk], cap_all) if cap_all is not None else r[capk]) for r in elig}
    if strategy == "risk_weighted":
        alloc.update(_greedy(budget, lot, elig, cap, P["decay"]))
    elif strategy == "worst_first":
        left = budget
        for r in elig:
            q = min(cap[r["id"]], left)
            alloc[r["id"]] = q
            left -= q
    elif strategy == "equal_spread":
        left = budget
        while left > 0:
            moved = False
            for r in elig:
                q = min(lot, left, cap[r["id"]] - alloc[r["id"]])
                if q > 0:
                    alloc[r["id"]] += q
                    left -= q
                    moved = True
                if left <= 0:
                    break
            if not moved:
                break
    else:
        raise ValueError(f"unknown strategy {strategy}")
    return alloc


def _benefit(r: dict, units: float, lot: int, decay: float, cap: int) -> float:
    """Protection a district gets from `units` (in lots): priority x (1 + decay + decay^2 ...) over the lots it receives, capped at its need."""
    k = math.ceil(min(units, cap) / lot - 1e-9)
    return r["priority"] * (1 - decay ** k) / (1 - decay) if decay < 1 else r["priority"] * k


def metrics(rows: list[dict], alloc: dict[int, int], kind: str, P: dict) -> dict:
    capk = "need_teams" if kind == "teams" else "need_units"
    lot = 1 if kind == "teams" else P["supply_lot"]
    best = sum(_benefit(r, r[capk], lot, P["decay"], r[capk]) for r in rows if r[capk] > 0) or 1.0
    protection = sum(_benefit(r, alloc[r["id"]], lot, P["decay"], r[capk]) for r in rows if r[capk] > 0) / best
    needy = [r for r in rows if r[capk] > 0]
    tot_w = sum(r["severity"] * r[capk] for r in needy) or 1.0
    unmet = sum(r["severity"] * max(0, r[capk] - alloc[r["id"]]) for r in needy) / tot_w
    total = sum(alloc.values())
    hi = [r for r in rows if r["rank"] >= 2]
    crit = [r for r in rows if r["rank"] >= 3]
    reached = [r for r in rows if alloc[r["id"]] > 0]
    low = sum(alloc[r["id"]] for r in rows if r["rank"] == 0)
    top = max(alloc.values(), default=0)
    avg_km = sum(alloc[r["id"]] * r["distance_km"] for r in rows) / total if total else 0.0
    return {"allocated": total, "protection_pct": round(100 * protection, 1), "unmet_need_pct": round(100 * unmet, 1), "need_met_pct": round(100 * (1 - unmet), 1),
            "high_plus_reached": sum(1 for r in hi if alloc[r["id"]] > 0), "high_plus_total": len(hi),
            "critical_fully_met": sum(1 for r in crit if alloc[r["id"]] >= r[capk]), "critical_total": len(crit),
            "to_low_risk_pct": round(100 * low / total, 1) if total else 0.0, "districts_reached": len(reached),
            "largest_share_pct": round(100 * top / total, 1) if total else 0.0, "avg_travel_km": round(avg_km),
            "population_reached": int(sum(r["pop"] for r in reached if r[capk] > 0))}


def _compare_text(res: dict[str, dict], label: dict, kind: str) -> list[str]:
    m = {k: v["metrics"] for k, v in res.items()}
    unit = "teams" if kind == "teams" else "supply units"
    if all(v["allocated"] == 0 for v in m.values()):
        return [f"No {unit} can be allocated: no eligible district has a stated need."]
    best = max(m, key=lambda k: (m[k]["protection_pct"], -m[k]["unmet_need_pct"], k))
    b = m[best]
    others = sorted((k for k in m if k != best), key=lambda k: -m[k]["protection_pct"])
    out = [f"{label[best]['label']} achieves the most benefit ({b['protection_pct']:g}% of the possible benefit), reaching {b['high_plus_reached']} of {b['high_plus_total']} High Alert or Critical Alert districts; "
           + ", ".join(f"{label[k]['label']} {m[k]['protection_pct']:g}%" for k in others) + "."]
    least = min(m, key=lambda k: (m[k]["unmet_need_pct"], k))
    if least != best:
        out.append(f"But {label[least]['label']} leaves less need unmet (serious districts count more) ({m[least]['unmet_need_pct']:g}% vs {b['unmet_need_pct']:g}%): it fully meets {m[least]['critical_fully_met']} of {m[least]['critical_total']} Critical districts "
                   f"(vs {b['critical_fully_met']}) but reaches only {m[least]['high_plus_reached']} of {m[least]['high_plus_total']} High Alert or Critical Alert districts. That is the trade-off between covering a few districts fully and reaching more of them.")
    low = max(others, key=lambda k: m[k]["to_low_risk_pct"], default=None)
    if low and m[low]["to_low_risk_pct"] > 0:
        out.append(f"{label[low]['label']} sends {m[low]['to_low_risk_pct']:g}% of the {unit} to districts with no current risk signal.")
    conc = max(m, key=lambda k: m[k]["largest_share_pct"])
    if m[conc]["largest_share_pct"] >= 30:
        out.append(f"{label[conc]['label']} concentrates {m[conc]['largest_share_pct']:g}% of the {unit} in one district: strong where it is needed, thin elsewhere.")
    far, near = max(m, key=lambda k: m[k]["avg_travel_km"]), min(m, key=lambda k: m[k]["avg_travel_km"])
    if m[far]["avg_travel_km"] - m[near]["avg_travel_km"] >= 40:
        out.append(f"Average dispatch distance ranges from {m[near]['avg_travel_km']} km ({label[near]['label']}) to {m[far]['avg_travel_km']} km ({label[far]['label']}).")
    return out


def plan(rows: list[dict], P: dict) -> dict:
    out: dict = {}
    for kind in ("teams", "supply"):
        res = {}
        for s in STRATEGIES:
            a = allocate(rows, P, kind, s)
            res[s] = {"allocation": {str(k): v for k, v in a.items() if v > 0}, "metrics": metrics(rows, a, kind, P)}
        best = max(res, key=lambda k: (res[k]["metrics"]["protection_pct"], -res[k]["metrics"]["unmet_need_pct"], k))
        out[kind] = {"strategies": res, "recommended": best, "comparison": _compare_text(res, STRATEGY_INFO, kind), "curve": curve(rows, P, kind)}
    return out


def curve(rows: list[dict], P: dict, kind: str) -> list[dict]:
    """Unmet need vs budget for each strategy: what an extra team (or lot) would buy. Teams 0..~2x budget; supply in lot steps."""
    capk = "need_teams" if kind == "teams" else "need_units"
    total_need = sum(r[capk] for r in rows if r["eligible"])
    if kind == "teams":
        top = max(1, min(60, max(P["teams"] * 2, min(total_need, 60))))
        pts = list(range(0, top + 1, max(1, top // 24)))
    else:
        lot = P["supply_lot"]
        top = max(lot, max(P["supply_units"] * 2, min(total_need, 200_000)))
        step = max(lot, (top // 24 // lot) * lot)
        pts = list(range(0, top + 1, step))
    if (P["teams"] if kind == "teams" else P["supply_units"]) not in pts:
        pts.append(P["teams"] if kind == "teams" else P["supply_units"])
    pts.sort()
    out = []
    for b in pts:
        row = {"budget": b}
        for s in STRATEGIES:
            row[s] = metrics(rows, allocate(rows, P, kind, s, budget=b), kind, P)["protection_pct"]
        out.append(row)
    return out


# --------------------------------------------------------------------------------------------------- network rebalancing of medicines
def _med_state(d: dict, P: dict) -> dict[str, dict]:
    N = P["network"]
    out = {}
    for m in d["medicines"]:
        daily = m["current_daily_use"] + m["surge_units_7d"] / 7.0
        if daily <= 0:
            continue
        cover = m["stock"] / daily
        out[m["item"]] = {"item": m["item"], "name": m["name"], "unit": m["unit"], "stock": m["stock"], "daily": daily, "cover": cover,
                          "deficit": max(0.0, N["target_days"] * daily - m["stock"]) if cover < N["low_days"] and (m["surge_units_7d"] > 0 or cover < 3) else 0.0,
                          "surplus": max(0.0, m["stock"] - N["target_days"] * daily) * N["release_pct"] / 100.0 if cover > N["target_days"] * 1.5 else 0.0}
    return out


def network_rebalance(rows: list[dict], P: dict, strategy: str) -> dict:
    N = P["network"]
    by_id = {r["id"]: r for r in rows}
    state = {r["id"]: _med_state(r, P) for r in rows}
    donor_rank = LEVELS.index(N["donor_max_level"])
    # priority for *receiving* depends only on risk/exposure/gap/travel, not on the eligibility cut-off
    pri = {r["id"]: r["priority"] for r in rows}
    surplus = {(did, it): s["surplus"] for did, st in state.items() for it, s in st.items() if s["surplus"] > 0 and by_id[did]["rank"] <= donor_rank}
    needs = [(did, it, s["deficit"]) for did, st in state.items() for it, s in st.items() if s["deficit"] > 0 and by_id[did]["rank"] >= 1]
    pairs = []
    for did, it, need in needs:
        for (sid, sit), sur in surplus.items():
            if sit != it or sid == did:
                continue
            if sid not in (by_id[did].get("neighbors") or ()):       # stock only moves between ADJACENT districts; unknown adjacency means no move
                continue
            dist = km((by_id[did]["lat"], by_id[did]["lon"]), (by_id[sid]["lat"], by_id[sid]["lon"]))
            if dist <= N["max_km"]:
                pairs.append((did, it, sid, dist))
    if strategy == "risk_weighted":
        pairs.sort(key=lambda p: (-pri[p[0]], -by_id[p[0]]["density"], p[1], p[3], p[2]))
    elif strategy == "nearest_first":
        pairs.sort(key=lambda p: (p[3], p[1], p[0], p[2]))
    else:
        raise ValueError(f"unknown strategy {strategy}")
    need_left = {(did, it): n for did, it, n in needs}
    moves = []
    for did, it, sid, dist in pairs:
        if len(moves) >= N["max_moves"]:
            break
        q = math.floor(min(need_left[(did, it)], surplus[(sid, it)]))
        if q < 1:
            continue
        need_left[(did, it)] -= q
        surplus[(sid, it)] -= q
        s_to = state[did][it]
        moves.append({"item": it, "item_name": s_to["name"], "unit": s_to["unit"], "quantity": q, "distance_km": round(dist),
                      "from": {"id": sid, "name": by_id[sid]["name"], "level": by_id[sid]["eff_level"], "cover_days": round(state[sid][it]["cover"])},
                      "to": {"id": did, "name": by_id[did]["name"], "level": by_id[did]["eff_level"], "cover_days": round(s_to["cover"], 1), "priority": pri[did]},
                      "reason": f"{by_id[did]['name']} ({by_id[did]['eff_level']}) would have {s_to['cover']:.1f} days of {s_to['name']} under projected demand (target {N['target_days']:g}); "
                                f"{by_id[sid]['name']} ({by_id[sid]['eff_level']}) holds {state[sid][it]['cover']:.0f} days and is {dist:.0f} km away."})
    # outcome measured in DAYS OF COVER restored (commensurable across medicines), weighted by the receiving district's risk severity
    cov = []
    for did, it, n in needs:
        got = n - need_left[(did, it)]
        daily = state[did][it]["daily"]
        cov.append((by_id[did]["severity"], n / daily, got / daily, by_id[did]["rank"] >= 2, n - got < 1))
    tot_w = sum(c[0] * c[1] for c in cov) or 1.0
    units = sum(m["quantity"] for m in moves)
    for i, m in enumerate(moves, 1):
        m["id"] = f"N{i}"
    return {"moves": moves, "metrics": {
        "moves": len(moves), "units_moved": units, "short_pairs": len(needs), "short_pairs_fully_covered": sum(1 for c in cov if c[4]),
        "need_covered_pct": round(100 * sum(c[0] * c[2] for c in cov) / tot_w, 1) if cov else 100.0,
        "high_plus_fully_covered": sum(1 for c in cov if c[3] and c[4]), "high_plus_short": sum(1 for c in cov if c[3]),
        "avg_distance_km": round(sum(m["distance_km"] for m in moves) / len(moves)) if moves else 0,
        "districts_helped": len({m["to"]["id"] for m in moves}), "districts_donating": len({m["from"]["id"] for m in moves})}}


def plan_network(rows: list[dict], P: dict) -> dict:
    res = {s: network_rebalance(rows, P, s) for s in NET_STRATEGIES}
    m = {k: v["metrics"] for k, v in res.items()}
    best = max(m, key=lambda k: (m[k]["need_covered_pct"], m[k]["high_plus_fully_covered"], -m[k]["avg_distance_km"]))
    other = [k for k in m if k != best][0]
    if not any(v["moves"] for v in m.values()) or all(v["short_pairs"] == 0 for v in m.values()):
        cmp = ["No district is projected to run short of medicines that a nearby low-risk district could cover."]
    else:
        cmp = [f"{NET_INFO[best]['label']} covers {m[best]['need_covered_pct']:g}% of the medicine shortage (serious districts count more) ({m[best]['high_plus_fully_covered']} of {m[best]['high_plus_short']} High Alert or Critical Alert shortages fully), "
               f"versus {m[other]['need_covered_pct']:g}% ({m[other]['high_plus_fully_covered']} of {m[other]['high_plus_short']}) for {NET_INFO[other]['label']}.",
               f"Average move distance: {m['risk_weighted']['avg_distance_km']} km risk-weighted vs {m['nearest_first']['avg_distance_km']} km nearest-first."]
    return {"strategies": res, "recommended": best, "comparison": cmp}


def run(districts: list[dict], overrides: dict | None = None) -> dict:
    P = merge_params(overrides)
    rows, meta = prepare(districts, P)
    out = plan(rows, P)
    return {"params": P, "assumptions": param_lines(P), "hub": meta["hub"], "eligible_from": meta["eligible_from"], "strategy_info": STRATEGY_INFO, "network_info": NET_INFO,
            "districts": [{k: r[k] for k in ("id", "name", "code", "pop", "eff_level", "eligible", "severity", "exposure", "gap", "distance_km", "travel_factor", "priority",
                                              "need_teams", "need_units", "why", "gap_level", "score", "score_7d", "level", "level_7d")} for r in sorted(rows, key=_tie)],
            "teams": out["teams"], "supply": out["supply"], "network": plan_network(rows, P),
            "note": "Advisory only: this is planning advice, not a prediction. It shows where a limited amount of help would do the most good under the settings above, and it does not send anything."}
