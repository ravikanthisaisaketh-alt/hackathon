"""Read-side helpers for weekly case data."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import WeeklyCase


def latest_week(db: Session) -> date | None:
    return db.scalar(select(func.max(WeeklyCase.week_start)))


def snapshot(db: Session) -> tuple[date | None, dict[int, dict[str, dict]]]:
    """{district_id: {disease: {last, prev, last_reported, prev_reported}}} for the latest two weeks.
    `cases` is None when the district did not report (a gap, not zero)."""
    wk = latest_week(db)
    if wk is None:
        return None, {}
    prev = wk - timedelta(weeks=1)
    out: dict[int, dict[str, dict]] = {}
    for did, dis, w, cases, status in db.execute(
            select(WeeklyCase.district_id, WeeklyCase.disease_code, WeeklyCase.week_start, WeeklyCase.cases, WeeklyCase.report_status)
            .where(WeeklyCase.week_start.in_([wk, prev]))):
        e = out.setdefault(did, {}).setdefault(dis, {"last": None, "prev": None, "last_reported": False, "prev_reported": False})
        key = "last" if w == wk else "prev"
        e[key] = cases
        e[key + "_reported"] = status == "reported" and cases is not None
    return wk, out
