"""Hospital Resource Forecasting (9.4 #5) — extends the Healthcare Demand Forecasting Agent.

1. Risk-flag planning scenario: "X% of the risk-flagged population may need hospital care" (configurable). The planning
   method can be the case forecast (default), this scenario, or the higher of the two.
2. Facility-level projection: a district's surge is spread over its hospitals in proportion to bed numbers, and each
   hospital's projected occupancy is compared with its current capacity.
3. Redistribution: where a hospital is projected overloaded and a NEARBY one (same district or an ADJACENT district, within
   a distance limit) has spare capacity, recommend moving patients (beds / ICU) or stock (medicines). Advisory only: it is
   added to the district's action brief and needs officer approval.

Everything is driven by the adjustable assumptions in demand.DEFAULT_ASSUMPTIONS; every projection says so.
"""
from __future__ import annotations

import math
import time

from ..reference import SUPPLY_ITEMS
from .common import LEVELS, trace_step
from .demand import UNITS_PER_CASE, _capacity_view, assumption_lines
from .geospatial import km


def risk_flag_scenario(level: str, pop: int, A: dict, per_dis: dict) -> dict:
    rf = A["risk_flag"]
    inc = rf["incidence_pct"].get(level)
    if inc is None:        # Normal: nobody is flagged
        return {"level": level, "flagged": False, "flagged_cases": 0, "admissions": 0, "beds_needed": 0.0, "icu_needed": 0.0}
    cases = pop * inc / 100.0
    adm = cases * rf["care_pct"] / 100.0
    return {"level": level, "flagged": True, "incidence_pct": inc, "care_pct": rf["care_pct"], "flagged_cases": round(cases), "admissions": round(adm, 1),
            "beds_needed": round(adm * rf["blended_los_days"] / 7.0, 1), "icu_needed": round(adm * rf["icu_pct_of_admissions"] / 100.0 * A["icu_los_days"] / 7.0, 1)}


def _flag_per_dis(per_dis: dict, flagged_cases: float) -> dict:
    tot = sum(v["predicted"] for v in per_dis.values()) or 0.0
    out = {}
    for d, v in per_dis.items():
        share = (v["predicted"] / tot) if tot else 1.0 / max(len(per_dis), 1)
        out[d] = {"predicted": round(v["baseline"] + flagged_cases * share, 1), "baseline": v["baseline"], "surge": round(flagged_cases * share, 1)}
    return out


def _facility_state(facs: list[dict], surge_beds: float, surge_icu: float) -> list[dict]:
    tb = sum(f["beds_total"] for f in facs) or 1
    ti = sum(f["icu_total"] for f in facs) or 0
    out = []
    for f in facs:
        pb = f["beds_occupied"] + surge_beds * f["beds_total"] / tb
        pi = f["icu_occupied"] + (surge_icu * f["icu_total"] / ti if ti else 0.0)
        out.append({**f, "proj_beds": pb, "proj_icu": pi})
    return out


def _pct(a, b):
    return 100.0 * a / b if b else 0.0


def plan_transfers(fstate: dict[int, list[dict]], demand: dict, adjacency: dict[int, list[int]], names: dict, A: dict) -> list[dict]:
    R = A["redistribution"]
    allf = [dict(f, did=did) for did, fl in fstate.items() for f in fl]
    by_id = {f["id"]: f for f in allf}
    transfers: list[dict] = []

    def near(f, g):
        if g["id"] == f["id"] or not (g["did"] == f["did"] or g["did"] in adjacency.get(f["did"], [])):
            return None
        d = km((f["lat"], f["lon"]), (g["lat"], g["lon"]))
        return d if d <= R["max_transfer_km"] else None

    def brief(f):
        return {"id": f["id"], "name": f["name"], "type": f["type"], "district_id": f["did"], "district": names[f["did"]]}

    def move(kind, f, g, qty, dist, reason, unit, item=None, item_name=None, extra=None):
        transfers.append({"kind": kind, "item": item, "item_name": item_name, "from": brief(f), "to": brief(g), "quantity": int(qty), "unit": unit,
                          "distance_km": round(dist), "cross_district": g["did"] != f["did"], "reason": reason, **(extra or {})})

    # ---- beds, then ICU
    for kind, tot_k, proj_k, unit, label in (("beds", "beds_total", "proj_beds", "patients", "bed"), ("icu", "icu_total", "proj_icu", "ICU patients", "ICU")):
        over = [f for f in allf if f[tot_k] > 0 and _pct(f[proj_k], f[tot_k]) >= R["overload_pct"]]
        over.sort(key=lambda f: -(f[proj_k] - f[tot_k] * R["target_pct"] / 100.0))
        for f in over:
            excess = f[proj_k] - f[tot_k] * R["target_pct"] / 100.0
            before = _pct(f[proj_k], f[tot_k])
            # ICU patients go to hospitals that can run an ICU (not CHCs)
            pool = [g for g in allf if g[tot_k] > 0 and near(f, g) is not None and (kind == "beds" or g["type"] != "CHC")]
            pool.sort(key=lambda g: near(f, g))
            min_q = R["min_transfer_beds"] if kind == "beds" else 1
            # two passes avoid fragmenting one hospital's overflow into many tiny transfers: first use receivers that can absorb
            # a meaningful share (>= 25% of the overflow), then top up from any remaining spare capacity.
            for big_only in (True, False):
                for g in pool:
                    if excess < max(min_q, 1):
                        break
                    spare = g[tot_k] * R["receiver_ceiling_pct"] / 100.0 - g[proj_k]
                    if big_only and spare < max(min_q, 0.25 * excess):
                        continue
                    q = math.floor(min(excess, spare))
                    if q < min_q:
                        continue
                    d = near(f, g)
                    move(kind, f, g, q, d, f"{f['name']} is projected at {before:.0f}% {label} occupancy; {g['name']} would stay at {_pct(g[proj_k] + q, g[tot_k]):.0f}% (limit {R['receiver_ceiling_pct']:g}%). Suitable for stable / lower-acuity patients — clinical judgement applies.", unit,
                         extra={"from_pct": round(before), "to_pct_before": round(_pct(g[proj_k], g[tot_k])), "to_pct_after": round(_pct(g[proj_k] + q, g[tot_k]))})
                    f[proj_k] -= q
                    g[proj_k] += q
                    excess -= q

    # ---- medicines: facilities that would run short under the projected surge vs nearby facilities with surplus
    for code, item in SUPPLY_ITEMS.items():
        ratios = {}
        for did, dm in demand.items():
            m = next((x for x in dm["medicines"] if x["item"] == code), None)
            ratios[did] = (m["surge_units_7d"] / (7 * m["current_daily_use"])) if m and m["current_daily_use"] > 0 else 0.0
        rows = []
        for f in allf:
            s = f["supplies"].get(code)
            if not s or s["daily_use"] <= 0:
                continue
            use = s["daily_use"] * (1 + ratios.get(f["did"], 0.0))
            rows.append({**f, "stock": s["units"], "use": use, "cover": s["units"] / use})
        deficits = sorted((r for r in rows if r["cover"] < R["med_low_days"] and (ratios.get(r["did"], 0) > 0 or r["cover"] < 3)), key=lambda r: r["cover"])
        surplus = {r["id"]: r["stock"] - r["use"] * R["med_target_days"] for r in rows if r["cover"] > R["med_surplus_days"]}
        for r in deficits:
            need = r["use"] * R["med_target_days"] - r["stock"]
            donors = sorted((g for g in rows if g["id"] in surplus and surplus[g["id"]] > 0 and near(r, g) is not None), key=lambda g: near(r, g))
            for g in donors:
                if need < 1:
                    break
                q = math.floor(min(need, surplus[g["id"]]))
                if q < 1:
                    continue
                move("medicine", g, r, q, near(r, g), f"{r['name']} would have only {r['cover']:.1f} days of {item.name} under projected demand (target {R['med_target_days']:g} d); "
                     f"{g['name']} holds {g['cover']:.0f} days.", item.unit, item=code, item_name=item.name, extra={"to_cover_days": round(r["cover"], 1), "from_cover_days": round(g["cover"])})
                surplus[g["id"]] -= q
                need -= q

    # priority: relative size of the problem, then nearer first
    def sev(t):
        return -(t.get("from_pct", 0) if t["kind"] != "medicine" else 150 - 10 * t.get("to_cover_days", 0))
    patients = sorted((t for t in transfers if t["kind"] != "medicine"), key=lambda t: (sev(t), t["distance_km"]))[:40]
    meds = sorted((t for t in transfers if t["kind"] == "medicine"), key=lambda t: (t.get("to_cover_days", 99), t["distance_km"]))[:30]
    transfers = patients + meds                    # patient-flow recommendations first, then the most urgent stock moves
    for i, t in enumerate(transfers, 1):
        t["id"] = f"T{i}"
    return transfers


def extend(demand: dict, levels: dict[int, str], ready: dict, adjacency: dict, names: dict, pops: dict, A: dict, target_week: str | None) -> tuple[dict, list[dict]]:
    out: dict[int, dict] = {}
    fstate: dict[int, list[dict]] = {}
    for did, base in demand.items():
        r = ready.get(did, {})
        sc = risk_flag_scenario(levels.get(did, "Normal"), pops[did], A, base["diseases"])
        method = A["method"]
        use = base
        if method in ("risk_flag", "higher_of"):
            flag_cases = sc["flagged_cases"]
            pd_flag = _flag_per_dis(base["diseases"], flag_cases) if sc["flagged"] else {d: {**v, "surge": 0.0, "predicted": v["baseline"]} for d, v in base["diseases"].items()}
            if method == "risk_flag":
                use = _capacity_view(pd_flag, r, A, sc["beds_needed"], sc["icu_needed"], target_week, "risk_flag")
            else:
                if sc["beds_needed"] > base["beds"]["surge_needed"]:
                    use = _capacity_view(pd_flag, r, A, max(sc["beds_needed"], base["beds"]["surge_needed"]), max(sc["icu_needed"], base["icu"]["surge_needed"]), target_week, "higher_of (risk_flag)")
                else:
                    use = _capacity_view(base["diseases"], r, A, base["beds"]["surge_needed"], max(sc["icu_needed"], base["icu"]["surge_needed"]), target_week, "higher_of (cases)")
        d2 = {**use, "method": method, "scenario": sc, "base_case_forecast": {"beds_surge": base["beds"]["surge_needed"], "icu_surge": base["icu"]["surge_needed"]}}
        out[did] = d2
        fl = r.get("facilities", [])
        fstate[did] = _facility_state(fl, d2["beds"]["surge_needed"], d2["icu"]["surge_needed"]) if fl else []

    transfers = plan_transfers(fstate, out, adjacency, names, A)
    R = A["redistribution"]
    for did, fl in fstate.items():
        compact = []
        for f in fl:
            pct = _pct(f["proj_beds"], f["beds_total"])
            compact.append({"id": f["id"], "name": f["name"], "type": f["type"], "beds_total": f["beds_total"], "occupied": f["beds_occupied"], "now_pct": round(_pct(f["beds_occupied"], f["beds_total"])), "projected": round(f["proj_beds"]), "projected_pct": round(pct),
                            "status": "overloaded" if pct >= R["overload_pct"] else "spare" if pct < R["receiver_ceiling_pct"] - 10 else "ok"})
        out[did]["facilities"] = compact
        # every transfer this district takes part in (as sender, receiver, or — for medicines — either side)
        out[did]["transfers"] = [t for t in transfers if t["from"]["district_id"] == did or t["to"]["district_id"] == did]
    return out, transfers


def run(demand: dict, levels: dict, ready: dict, clean, A: dict) -> tuple[dict, list[dict], dict]:
    t0 = time.time()
    names = clean.districts["name"].to_dict()
    pops = {int(k): int(v) for k, v in clean.districts["population"].items()}
    tw = next(iter(demand.values()))["target_week"] if demand else None
    out, transfers = extend(demand, levels, ready, clean.adjacency, names, pops, A, tw)
    n_over = sum(1 for v in out.values() for f in v["facilities"] if f["status"] == "overloaded")
    cross = sum(1 for t in transfers if t["cross_district"])
    step = trace_step("resource_forecasting", t0, f"Method '{A['method']}'; {n_over} facility(ies) projected overloaded; {len(transfers)} redistribution recommendation(s) "
                      f"({sum(1 for t in transfers if t['kind'] == 'beds')} bed, {sum(1 for t in transfers if t['kind'] == 'icu')} ICU, {sum(1 for t in transfers if t['kind'] == 'medicine')} medicine; {cross} across adjacent districts); "
                      "all assumptions adjustable, recommendations advisory")
    return out, transfers, step
