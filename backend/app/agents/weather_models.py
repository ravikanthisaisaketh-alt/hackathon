"""Disease-specific environmental models (9.4 #4), used inside the Weather Intelligence Agent.

Each disease category has its OWN weather-correlation logic, built from named patterns. A pattern has a rule, an
observed value, a threshold, and a strength 0..1; it "fires" (triggered) at strength >= TRIGGER. The UI shows exactly
which patterns fired — not just one combined number.

  vector_borne  rainfall + standing water  -> breeding window (separate weightings for dengue / malaria / chikungunya)
  waterborne    prolonged rain / flooding  -> contamination
  heat          consecutive extreme-heat days (+ severity, heat-stress, warm nights)

These are RISK FACTORS only. The risk agent still gates them by case evidence (weather alone can never reach Watch).
All thresholds are in the constants below so they can be reviewed/tuned.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRIGGER = 0.35
HEAVY_RAIN_MM = 64.5     # IMD "heavy rain" (24 h)
HEAT_DAY_C = 40.0        # IMD heatwave practice (plains)
WET_DAY_MM = 10.0


def _sat(x: float) -> float:
    return x / (1.0 + x) if x > 0 else 0.0


def _clip(x: float) -> float:
    return 0.0 if x is None or (isinstance(x, float) and np.isnan(x)) else max(0.0, min(1.0, float(x)))


def _temp_suit(t: float) -> float:
    return float(np.exp(-(((t - 28.0) / 7.0) ** 2)))


def _run(flags) -> int:
    best = cur = 0
    for f in flags:
        cur = cur + 1 if f else 0
        best = max(best, cur)
    return best


# --------------------------------------------------------------------------------------------------
# features
# --------------------------------------------------------------------------------------------------
def features(o: pd.DataFrame, f: pd.DataFrame, ref: pd.Timestamp, rain_scale: float = 1.0, tmax_shift: float = 0.0) -> dict:
    """Weather features from observed (o) and forecast (f) daily frames (indexed by date). rain_scale/tmax_shift perturb
    the FORECAST only (used to turn forecast uncertainty into a range)."""
    f = f.copy()
    if len(f):
        f["rain"] = f["rain"].fillna(0) * rain_scale
        f["tmax"] = f["tmax"] + tmax_shift
        if "atmax" in f:
            f["atmax"] = f["atmax"] + tmax_shift
    def win(a, b, col="rain", frame=o):
        return frame.loc[(frame.index >= ref - pd.Timedelta(days=a)) & (frame.index <= ref - pd.Timedelta(days=b)), col]
    rain = o["rain"] if len(o) else pd.Series(dtype=float)
    last14 = win(13, 0)
    r3 = rain.rolling(3, min_periods=1).sum()
    tmean = ((o["tmax"] + o["tmin"]) / 2) if len(o) else pd.Series(dtype=float)
    t14 = tmean[o.index >= ref - pd.Timedelta(days=13)] if len(o) else tmean
    rh14 = o["rh"][o.index >= ref - pd.Timedelta(days=13)] if len(o) else pd.Series(dtype=float)
    humid_warm = int(((rh14 >= 70) & (t14 >= 25) & (t14 <= 32)).sum()) if len(t14) else 0
    fc_rain = f["rain"].fillna(0) if len(f) else pd.Series(dtype=float)
    tmax_series = list(o["tmax"].tail(7)) + (list(f["tmax"]) if len(f) else [])
    tmin_series = list(o["tmin"].tail(7)) + (list(f["tmin"]) if len(f) else [])
    atmax = pd.concat([o["atmax"].tail(7), f["atmax"] if len(f) else pd.Series(dtype=float)])
    ok = lambda x: x is not None and not (isinstance(x, float) and np.isnan(x))
    return {
        "lag_rain_weekly": float(win(34, 14).sum()) / 3.0,            # mean weekly rain 2-5 weeks ago (larval development window)
        "rain_7d": float(win(6, 0).sum()), "rain_28d": float(win(27, 0).sum()),
        "rain_prior_20d": float(win(27, 8).sum()),                     # the 20 days before the last week (dryness before a flush)
        "max3d_14d": float(r3[o.index >= ref - pd.Timedelta(days=13)].max()) if len(rain) else 0.0,
        "heavy_days_14d": int((last14 >= HEAVY_RAIN_MM).sum()),
        "wet_run": _run([x >= WET_DAY_MM for x in win(9, 0)]),         # longest run of wet days in the last 10 days
        "humid_warm_days": humid_warm, "tmean_14d": float(t14.mean()) if len(t14) else 28.0,
        "fc_rain_7d": float(fc_rain.sum()), "fc_max3d": float(fc_rain.rolling(3, min_periods=1).sum().max()) if len(fc_rain) else 0.0,
        "fc_wet_run": _run([x >= WET_DAY_MM for x in fc_rain]),
        "hot_streak": _run([ok(x) and x >= HEAT_DAY_C for x in tmax_series]),
        "tmax_peak": float(max([x for x in tmax_series if ok(x)], default=0.0)),
        "atmax_peak": float(atmax.max()) if len(atmax.dropna()) else 0.0,
        "hot_days_7d": int(sum(1 for x in list(o["tmax"].tail(7)) if ok(x) and x >= 38.0)),
        "warm_night_run": _run([ok(x) and x >= 30.0 for x in tmin_series]),
    }


# --------------------------------------------------------------------------------------------------
# pattern helpers
# --------------------------------------------------------------------------------------------------
def _p(pid, label, rule, value, unit, threshold, strength, window, weight=None, kind="driver", note=None):
    s = round(_clip(strength), 3)
    return {"id": pid, "label": label, "rule": rule, "value": round(float(value), 1), "unit": unit, "threshold": threshold, "strength": s,
            "triggered": s >= TRIGGER if kind == "driver" else s > 0, "window": window, "weight": weight, "kind": kind, "note": note}


# --------------------------------------------------------------------------------------------------
# vector-borne: rainfall + standing water -> breeding window
# --------------------------------------------------------------------------------------------------
VECTOR_WEIGHTS = {  # breeding, standing, forecast, humid  (each set sums to 1)
    "dengue":      {"v_breeding": 0.30, "v_standing": 0.30, "v_forecast": 0.20, "v_humid": 0.20},   # Aedes: container pools, short pulses, humidity
    "chikungunya": {"v_breeding": 0.35, "v_standing": 0.30, "v_forecast": 0.15, "v_humid": 0.20},   # Aedes
    "malaria":     {"v_breeding": 0.45, "v_standing": 0.20, "v_forecast": 0.15, "v_humid": 0.20},   # Anopheles: sustained rain, pooling
}


def vector_model(x: dict) -> dict:
    wet_gate = _clip((x["rain_28d"] - 30.0) / 90.0)      # humidity matters only after a genuinely wet month (>= ~120 mm / 28 d for full weight)
    pats = [
        _p("v_breeding", "Rain 2–5 weeks ago (larval development window)", "mean weekly rain 14–34 days ago ≥ ~27 mm", x["lag_rain_weekly"], "mm/wk", 27, _sat(x["lag_rain_weekly"] / 50.0), "days 14–34 ago"),
        _p("v_standing", "Standing water after heavy rain", "≥ ~60 mm of rain in any 3 days within the last 14 days leaves pools", x["max3d_14d"], "mm/3 d", 60, _clip(x["max3d_14d"] / 150.0), "last 14 days"),
        _p("v_forecast", "Forecast rain refilling breeding sites", "≥ ~32 mm forecast over the next 7 days", x["fc_rain_7d"], "mm/7 d", 32, _sat(x["fc_rain_7d"] / 60.0), "next 7 days"),
        _p("v_humid", "Warm, humid spell (mosquito survival)", "≥ 5 of the last 14 days with humidity ≥ 70% and mean temp 25–32 °C (counts only after a wet month: ~30 mm/28 d gives no weight, ~120 mm gives full weight)",
           x["humid_warm_days"], "days/14", 5, (x["humid_warm_days"] / 14.0) * wet_gate, "last 14 days"),
    ]
    dry_gate = 0.4 if x["rain_28d"] < 15 else 1.0
    temp_gate = _temp_suit(x["tmean_14d"])
    inhibitors = [
        _p("v_dry", "Dry spell suppresses breeding", "less than 15 mm of rain in the last 28 days", x["rain_28d"], "mm/28 d", 15, 1.0 - dry_gate, "last 28 days", kind="inhibitor", note=f"× {dry_gate:.1f}"),
        _p("v_temp", "Temperature outside the breeding range", "mean temp far from ~28 °C slows mosquito development", x["tmean_14d"], "°C", 28, 1.0 - temp_gate, "last 14 days", kind="inhibitor", note=f"× {temp_gate:.2f}"),
    ]
    by_disease = {}
    for dis, w in VECTOR_WEIGHTS.items():
        by_disease[dis] = round(_clip(sum(w[p["id"]] * p["strength"] for p in pats)) * dry_gate * temp_gate, 3)
    lead = max(by_disease, key=by_disease.get)
    for p in pats:
        p["weight"] = VECTOR_WEIGHTS[lead][p["id"]]
    idx = by_disease[lead]
    return {"index": idx, "by_disease": by_disease, "lead_disease": lead, "patterns": pats + inhibitors, "gates": {"dry": dry_gate, "temperature": round(temp_gate, 3)}}


# --------------------------------------------------------------------------------------------------
# waterborne: prolonged rain / flooding -> contamination
# --------------------------------------------------------------------------------------------------
WATER_WEIGHTS = {"w_prolonged": 0.25, "w_flood": 0.35, "w_forecast": 0.15, "w_flush": 0.15, "w_heat_dry": 0.10}


def water_model(x: dict) -> dict:
    flush = _clip(x["rain_7d"] / 120.0) if (x["rain_prior_20d"] < 30 and x["rain_7d"] >= 50) else 0.0
    heat_dry = 0.6 if (x["hot_days_7d"] >= 3 and x["rain_28d"] < 30) else 0.0
    pats = [
        _p("w_prolonged", "Prolonged rain", "≥ 3 consecutive wet days (≥ 10 mm) in the last 10 days", x["wet_run"], "days", 3, _clip((x["wet_run"] - 1) / 4.0), "last 10 days", WATER_WEIGHTS["w_prolonged"]),
        _p("w_flood", "Flooding-level downpour", "≥ ~80 mm of rain in any 3 days within the last 14 days (heavy-rain bands)", x["max3d_14d"], "mm/3 d", 80, _clip((x["max3d_14d"] - 40.0) / 110.0), "last 14 days", WATER_WEIGHTS["w_flood"]),
        _p("w_forecast", "Heavy rain forecast", "≥ ~80 mm forecast in any 3 days of the next 7", x["fc_max3d"], "mm/3 d", 80, _clip((x["fc_max3d"] - 40.0) / 110.0), "next 7 days", WATER_WEIGHTS["w_forecast"]),
        _p("w_flush", "First flush after a dry spell", "≥ 50 mm this week following a dry spell (< 30 mm in the 20 days before) washes contaminants into sources", x["rain_7d"], "mm/7 d", 50, flush, "last 28 days", WATER_WEIGHTS["w_flush"]),
        _p("w_heat_dry", "Heat and dry spell concentrating contamination", "≥ 3 days ≥ 38 °C in the last week with < 30 mm rain in 28 days", x["hot_days_7d"], "days", 3, heat_dry, "last 28 days", WATER_WEIGHTS["w_heat_dry"]),
    ]
    idx = _clip(sum(WATER_WEIGHTS[p["id"]] * p["strength"] for p in pats))
    return {"index": round(idx, 3), "patterns": pats}


# --------------------------------------------------------------------------------------------------
# heat: consecutive extreme-heat days
# --------------------------------------------------------------------------------------------------
HEAT_WEIGHTS = {"h_streak": 0.45, "h_severe": 0.25, "h_apparent": 0.15, "h_nights": 0.15}


def heat_model(x: dict) -> dict:
    pats = [
        _p("h_streak", "Consecutive extreme-heat days", f"≥ 2 consecutive days with max temp ≥ {HEAT_DAY_C:.0f} °C (last week + forecast)", x["hot_streak"], "days", 2, _clip(x["hot_streak"] / 5.0), "last 7 d + next 7 d", HEAT_WEIGHTS["h_streak"]),
        _p("h_severe", "Severe heat peak", "peak max temp ≥ ~42 °C", x["tmax_peak"], "°C", 42, _clip((x["tmax_peak"] - 40.0) / 6.0), "last 7 d + next 7 d", HEAT_WEIGHTS["h_severe"]),
        _p("h_apparent", "Heat stress (apparent temperature)", "apparent (feels-like) max ≥ ~44 °C", x["atmax_peak"], "°C", 44, _clip((x["atmax_peak"] - 41.0) / 8.0), "last 7 d + next 7 d", HEAT_WEIGHTS["h_apparent"]),
        _p("h_nights", "Warm nights (no overnight recovery)", "≥ 2 consecutive nights with min temp ≥ 30 °C", x["warm_night_run"], "nights", 2, _clip(x["warm_night_run"] / 3.0), "last 7 d + next 7 d", HEAT_WEIGHTS["h_nights"]),
    ]
    return {"index": round(_clip(sum(HEAT_WEIGHTS[p["id"]] * p["strength"] for p in pats)), 3), "patterns": pats}


MODELS = {"vector_borne": vector_model, "waterborne": water_model, "heat": heat_model}
HEADLINE_PREFIX = {"vector_borne": "Mosquito breeding window", "waterborne": "Water-contamination risk", "heat": "Heat-stress risk"}


def headline(cat: str, m: dict) -> str:
    fired = [p for p in m["patterns"] if p["kind"] == "driver" and p["triggered"]]
    if not fired:
        return f"{HEADLINE_PREFIX[cat]}: no pattern triggered"
    top = sorted(fired, key=lambda p: -p["strength"] * (p.get("weight") or 0.2))[:3]
    return f"{HEADLINE_PREFIX[cat]} — " + "; ".join(f"{p['label'].lower()} ({p['value']:g} {p['unit']})" for p in top)


def evaluate(o: pd.DataFrame, f: pd.DataFrame, ref: pd.Timestamp, rain_rel: float, tmax_err: float) -> dict:
    """Run all three models: nominal, plus low/high variants from forecast uncertainty -> index range."""
    nominal = features(o, f, ref)
    lo = features(o, f, ref, rain_scale=max(0.0, 1 - rain_rel), tmax_shift=-tmax_err)
    hi = features(o, f, ref, rain_scale=1 + rain_rel, tmax_shift=+tmax_err)
    out = {}
    for cat, fn in MODELS.items():
        m = fn(nominal)
        a, b = fn(lo)["index"], fn(hi)["index"]
        m["range"] = [round(min(a, b, m["index"]), 3), round(max(a, b, m["index"]), 3)]
        m["triggered"] = [p["id"] for p in m["patterns"] if p["kind"] == "driver" and p["triggered"]]
        m["headline"] = headline(cat, m)
        out[cat] = m
    return out, nominal
