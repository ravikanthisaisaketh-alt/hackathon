"""Weather Intelligence Agent.

Turns raw weather into the three hazard indices the spec asks for, with uncertainty:
  rain -> mosquito-breeding risk (lagged 2-5 weeks, temperature-gated)
  heavy rain / flooding -> water-contamination risk (IMD heavy-rain bands)
  heat streaks -> heat-stress risk (>=40 C days; IMD heatwave practice)
Forecast skill (RMSE of archived forecasts vs. what was observed) sets the uncertainty band shown on
every forecast-derived number. If skill can't be fetched, a generic assumed error is used and labelled.

IMPORTANT: these indices are risk FACTORS. They never establish an outbreak on their own; the risk agent
gates them by case evidence (see agents/risk.py).
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

import httpx
import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AppConfig, utcnow
from . import weather_models as wm
from .common import clip01, sat, trace_step
from .integration import CleanData

log = logging.getLogger(__name__)
HEAVY_RAIN_MM = 64.5          # IMD "heavy rain" lower bound (24 h)
HEAT_DAY_C = 40.0
ASSUMED_ERR = {"tmax": 1.5, "rain_rel": 0.5}
# Measured skill compares day-ahead forecasts with near-identical model analyses, which understates real error and applies to
# short lead times only. Floor it at typical NWP error and let it grow with lead time.
FLOOR_TMAX_C, FLOOR_RAIN_MM, LEAD_GROWTH = 0.8, 2.0, 0.2


def _temp_suit(t: float) -> float:
    return float(np.exp(-(((t - 28.0) / 7.0) ** 2)))


def refresh_skill(db: Session, clean: CleanData, allow_network: bool = True) -> dict:
    """Forecast skill per district from Open-Meteo's archived forecasts vs. observations. Cached 24 h."""
    row = db.get(AppConfig, "weather_skill")
    if row and (utcnow() - utcnow().__class__.fromisoformat(row.value["fetched_at"])).total_seconds() < 86400:
        return row.value
    if not allow_network:
        return row.value if row else {}
    try:
        d = clean.districts
        end = clean.ref_date - pd.Timedelta(days=1)
        start = end - pd.Timedelta(days=27)
        r = httpx.get("https://historical-forecast-api.open-meteo.com/v1/forecast", timeout=60, params={
            "latitude": ",".join(f"{x:.4f}" for x in d["lat"]), "longitude": ",".join(f"{x:.4f}" for x in d["lon"]),
            "start_date": start.date().isoformat(), "end_date": end.date().isoformat(),
            "daily": "temperature_2m_max,precipitation_sum", "timezone": "Asia/Kolkata"})
        r.raise_for_status()
        payload = r.json()
        out = {"fetched_at": utcnow().isoformat(), "source": "open-meteo historical-forecast vs observed", "districts": {}}
        for did, loc in zip(d.index, payload):
            f = pd.DataFrame({"date": pd.to_datetime(loc["daily"]["time"]), "f_tmax": loc["daily"]["temperature_2m_max"], "f_rain": loc["daily"]["precipitation_sum"]})
            o = clean.wx_obs[clean.wx_obs["district_id"] == did][["date", "tmax", "rain"]]
            m = f.merge(o, on="date").dropna()
            if len(m) < 10:
                continue
            out["districts"][str(int(did))] = {
                "n": int(len(m)), "tmax_rmse": round(float(np.sqrt(((m.f_tmax - m.tmax) ** 2).mean())), 2),
                "tmax_bias": round(float((m.f_tmax - m.tmax).mean()), 2), "rain_rmse": round(float(np.sqrt(((m.f_rain - m.rain) ** 2).mean())), 2),
                "pairs": [{"date": x.date.date().isoformat(), "f_tmax": float(x.f_tmax), "o_tmax": float(x.tmax), "f_rain": float(x.f_rain), "o_rain": float(x.rain)} for x in m.tail(14).itertuples()]}
        if row:
            row.value = out
        else:
            db.add(AppConfig(key="weather_skill", value=out))
        db.flush()
        return out
    except Exception as e:  # noqa: BLE001 - uncertainty falls back to assumed error, clearly labelled
        log.warning("weather skill unavailable: %s", e)
        return row.value if row else {}


def _runs(flags: list[bool]) -> int:
    best = cur = 0
    for f in flags:
        cur = cur + 1 if f else 0
        best = max(best, cur)
    return best


def analyse(db: Session, clean: CleanData, allow_network: bool = True) -> tuple[dict, dict]:
    t0 = time.time()
    skill = refresh_skill(db, clean, allow_network)
    sk = skill.get("districts", {})
    ref = clean.ref_date
    out: dict[int, dict] = {}
    for did in clean.districts.index:
        o = clean.wx_obs[clean.wx_obs["district_id"] == did].set_index("date").sort_index()
        f = clean.wx_fc[clean.wx_fc["district_id"] == did].set_index("date").sort_index()
        s = sk.get(str(int(did)))
        tmax_err = max(s["tmax_rmse"], FLOOR_TMAX_C) if s else ASSUMED_ERR["tmax"]
        rain_err = max(s["rain_rmse"], FLOOR_RAIN_MM) if s else None

        def win(a, b, col="rain"):
            return o.loc[(o.index >= ref - pd.Timedelta(days=a)) & (o.index <= ref - pd.Timedelta(days=b)), col]
        rain7 = float(win(6, 0).sum())
        rain28 = float(win(27, 0).sum())
        lag = float(win(34, 14).sum()) / 3.0                       # mean weekly rain 2-5 weeks back
        tmean = float(((o["tmax"] + o["tmin"]) / 2)[o.index >= ref - pd.Timedelta(days=13)].mean()) if len(o) else 28.0
        rain3d_obs = float(o["rain"].rolling(3, min_periods=1).sum()[o.index >= ref - pd.Timedelta(days=6)].max()) if len(o) else 0.0
        max1d_obs = float(win(6, 0).max()) if len(o) else 0.0
        fc_rain = f["rain"].fillna(0)
        fc_rain7 = float(fc_rain.sum())
        fc_rain3d = float(fc_rain.rolling(3, min_periods=1).sum().max()) if len(f) else 0.0
        fc_tmax = f["tmax"].dropna()
        tmax_peak = float(fc_tmax.max()) if len(fc_tmax) else None

        # heat streak: last 7 observed days continuing into the forecast
        series = list(o["tmax"].tail(7)) + list(f["tmax"])
        streak = _runs([(x is not None and not np.isnan(x) and x >= HEAT_DAY_C) for x in series])
        streak_lo = _runs([(x is not None and not np.isnan(x) and x - tmax_err >= HEAT_DAY_C) for x in series])
        streak_hi = _runs([(x is not None and not np.isnan(x) and x + tmax_err >= HEAT_DAY_C) for x in series])
        amax = float(pd.concat([o["atmax"].tail(7), f["atmax"]]).max()) if len(o) else None

        # disease-specific environmental models (agents/weather_models.py): named patterns per category, with ranges from forecast uncertainty
        rain_rel = float(np.clip((rain_err if rain_err is not None else ASSUMED_ERR["rain_rel"] * max(fc_rain7, 1.0)) / max(fc_rain7, 1.0), 0.15, 0.8))
        models, _feat = wm.evaluate(o, f, ref, rain_rel, tmax_err)
        idx = {"mosquito": models["vector_borne"]["index"], "flood": models["waterborne"]["index"], "heat": models["heat"]["index"]}
        idx_range = {"mosquito": models["vector_borne"]["range"], "flood": models["waterborne"]["range"], "heat": models["heat"]["range"]}
        out[int(did)] = {
            "ref_date": ref.date().isoformat(),
            "observed": {"rain_7d_mm": round(rain7, 1), "rain_28d_mm": round(rain28, 1), "rain_lag_2_5w_weekly_mm": round(lag, 1),
                         "tmean_14d_c": round(tmean, 1), "max_3d_rain_mm": round(rain3d_obs, 1), "max_1d_rain_mm": round(max1d_obs, 1),
                         "heavy_rain_days_7d": int((win(6, 0) >= HEAVY_RAIN_MM).sum())},
            "forecast": {"rain_7d_mm": round(fc_rain7, 1), "rain_max_3d_mm": round(fc_rain3d, 1), "tmax_peak_c": tmax_peak,
                         "heat_streak_days": streak, "heat_streak_range": [streak_lo, streak_hi], "apparent_tmax_peak_c": amax},
            "models": models,
            "indices": {k: round(v, 3) for k, v in idx.items()},
            "index_range": {k: [round(v[0], 3), round(v[1], 3)] for k, v in idx_range.items()},
            "uncertainty": {"tmax_rmse_c": round(tmax_err, 2), "rain_rmse_mm": round(rain_err, 2) if rain_err is not None else None, "lead_growth": LEAD_GROWTH,
                            "measured_tmax_rmse_c": s["tmax_rmse"] if s else None, "measured_rain_rmse_mm": s["rain_rmse"] if s else None,
                            "basis": "measured on day-ahead forecasts (28 d), floored at typical forecast error; grows ~20%/day of lead time" if s else "assumed (no skill data)",
                            "n_days": s["n"] if s else 0},
            "forecast_vs_observed": s["pairs"] if s else [],
        }
    fired = {c: sum(1 for v in out.values() if v["models"][c]["triggered"]) for c in wm.MODELS}
    step = trace_step("weather_intelligence", t0,
                      f"Disease-specific weather models for {len(out)} districts — patterns triggered in: vector-borne {fired['vector_borne']}, water-borne {fired['waterborne']}, heat {fired['heat']} districts; uncertainty from "
                      f"{'real forecast-vs-observed skill' if sk else 'assumed error (skill unavailable)'}",
                      skill_basis="measured" if sk else "assumed", triggered_districts=fired)
    return out, step
