"""Healthcare Demand Forecasting Agent (9.3 task 5): predicted demand vs capacity for the coming week.

Every number below is driven by ASSUMPTIONS (listed in ASSUMPTIONS and attached to each forecast, so a DMHO
can challenge them). They are planning defaults, not clinical truth. "Surge" = predicted cases minus the
typical (baseline) cases for the season, because baseline demand is already inside today's occupancy.
"""
from __future__ import annotations

import math
import time

from ..reference import SUPPLY_ITEMS
from .common import CATEGORY_OF, DISEASE_NAME, DISEASES_BY_CAT, trace_step
from .forecast import ForecastService
from .integration import CleanData
from .surveillance import counts_series, expected_and_scale
from .common import DetectionSettings

import copy

DEFAULT_ASSUMPTIONS: dict = {
    # "cases" = project from the case forecast (default, unchanged behaviour); "risk_flag" = planning scenario from the share of the
    # population flagged by the risk level; "higher_of" = whichever needs more beds.
    "method": "cases",
    "admission_rate": {"dengue": 0.15, "malaria": 0.20, "chikungunya": 0.05, "diarrheal": 0.04, "heat_illness": 0.30},   # share of reported cases admitted
    "los_days": {"dengue": 4.0, "malaria": 4.0, "chikungunya": 3.0, "diarrheal": 2.5, "heat_illness": 2.0},               # average length of stay
    "icu_rate": {"dengue": 0.05, "malaria": 0.08, "chikungunya": 0.01, "diarrheal": 0.01, "heat_illness": 0.10},          # share of cases needing ICU
    "icu_los_days": 3.0,
    "nurses_per_bed": 0.5, "doctors_per_bed": 0.15,            # = 1:6 and 1:20 per shift x 3 shifts
    "medicine_use_multiplier": 1.0,
    # Risk-flag planning scenario: "X% of the risk-flagged population may need hospital care"
    "risk_flag": {
        "incidence_pct": {"Watch": 0.01, "High Alert": 0.03, "Critical": 0.06},   # % of the district population falling ill per week at each level
        "care_pct": 10.0,                                                          # X%: share of those who may need hospital care
        "blended_los_days": 3.5, "icu_pct_of_admissions": 5.0,
    },
    # Redistribution rules
    "redistribution": {
        "overload_pct": 95.0,            # a facility projected at/over this occupancy is "overloaded"
        "target_pct": 90.0,              # try to bring it back to this
        "receiver_ceiling_pct": 80.0,    # a receiver may be filled up to this
        "max_transfer_km": 80.0,         # only nearby facilities (same district or an adjacent one)
        "med_low_days": 7.0, "med_target_days": 14.0, "med_surplus_days": 21.0,   # days of cover
        "min_transfer_beds": 2,
    },
}
# Allowed ranges (validated on save and on what-if): (min, max)
BOUNDS = {"admission_rate": (0.0, 1.0), "los_days": (0.5, 30.0), "icu_rate": (0.0, 1.0), "icu_los_days": (0.5, 30.0), "nurses_per_bed": (0.0, 5.0),
          "doctors_per_bed": (0.0, 2.0), "medicine_use_multiplier": (0.1, 5.0), "incidence_pct": (0.0, 5.0), "care_pct": (0.0, 100.0), "blended_los_days": (0.5, 30.0),
          "icu_pct_of_admissions": (0.0, 100.0), "overload_pct": (50.0, 150.0), "target_pct": (30.0, 120.0), "receiver_ceiling_pct": (30.0, 100.0),
          "max_transfer_km": (5.0, 400.0), "med_low_days": (1.0, 60.0), "med_target_days": (2.0, 90.0), "med_surplus_days": (3.0, 180.0), "min_transfer_beds": (1, 100)}
METHODS = ("cases", "risk_flag", "higher_of")


def merge_assumptions(overrides: dict | None) -> dict:
    """DEFAULTS overlaid with `overrides` (deep). Raises ValueError on unknown keys or out-of-range values."""
    A = copy.deepcopy(DEFAULT_ASSUMPTIONS)

    def apply(dst: dict, src: dict, path: str = ""):
        for k, v in src.items():
            if k not in dst:
                raise ValueError(f"Unknown assumption '{path}{k}'")
            if isinstance(dst[k], dict):
                if not isinstance(v, dict):
                    raise ValueError(f"'{path}{k}' must be an object")
                apply(dst[k], v, f"{path}{k}.")
            elif k == "method":
                if v not in METHODS:
                    raise ValueError(f"method must be one of {', '.join(METHODS)}")
                dst[k] = v
            else:
                lo, hi = BOUNDS.get(path.split(".")[-2] if path.endswith(".") and path.split(".")[-2] in BOUNDS else k, BOUNDS.get(k, (None, None)))
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise ValueError(f"'{path}{k}' must be a number")
                if lo is not None and not (lo <= v <= hi):
                    raise ValueError(f"'{path}{k}' = {v} is outside the allowed range {lo}–{hi}")
                dst[k] = v
    apply(A, overrides or {})
    r = A["redistribution"]
    if r["target_pct"] > r["overload_pct"]:
        raise ValueError("redistribution.target_pct must not exceed overload_pct")
    return A


def load_assumptions(db) -> dict:
    from ..models import AppConfig
    row = db.get(AppConfig, "demand")
    try:
        return merge_assumptions(row.value if row else None)
    except ValueError:
        return merge_assumptions(None)     # a bad saved value must never break the pipeline


UNITS_PER_CASE = {
    "ors": {"diarrheal": 4.0, "heat_illness": 3.0},
    "iv_fluids": {"diarrheal": 0.5, "dengue": 1.5, "heat_illness": 1.5, "malaria": 0.5},
    "paracetamol": {"dengue": 3.0, "chikungunya": 3.0, "malaria": 3.0},
    "act_antimalarial": {"malaria": 1.0},
    "dengue_test_kits": {"dengue": 2.0},
    "zinc": {"diarrheal": 1.0},
    "heatstroke_kits": {"heat_illness": 0.3},
}
def assumption_lines(A: dict) -> list[str]:
    rf, rd = A["risk_flag"], A["redistribution"]
    lines = [
        "Predicted cases come from the per-category XGBoost forecast for the next surveillance week, split across diseases by their recent share.",
        "Surge = predicted cases minus typical (baseline) cases for the season; baseline demand is already in today's occupancy.",
        "Share of cases admitted (adjustable): " + ", ".join(f"{DISEASE_NAME[d]} {v * 100:g}%" for d, v in A["admission_rate"].items()) + ".",
        "Average stay in days (adjustable): " + ", ".join(f"{DISEASE_NAME[d]} {v:g}" for d, v in A["los_days"].items()) + f"; ICU stay {A['icu_los_days']:g} d.",
        "ICU need, share of cases (adjustable): " + ", ".join(f"{DISEASE_NAME[d]} {v * 100:g}%" for d, v in A["icu_rate"].items()) + ".",
        f"Extra staff per surge bed (adjustable): {A['nurses_per_bed']:g} nurses and {A['doctors_per_bed']:g} doctors (1:6 and 1:20 per shift, 3 shifts).",
        "Medicine need = surge cases x units per case" + (f" x {A['medicine_use_multiplier']:g} (adjustable multiplier)" if A["medicine_use_multiplier"] != 1 else " (adjustable multiplier, currently 1.0)") + "; compared with district-wide stock.",
        "Free beds = total - occupied at the latest hospital snapshot; patients are assumed able to use any hospital in the district.",
        "Reported cases are assumed to capture hospital-seeking illness; if under-reporting is suspected, demand is understated.",
        f"Planning method (adjustable): {A['method']} — " + {"cases": "projected from the case forecast.", "risk_flag": "projected from the risk-flagged share of the population.", "higher_of": "the larger of the case-forecast and risk-flag projections."}[A["method"]],
        f"Risk-flag scenario (adjustable): at Watch/High Alert/Critical, {rf['incidence_pct']['Watch']:g}% / {rf['incidence_pct']['High Alert']:g}% / {rf['incidence_pct']['Critical']:g}% "
        f"of the district population may fall ill per week, and {rf['care_pct']:g}% of them may need hospital care (stay {rf['blended_los_days']:g} d, {rf['icu_pct_of_admissions']:g}% to ICU).",
        f"Redistribution rules (adjustable): a facility projected ≥ {rd['overload_pct']:g}% occupied is overloaded; relieve it to {rd['target_pct']:g}%; receivers may fill to {rd['receiver_ceiling_pct']:g}%; "
        f"only facilities within {rd['max_transfer_km']:g} km (same or adjacent district); medicines: low < {rd['med_low_days']:g} d cover, target {rd['med_target_days']:g} d, surplus > {rd['med_surplus_days']:g} d.",
        "These are planning assumptions, not hard predictions: change them and the projections change.",
    ]
    return lines


def per_disease_forecast(clean: CleanData, fsvc: ForecastService, det: DetectionSettings) -> dict[int, dict]:
    """Predicted / baseline / surge cases per disease for each district (independent of the admission assumptions)."""
    preds = fsvc.get()["preds"]
    out: dict[int, dict] = {}
    for did in clean.districts.index:
        did = int(did)
        per_dis = {}
        for cat, diseases in DISEASES_BY_CAT.items():
            p = preds.get((did, cat))
            if not p:
                continue
            recents = {d: counts_series(clean, did, d).dropna().tail(3).mean() for d in diseases if (did, d) in clean.rate}
            tot = sum(v for v in recents.values() if v == v) or 0.0
            for d in diseases:
                share = (recents.get(d, 0.0) / tot) if tot else 1.0 / len(diseases)
                pred = p["cases_next"] * share
                c = counts_series(clean, did, d)
                exp, _, _ = expected_and_scale(c, len(c) - 1, det)
                base = float(exp) if exp is not None else float(c.dropna().tail(4).mean() or 0.0)
                per_dis[d] = {"predicted": round(pred, 1), "baseline": round(base, 1), "surge": round(max(0.0, pred - base), 1)}
        out[did] = per_dis
    return out


def district_demand(per_dis: dict, r: dict, A: dict, target_week: str | None) -> dict:
    """Pure: demand vs capacity for one district under assumptions A (case-forecast method)."""
    HOSP_RATE, LOS_DAYS, ICU_RATE, ICU_LOS = A["admission_rate"], A["los_days"], A["icu_rate"], A["icu_los_days"]
    surge_adm = {d: v["surge"] * HOSP_RATE[d] for d, v in per_dis.items()}
    beds_surge = sum(surge_adm[d] * LOS_DAYS[d] / 7.0 for d in surge_adm)
    icu_surge = sum(per_dis[d]["surge"] * ICU_RATE[d] * ICU_LOS / 7.0 for d in per_dis)
    return _capacity_view(per_dis, r, A, beds_surge, icu_surge, target_week, basis="cases")


def _capacity_view(per_dis: dict, r: dict, A: dict, beds_surge: float, icu_surge: float, target_week: str | None, basis: str) -> dict:
    beds_t, beds_o = r.get("beds_total", 0), r.get("beds_occupied", 0)
    icu_t, icu_o = r.get("icu_total", 0), r.get("icu_occupied", 0)
    free_beds, free_icu = max(0, beds_t - beds_o), max(0, icu_t - icu_o)
    proj_occ = 100 * (beds_o + beds_surge) / beds_t if beds_t else None
    proj_icu = 100 * (icu_o + icu_surge) / icu_t if icu_t else None
    bed_gap, icu_gap = max(0.0, beds_surge - free_beds), max(0.0, icu_surge - free_icu)
    nurses, doctors = math.ceil(beds_surge * A["nurses_per_bed"]), math.ceil(beds_surge * A["doctors_per_bed"])
    mult = A["medicine_use_multiplier"]
    meds = []
    for code, item in SUPPLY_ITEMS.items():
        per = UNITS_PER_CASE.get(code, {})
        incr = sum(per_dis.get(d, {}).get("surge", 0.0) * u for d, u in per.items()) * mult
        need_total = sum(per_dis.get(d, {}).get("predicted", 0.0) * u for d, u in per.items()) * mult
        s = r.get("stock", {}).get(code, {"units": 0.0, "daily_use": 0.0})
        daily = s["daily_use"] + incr / 7.0
        cover = s["units"] / daily if daily > 0 else None
        short = max(0.0, 7 * s["daily_use"] + incr - s["units"])
        meds.append({"item": code, "name": item.name, "unit": item.unit, "stock": round(s["units"]), "current_daily_use": round(s["daily_use"], 1),
                     "surge_units_7d": round(incr), "projected_need_7d": round(need_total), "projected_days_cover": round(cover, 1) if cover is not None else None,
                     "shortfall_units": round(short), "status": "shortfall" if short > 0 else "tight" if cover is not None and cover < 10 else "ok"})
    at_risk = [m for m in meds if m["surge_units_7d"] > 0 and m["status"] != "ok"]
    gap = "shortfall" if (bed_gap > 0 or icu_gap > 0 or any(m["status"] == "shortfall" for m in at_risk) or (proj_occ or 0) >= 95) else \
          "watch" if ((proj_occ or 0) >= 85 or (proj_icu or 0) >= 90 or at_risk) else "none"
    return {"gap_level": gap, "diseases": per_dis, "basis": basis,
            "beds": {"total": beds_t, "occupied": beds_o, "free": free_beds, "surge_needed": round(beds_surge, 1), "projected_occupancy_pct": round(proj_occ, 1) if proj_occ is not None else None, "gap": round(bed_gap, 1)},
            "icu": {"total": icu_t, "occupied": icu_o, "free": free_icu, "surge_needed": round(icu_surge, 1), "projected_occupancy_pct": round(proj_icu, 1) if proj_icu is not None else None, "gap": round(icu_gap, 1)},
            "staff": {"extra_nurses_needed": nurses, "extra_doctors_needed": doctors, "vacant_nurses": r.get("vacant_nurses", 0), "vacant_doctors": r.get("vacant_doctors", 0)},
            "medicines": meds, "assumptions": assumption_lines(A), "target_week": target_week}


def run(clean: CleanData, fsvc: ForecastService, ready: dict, det: DetectionSettings, A: dict | None = None) -> tuple[dict, dict]:
    t0 = time.time()
    A = A or DEFAULT_ASSUMPTIONS
    tw = fsvc.get()["target_week"]
    pdf = per_disease_forecast(clean, fsvc, det)
    out = {did: district_demand(per_dis, ready.get(did, {}), A, tw) for did, per_dis in pdf.items()}
    n_short = sum(1 for v in out.values() if v["gap_level"] == "shortfall")
    n_watch = sum(1 for v in out.values() if v["gap_level"] == "watch")
    step = trace_step("demand_forecasting", t0, f"Predicted demand vs capacity for {len(out)} districts: {n_short} with a projected shortfall, {n_watch} on watch; "
                      f"{len(assumption_lines(A))} explicit, adjustable assumptions attached")
    return out, step

ASSUMPTIONS = assumption_lines(DEFAULT_ASSUMPTIONS)
