"""Data freshness indicators (task 1).

Each source reports: when the newest *data* is dated, when we last *fetched/loaded* it, an age, and a
traffic-light status. Thresholds are in config. A failed weather refresh does NOT reset the clock: the
status keeps aging and the last error is surfaced, so stale data is never presented as fresh.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    District, HospitalStatus, HospitalSupply, IngestionRun, WeatherForecast, WeatherObservation, WeeklyCase, utcnow,
)
from ..timeutil import ist_today


def _status(age: float | None, fresh: float, stale: float) -> str:
    if age is None:
        return "missing"
    return "fresh" if age <= fresh else "aging" if age <= stale else "stale"


def _ago(delta: timedelta) -> str:
    h = delta.total_seconds() / 3600
    return f"{int(delta.total_seconds() // 60)} min ago" if h < 1 else f"{h:.0f} h ago" if h < 48 else f"{delta.days} days ago"


def _provenance(db: Session, model, date_col, since) -> str:
    n_sim = db.scalar(select(func.count()).select_from(model).where(date_col >= since, model.source == "simulated")) or 0
    n_all = db.scalar(select(func.count()).select_from(model).where(date_col >= since)) or 0
    if n_all == 0:
        return "none"
    return "simulated" if n_sim == n_all else "uploaded" if n_sim == 0 else "mixed"


def compute_freshness(db: Session) -> list[dict]:
    s = get_settings()
    now, today = utcnow(), ist_today()
    out = []

    # ---- weather (live) ----
    ok = db.scalar(select(IngestionRun).where(IngestionRun.kind == "weather_forecast", IngestionRun.status == "success")
                   .order_by(IngestionRun.finished_at.desc()).limit(1))
    last = db.scalar(select(IngestionRun).where(IngestionRun.kind == "weather_forecast").order_by(IngestionRun.finished_at.desc()).limit(1))
    age_h = (now - ok.finished_at).total_seconds() / 3600 if ok and ok.finished_at else None
    newest_obs = db.scalar(select(func.max(WeatherObservation.date)))
    newest_fc = db.scalar(select(func.max(WeatherForecast.target_date)))
    detail = (f"Observed through {newest_obs}, forecast through {newest_fc}" if newest_obs else "No weather loaded yet")
    if last and last.status == "failed":
        detail += f". Latest refresh FAILED: {last.message}"
    out.append({
        "key": "weather", "label": "Weather (Open-Meteo)", "provenance": "live",
        "status": _status(age_h, s.weather_fresh_hours, s.weather_stale_hours),
        "last_data_date": newest_obs.isoformat() if newest_obs else None,
        "last_updated": ok.finished_at.isoformat() + "Z" if ok and ok.finished_at else None,
        "age": _ago(now - ok.finished_at) if ok and ok.finished_at else None,
        "cadence": f"auto-refresh every {s.weather_refresh_hours} h", "detail": detail,
        "records": db.scalar(select(func.count()).select_from(WeatherObservation)) or 0,
    })

    # ---- weekly cases ----
    wk = db.scalar(select(func.max(WeeklyCase.week_start)))
    age_d = (today - (wk + timedelta(days=6))).days if wk else None
    n_dist = db.scalar(select(func.count()).select_from(District)) or 0
    reported = db.scalar(select(func.count(func.distinct(WeeklyCase.district_id))).where(
        WeeklyCase.week_start == wk, WeeklyCase.report_status == "reported")) if wk else 0
    out.append({
        "key": "cases", "label": "Weekly disease cases", "provenance": _provenance(db, WeeklyCase, WeeklyCase.week_start, today - timedelta(weeks=8)),
        "status": _status(age_d, s.cases_fresh_days, s.cases_stale_days),
        "last_data_date": wk.isoformat() if wk else None, "last_updated": None,
        "age": f"week ended {age_d} days ago" if age_d is not None else None,
        "cadence": "weekly (CSV upload)",
        "detail": f"{reported}/{n_dist} districts reported for week of {wk}" if wk else "No case data loaded yet",
        "records": db.scalar(select(func.count()).select_from(WeeklyCase)) or 0,
    })

    # ---- hospital status + supplies ----
    for key, label, model in (("hospital_status", "Hospital beds & staff", HospitalStatus), ("hospital_supplies", "Medicines & supplies", HospitalSupply)):
        d = db.scalar(select(func.max(model.as_of)))
        age = (today - d).days if d else None
        out.append({
            "key": key, "label": label, "provenance": _provenance(db, model, model.as_of, today - timedelta(weeks=3)),
            "status": _status(age, s.hospital_fresh_days, s.hospital_stale_days),
            "last_data_date": d.isoformat() if d else None, "last_updated": None,
            "age": f"as of {age} days ago" if age is not None else None,
            "cadence": "weekly (CSV upload)", "detail": f"Latest snapshot dated {d}" if d else "No data loaded yet",
            "records": db.scalar(select(func.count()).select_from(model)) or 0,
        })
    return out
