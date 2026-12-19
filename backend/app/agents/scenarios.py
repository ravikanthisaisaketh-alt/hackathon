"""Outbreak / Heatwave Scenario Simulator (9.4 #6) — extends the what-if assumptions of Hospital Resource Forecasting.

A scenario changes the picture for the next few weeks; the simulator shows BEST, EXPECTED and WORST projected outcomes side by
side, with and without preventive strategies, and what each needs from hospitals. These are SCENARIOS under stated, adjustable
assumptions — not predictions. They are computed from the stored pipeline run and live hospital capacity; nothing is saved and no
pipeline run happens. The risk score and its weighting rule are untouched (a scenario never writes a risk level).

Trajectory per district x disease (weekly cases, weeks 1..H):
  expected   week 1 = the ML forecast; growth then fades (week k grows by g1 x decay^(k-1)).
  best/worst the forecast's 80% interval (low / high), widening a little each week, AND the weaker / stronger end of every lever's
             assumed effect — so best = optimistic on every uncertain quantity at once, worst = pessimistic on all of them.
Levers (all multiply the trajectory; effect sizes are ASSUMPTIONS in DEFAULT_ASSUMPTIONS, not estimates from the data):
  heavy rain continues N more weeks   vector-borne (after a ~2-week breeding lag) and water-borne (after ~1 week) cases grow faster
  heatwave continues N more weeks     heat-illness cases grow faster
  case shock                          "cases in district X multiply by m" (optionally for one category only)
Preventive strategies are sets of interventions, each with an assumed effectiveness range, lag and coverage; they cut cases, admissions,
or add stock / surge beds. Two strategies can be compared with each other and with doing nothing.
Resource needs use the same demand arithmetic as the hospital forecast (admission rate, stay, ICU share, staffing, medicines per case).
"""
from __future__ import annotations

import copy
import math

from . import demand as dm
from .common import CATEGORIES, CATEGORY_LABEL, CATEGORY_OF, DISEASE_NAME, DISEASES_BY_CAT, LEVELS

VARIANTS = ("best", "expected", "worst")

DEFAULT_ASSUMPTIONS: dict = {
    "momentum_decay": 0.6,             # how fast the week-1 growth fades in later weeks
    "band_widening": 0.25,             # the forecast interval widens by this share per extra week
    # How much EXTRA growth per week of sustained weather: low (best case) / mid (expected) / high (worst case).
    "weather": {
        "rain": {"vector_borne": {"lag_weeks": 2, "per_week": {"low": 0.04, "mid": 0.10, "high": 0.18}},
                 "waterborne": {"lag_weeks": 1, "per_week": {"low": 0.06, "mid": 0.14, "high": 0.25}}},
        "heat": {"heat": {"lag_weeks": 0, "per_week": {"low": 0.08, "mid": 0.18, "high": 0.30}}},
    },
    "ramp_weeks": 2,                   # an intervention takes this many weeks to reach full effect after its lag
}

# Preventive interventions: effect = share removed (cases / admissions) or added (stock / beds) at full effect and 100% coverage.
# `high` is the optimistic end (used in the best case), `low` the pessimistic end (used in the worst case).
INTERVENTIONS: dict[str, dict] = {
    "vector_control": {"label": "Vector control (fogging, larvicide, source reduction)", "kind": "cases", "targets": ["vector_borne"], "lag_weeks": 1,
                       "effect": {"low": 0.10, "mid": 0.20, "high": 0.35}, "note": "Cuts vector-borne cases once mosquito numbers fall (about a week after starting)."},
    "water_safety": {"label": "Safe-water drive (chlorination, sanitation checks)", "kind": "cases", "targets": ["waterborne"], "lag_weeks": 1,
                     "effect": {"low": 0.08, "mid": 0.18, "high": 0.30}, "note": "Cuts water-borne cases after a short lag."},
    "heat_plan": {"label": "Heat action plan (advisories, cooling points, ORS)", "kind": "cases", "targets": ["heat"], "lag_weeks": 0,
                  "effect": {"low": 0.15, "mid": 0.30, "high": 0.45}, "note": "Cuts heat-illness cases from the first week."},
    "early_care": {"label": "Early care (fever clinics, community ORS)", "kind": "admissions", "targets": list(CATEGORIES), "lag_weeks": 0,
                   "effect": {"low": 0.05, "mid": 0.12, "high": 0.20}, "note": "Does not change cases; fewer of them need a hospital bed."},
    "stock_prepositioning": {"label": "Pre-position medicines and test kits", "kind": "stock", "targets": list(CATEGORIES), "lag_weeks": 0,
                             "effect": {"low": 0.10, "mid": 0.25, "high": 0.40}, "note": "Adds this share to district stock, shrinking medicine shortfalls."},
    "surge_beds": {"label": "Temporary surge beds", "kind": "beds", "targets": list(CATEGORIES), "lag_weeks": 0,
                   "effect": {"low": 0.03, "mid": 0.05, "high": 0.08}, "note": "Adds this share to a district's general beds."},
}
EFFECT_FOR = {"best": "high", "expected": "mid", "worst": "low"}        # interventions: best case = most effective
WEATHER_FOR = {"best": "low", "expected": "mid", "worst": "high"}       # weather: best case = weakest effect
MAX_HORIZON = 6
MAX_SHOCK = 10.0


def validate(scenario: dict, strategies: list[dict], district_ids: set[int]) -> tuple[dict, list[dict]]:
    """Normalises and checks a scenario request. Raises ValueError with a message for the user."""
    sc = {"name": str(scenario.get("name") or "Scenario")[:80], "horizon_weeks": scenario.get("horizon_weeks", 4), "rain_weeks": scenario.get("rain_weeks", 0),
          "heat_weeks": scenario.get("heat_weeks", 0), "shocks": scenario.get("shocks", [])}
    for k in ("horizon_weeks", "rain_weeks", "heat_weeks"):
        v = sc[k]
        if not isinstance(v, int) or isinstance(v, bool):
            raise ValueError(f"{k} must be a whole number")
    if not 1 <= sc["horizon_weeks"] <= MAX_HORIZON:
        raise ValueError(f"horizon_weeks must be 1–{MAX_HORIZON}")
    for k in ("rain_weeks", "heat_weeks"):
        if not 0 <= sc[k] <= sc["horizon_weeks"]:
            raise ValueError(f"{k} must be between 0 and the horizon ({sc['horizon_weeks']} weeks)")
    if not isinstance(sc["shocks"], list) or len(sc["shocks"]) > 10:
        raise ValueError("shocks must be a list of at most 10 items")
    shocks = []
    for s in sc["shocks"]:
        did, cat, m = s.get("district_id"), s.get("category", "all"), s.get("multiplier")
        if did not in district_ids:
            raise ValueError(f"Unknown district {did}")
        if cat != "all" and cat not in CATEGORIES:
            raise ValueError(f"category must be 'all' or one of {', '.join(CATEGORIES)}")
        if not isinstance(m, (int, float)) or isinstance(m, bool) or not 0.1 <= m <= MAX_SHOCK:
            raise ValueError(f"multiplier must be between 0.1 and {MAX_SHOCK:g}")
        shocks.append({"district_id": did, "category": cat, "multiplier": float(m)})
    sc["shocks"] = shocks
    if not 0 <= len(strategies) <= 2:
        raise ValueError("Compare at most two strategies")
    out = []
    for i, st in enumerate(strategies):
        ints = []
        for it in st.get("interventions", []):
            iid = it.get("id")
            if iid not in INTERVENTIONS:
                raise ValueError(f"Unknown intervention '{iid}'")
            cov = it.get("coverage_pct", 100)
            if not isinstance(cov, (int, float)) or isinstance(cov, bool) or not 0 <= cov <= 100:
                raise ValueError("coverage_pct must be between 0 and 100")
            ints.append({"id": iid, "coverage_pct": float(cov)})
        lvl = (st.get("scope") or {}).get("min_level", "Watch")
        if lvl not in LEVELS:
            raise ValueError(f"scope.min_level must be one of {', '.join(LEVELS)}")
        out.append({"name": str(st.get("name") or f"Strategy {'AB'[i]}")[:60], "interventions": ints, "scope": {"min_level": lvl}})
    return sc, out


# ---------------------------------------------------------------------------------------------------- trajectory
def _band(ratio: float, k: int, widen: float, upper: bool) -> float:
    w = 1 + widen * (k - 1)
    return 1 + (ratio - 1) * w if upper else max(0.3, 1 - (1 - ratio) * w)


def _weather_factor(spec: dict, weeks_on: int, k: int, variant: str) -> float:
    a = spec["per_week"][WEATHER_FOR[variant]]
    on = max(0, min(weeks_on, k - spec["lag_weeks"]))
    return (1 + a) ** on


def _intervention_factor(iv: dict, cat: str, k: int, variant: str, A: dict) -> float:
    spec = INTERVENTIONS[iv["id"]]
    if spec["kind"] != "cases" or cat not in spec["targets"]:
        return 1.0
    ramp = max(0.0, min(1.0, (k - spec["lag_weeks"]) / max(A["ramp_weeks"], 1)))
    return 1.0 - spec["effect"][EFFECT_FOR[variant]] * iv["coverage_pct"] / 100.0 * ramp


def disease_series(d: dict, dis: str, scenario: dict, ints: list[dict], variant: str, A: dict, in_scope: bool) -> list[float]:
    """Weekly cases for weeks 1..H of one disease in one district."""
    H = scenario["horizon_weeks"]
    cat = CATEGORY_OF[dis]
    pd_ = d["diseases"].get(dis) or {"predicted": 0.0, "baseline": 0.0}
    recent = max(d["recent"].get(dis, 0.0), 0.0)
    p1 = max(pd_["predicted"], 0.0)
    g1 = max(-0.5, min(1.0, p1 / max(recent, 1.0) - 1.0)) if recent > 0 else 0.0
    band = d["band"].get(cat, {"lo": 0.75, "hi": 1.3})
    m = 1.0
    for s in scenario["shocks"]:
        if s["district_id"] == d["id"] and s["category"] in ("all", cat):
            m *= s["multiplier"]
    rain = A["weather"]["rain"].get(cat)
    heat = A["weather"]["heat"].get(cat)
    mid, out = p1, []
    for k in range(1, H + 1):
        if k > 1:
            mid = mid * (1 + g1 * A["momentum_decay"] ** (k - 1))
        v = mid * (1.0 if variant == "expected" else _band(band["lo"] if variant == "best" else band["hi"], k, A["band_widening"], variant == "worst"))
        v *= m
        if rain:
            v *= _weather_factor(rain, scenario["rain_weeks"], k, variant)
        if heat:
            v *= _weather_factor(heat, scenario["heat_weeks"], k, variant)
        if in_scope:
            for iv in ints:
                v *= _intervention_factor(iv, cat, k, variant, A)
        out.append(max(v, 0.0))
    return out


# ---------------------------------------------------------------------------------------------------- resources
def _modify_capacity(ready: dict, ints: list[dict], variant: str, in_scope: bool) -> dict:
    r = copy.deepcopy(ready)
    if not in_scope:
        return r
    for iv in ints:
        spec, eff = INTERVENTIONS[iv["id"]], INTERVENTIONS[iv["id"]]["effect"][EFFECT_FOR[variant]] * iv["coverage_pct"] / 100.0
        if spec["kind"] == "stock":
            for s in r.get("stock", {}).values():
                s["units"] *= 1 + eff
        elif spec["kind"] == "beds":
            r["beds_total"] = r.get("beds_total", 0) * (1 + eff)
    return r


def _assumptions_for(DA: dict, ints: list[dict], variant: str, in_scope: bool) -> dict:
    A = copy.deepcopy(DA)
    if in_scope:
        for iv in ints:
            spec = INTERVENTIONS[iv["id"]]
            if spec["kind"] == "admissions":
                f = 1 - spec["effect"][EFFECT_FOR[variant]] * iv["coverage_pct"] / 100.0
                A["admission_rate"] = {k: v * f for k, v in A["admission_rate"].items()}
    return A


def simulate_variant(districts: list[dict], ready: dict, DA: dict, scenario: dict, strat: dict | None, variant: str, A: dict) -> dict:
    H = scenario["horizon_weeks"]
    ints = strat["interventions"] if strat else []
    min_rank = LEVELS.index(strat["scope"]["min_level"]) if strat else 99
    weekly = {c: [0.0] * H for c in CATEGORIES}
    rows, tot = [], {"cases_total": 0.0, "beds": 0.0, "icu": 0.0, "nurses": 0, "doctors": 0, "bed_gap": 0.0, "icu_gap": 0.0, "med_units": 0.0, "adm_total": 0.0}
    over, med_short = [], []
    occ_max, over95, short_units = 0.0, 0, 0
    for d in districts:
        in_scope = bool(ints) and LEVELS.index(d["eff_level"]) >= min_rank
        ser = {dis: disease_series(d, dis, scenario, ints, variant, A, in_scope) for dis in DISEASE_NAME}
        DA2 = _assumptions_for(DA, ints, variant, in_scope)
        r2 = _modify_capacity(ready.get(d["id"], {}), ints, variant, in_scope)
        best_k, best_view, best_beds = 0, None, -1.0
        adm_total, med_units = 0.0, 0.0
        for k in range(H):
            per_dis = {dis: {"predicted": s[k], "baseline": d["diseases"].get(dis, {}).get("baseline", 0.0), "surge": max(0.0, s[k] - d["diseases"].get(dis, {}).get("baseline", 0.0))} for dis, s in ser.items()}
            view = dm.district_demand(per_dis, r2, DA2, None)
            adm_total += sum(v["surge"] * DA2["admission_rate"][dis] for dis, v in per_dis.items())
            med_units += sum(m["surge_units_7d"] for m in view["medicines"])
            if view["beds"]["surge_needed"] > best_beds:
                best_k, best_view, best_beds = k, view, view["beds"]["surge_needed"]
        for dis, s in ser.items():
            for k in range(H):
                weekly[CATEGORY_OF[dis]][k] += s[k]
        cases = sum(sum(s) for s in ser.values())
        short = [m["name"] for m in best_view["medicines"] if m["status"] == "shortfall" and m["surge_units_7d"] > 0]
        rows.append({"district_id": d["id"], "district": d["name"], "eff_level": d["eff_level"], "in_scope": in_scope, "cases_total": round(cases), "peak_week": best_k + 1,
                     "peak_cases": round(max(sum(ser[dis][k] for dis in ser) for k in range(H))), "beds_needed": round(best_view["beds"]["surge_needed"], 1), "bed_gap": round(best_view["beds"]["gap"], 1),
                     "icu_needed": round(best_view["icu"]["surge_needed"], 1), "icu_gap": round(best_view["icu"]["gap"], 1), "projected_occupancy_pct": best_view["beds"]["projected_occupancy_pct"],
                     "gap_level": best_view["gap_level"], "short_medicines": short})
        occ = best_view["beds"]["projected_occupancy_pct"] or 0.0
        occ_max, over95 = max(occ_max, occ), over95 + (1 if occ >= 95 else 0)
        short_units += sum(m["shortfall_units"] for m in best_view["medicines"] if m["surge_units_7d"] > 0)
        tot["cases_total"] += cases
        tot["beds"] += best_view["beds"]["surge_needed"]
        tot["icu"] += best_view["icu"]["surge_needed"]
        tot["nurses"] += best_view["staff"]["extra_nurses_needed"]
        tot["doctors"] += best_view["staff"]["extra_doctors_needed"]
        tot["bed_gap"] += best_view["beds"]["gap"]
        tot["icu_gap"] += best_view["icu"]["gap"]
        tot["med_units"] += med_units
        tot["adm_total"] += adm_total
        if best_view["gap_level"] == "shortfall":
            over.append(d["name"])
        if short:
            med_short.append(d["name"])
    wk_tot = [sum(weekly[c][k] for c in CATEGORIES) for k in range(H)]
    peak = max(range(H), key=lambda k: wk_tot[k])
    return {"cases_total": round(tot["cases_total"]), "peak_week": peak + 1, "peak_cases": round(wk_tot[peak]), "admissions_total": round(tot["adm_total"]),
            "beds_needed": round(tot["beds"], 1), "icu_needed": round(tot["icu"], 1), "extra_nurses": tot["nurses"], "extra_doctors": tot["doctors"],
            "bed_gap": round(tot["bed_gap"], 1), "icu_gap": round(tot["icu_gap"], 1), "medicine_surge_units": round(tot["med_units"]),
            "max_occupancy_pct": round(occ_max, 1), "districts_over_95pct": over95, "medicine_shortfall_units": int(short_units),
            "districts_in_shortfall": len(over), "shortfall_districts": sorted(over), "districts_short_of_medicine": len(med_short),
            "weekly": {"total": [round(x) for x in wk_tot], **{c: [round(x) for x in weekly[c]] for c in CATEGORIES}}, "districts": rows}


def run(districts: list[dict], ready: dict, DA: dict, scenario: dict, strategies: list[dict], overrides: dict | None = None) -> dict:
    A = copy.deepcopy(DEFAULT_ASSUMPTIONS)
    if overrides:
        A = _merge(A, overrides)
        if not 0 <= A["momentum_decay"] <= 1:
            raise ValueError("momentum_decay must be between 0 and 1")
    plans = [("no_action", {"name": "No preventive action", "interventions": [], "scope": {"min_level": "Watch"}})] + [(f"strategy_{'ab'[i]}", s) for i, s in enumerate(strategies)]
    results = {}
    for key, st in plans:
        results[key] = {"name": st["name"], "interventions": [{**iv, "label": INTERVENTIONS[iv["id"]]["label"]} for iv in st["interventions"]], "scope": st["scope"],
                        "variants": {v: simulate_variant(districts, ready, DA, scenario, st if st["interventions"] else None, v, A) for v in VARIANTS}}
    base = results["no_action"]["variants"]
    for key, r in results.items():
        if key == "no_action":
            continue
        r["vs_no_action"] = {v: {"cases_averted": base[v]["cases_total"] - r["variants"][v]["cases_total"], "beds_saved": round(base[v]["beds_needed"] - r["variants"][v]["beds_needed"], 1),
                                 "icu_saved": round(base[v]["icu_needed"] - r["variants"][v]["icu_needed"], 1), "shortfall_districts_avoided": base[v]["districts_in_shortfall"] - r["variants"][v]["districts_in_shortfall"],
                                 "bed_gap_closed": round(base[v]["bed_gap"] - r["variants"][v]["bed_gap"], 1),
                                 "occupancy_points_lowered": round(base[v]["max_occupancy_pct"] - r["variants"][v]["max_occupancy_pct"], 1),
                                 "medicine_shortfall_closed": base[v]["medicine_shortfall_units"] - r["variants"][v]["medicine_shortfall_units"]} for v in VARIANTS}
    out = {"scenario": scenario, "results": results, "assumptions": assumption_lines(scenario, A, strategies), "disclaimer": SCENARIO_NOTE}
    out["summary"] = summarise(out)
    return out


SCENARIO_NOTE = ("These are scenarios under stated assumptions, not predictions. Best / worst combine the optimistic / pessimistic end of the forecast interval, of each weather effect and of each "
                 "intervention's effectiveness at once, so reality is expected to fall between them most of the time, not always.")


def _merge(dst: dict, src: dict) -> dict:
    for k, v in src.items():
        if k not in dst:
            raise ValueError(f"Unknown scenario assumption '{k}'")
        if isinstance(dst[k], dict):
            if not isinstance(v, dict):
                raise ValueError(f"'{k}' must be an object")
            dst[k] = _merge(dst[k], v)
        else:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v > 5:
                raise ValueError(f"'{k}' must be a number between 0 and 5")
            dst[k] = v
    return dst


def assumption_lines(sc: dict, A: dict, strategies: list[dict]) -> list[str]:
    w, h = A["weather"]["rain"], A["weather"]["heat"]["heat"]
    pw = lambda s: f"{s['per_week']['low'] * 100:g}% / {s['per_week']['mid'] * 100:g}% / {s['per_week']['high'] * 100:g}%"
    lines = [f"Horizon {sc['horizon_weeks']} weeks. Week 1 is the ML forecast; later weeks keep growing at a fading pace (×{A['momentum_decay']:g} per week).",
             "Best / expected / worst use the forecast's 80% interval (widening each week) together with the weaker / middle / stronger end of every effect below.",
             f"Heavy rain adds extra growth per week of rain (best / expected / worst): vector-borne {pw(w['vector_borne'])} after {w['vector_borne']['lag_weeks']} weeks' lag; water-borne {pw(w['waterborne'])} after {w['waterborne']['lag_weeks']} week.",
             f"A heatwave adds {pw(h)} extra heat-illness growth per week of heat.",
             "These effect sizes are planning assumptions, not estimated from the data. Hospital needs use the admission, stay, ICU and staffing assumptions of the hospital forecast; no resupply is assumed."]
    for st in strategies:
        for iv in st["interventions"]:
            s = INTERVENTIONS[iv["id"]]
            lines.append(f"{st['name']}: {s['label']} at {iv['coverage_pct']:g}% coverage — {s['note']} Effect (worst / expected / best) {s['effect']['low'] * 100:g}% / {s['effect']['mid'] * 100:g}% / {s['effect']['high'] * 100:g}% at full coverage"
                         + (f", starting after {s['lag_weeks']} week(s)" if s["lag_weeks"] else "") + ".")
    return lines


def summarise(out: dict) -> list[str]:
    R = out["results"]
    lines = []
    na = R["no_action"]["variants"]
    lines.append(f"Without preventive action: {na['expected']['cases_total']:,} cases over {out['scenario']['horizon_weeks']} weeks (range {na['best']['cases_total']:,}–{na['worst']['cases_total']:,}), peaking in week {na['expected']['peak_week']}; "
                 f"{na['expected']['districts_in_shortfall']} district(s) short of capacity (range {na['best']['districts_in_shortfall']}–{na['worst']['districts_in_shortfall']}).")
    for key in ("strategy_a", "strategy_b"):
        if key in R:
            v = R[key]["vs_no_action"]["expected"]
            w = R[key]["vs_no_action"]["worst"]
            lines.append(f"{R[key]['name']} (expected case): averts about {v['cases_averted']:,} cases, saves {v['beds_saved']:g} surge beds at peak, lowers the busiest district's occupancy by {v['occupancy_points_lowered']:g} points, "
                         f"closes {v['medicine_shortfall_closed']:,} units of medicine shortfall, and takes {v['shortfall_districts_avoided']} district(s) out of shortfall. Worst case: {w['cases_averted']:,} cases averted, {w['beds_saved']:g} beds saved.")
    if "strategy_a" in R and "strategy_b" in R:
        a, b = R["strategy_a"]["vs_no_action"]["expected"], R["strategy_b"]["vs_no_action"]["expected"]
        if all(a[k] == b[k] for k in a):
            lines.append("The two strategies have the same expected effect.")
        else:
            win = "A" if (a["cases_averted"], a["beds_saved"]) > (b["cases_averted"], b["beds_saved"]) else "B"
            lines.append(f"Strategy {win} averts more cases in the expected case ({max(a['cases_averted'], b['cases_averted']):,} vs {min(a['cases_averted'], b['cases_averted']):,}); "
                         f"the other may still be the better choice if hospital capacity or stock is the binding constraint — compare the capacity rows and the worst case.")
    return lines


def intervention_catalog() -> list[dict]:
    return [{"id": k, "label": v["label"], "kind": v["kind"], "targets": [CATEGORY_LABEL[t] for t in v["targets"]], "lag_weeks": v["lag_weeks"], "effect": v["effect"], "note": v["note"]} for k, v in INTERVENTIONS.items()]
