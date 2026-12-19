"""'Data as of' for AI answers and automated explanations: the REAL timestamp of the data behind them, never the time an answer was generated.

Headline = when the analysis the answers read from was completed (IST, DD/MM/YYYY, HH:MM). Each underlying source is listed with its own
timestamp or date, because they update at different times (weather every few hours, hospital data weekly, case reports weekly)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import HospitalStatus, HospitalSupply, IngestionRun, WeeklyCase, utcnow
from ..timeutil import IST, ist_today
from . import risk_view as rv


def _ist(dt_utc_naive: datetime) -> datetime:
    return dt_utc_naive.replace(tzinfo=timezone.utc).astimezone(IST)


def stamp(dt_utc_naive: datetime) -> str:
    return _ist(dt_utc_naive).strftime("%d/%m/%Y, %H:%M")


def day(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def data_as_of(db: Session) -> dict:
    """{label, as_of_iso, available, sources[], note}. `available` is False when no analysis exists (there is no data to date)."""
    run = rv.latest_run(db)
    today = ist_today()
    sources = []
    if run and run.finished_at:
        sources.append({"key": "analysis", "label": "Risk analysis", "when": stamp(run.finished_at), "kind": "timestamp", "age_hours": round((utcnow() - run.finished_at).total_seconds() / 3600, 1)})
    wx = db.scalar(select(IngestionRun).where(IngestionRun.kind == "weather_forecast", IngestionRun.status == "success").order_by(IngestionRun.finished_at.desc()).limit(1))
    if wx and wx.finished_at:
        sources.append({"key": "weather", "label": "Weather (live)", "when": stamp(wx.finished_at), "kind": "timestamp", "age_hours": round((utcnow() - wx.finished_at).total_seconds() / 3600, 1)})
    wk = db.scalar(select(func.max(WeeklyCase.week_start)))
    if wk:
        sources.append({"key": "cases", "label": "Case reports", "when": f"week ending {day(wk + timedelta(days=6))}", "kind": "date", "age_days": (today - (wk + timedelta(days=6))).days})
    hs = db.scalar(select(func.max(HospitalStatus.as_of)))
    if hs:
        sources.append({"key": "hospital", "label": "Hospital beds and staff", "when": day(hs), "kind": "date", "age_days": (today - hs).days})
    sp = db.scalar(select(func.max(HospitalSupply.as_of)))
    if sp:
        sources.append({"key": "supplies", "label": "Medicines and supplies", "when": day(sp), "kind": "date", "age_days": (today - sp).days})
    if not run or not run.finished_at:
        return {"available": False, "label": "Data as of: not available (no analysis has been run yet)", "as_of": None, "sources": sources, "note": None}
    head = stamp(run.finished_at)
    stale = [s["label"] for s in sources if (s.get("age_days") is not None and s["age_days"] > 10) or (s.get("age_hours") is not None and s["key"] == "weather" and s["age_hours"] > 36)]
    note = ("The sources below were last updated at different times. " + (("Older than usual: " + ", ".join(stale) + ".") if stale else "")).strip()
    return {"available": True, "label": f"Data as of: {head}", "as_of": head, "as_of_iso": _ist(run.finished_at).isoformat(), "sources": sources, "stale": stale, "note": note if len(sources) > 1 else None}
