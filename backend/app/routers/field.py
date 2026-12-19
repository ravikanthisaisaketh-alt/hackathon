"""Field surveillance API (offline-first clients): reporting areas, batch sync, conflict review, coverage."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_roles
from ..models import District, FieldArea, FieldSurvey, User
from ..services import field as fs

router = APIRouter(prefix="/api/field", tags=["field"])
staff = require_roles("field_worker", "dmho", "admin")


def _scope(user: User):
    return user.district_id if user.role == "field_worker" else None


@router.get("/areas")
def areas(user: User = Depends(staff), db: Session = Depends(get_db)):
    fs.ensure_areas(db)
    db.commit()
    names = {d.id: d.name for d in db.scalars(select(District))}
    q = select(FieldArea).order_by(FieldArea.district_id, FieldArea.id)
    if _scope(user) is not None:
        q = q.where(FieldArea.district_id == _scope(user))
    return {"areas": [{"id": a.id, "code": a.code, "name": a.name, "district_id": a.district_id, "district": names[a.district_id], "kinds": a.kinds, "cadence_days": a.cadence_days} for a in db.scalars(q)],
            "kinds": fs.KINDS, "max_age_days": fs.MAX_AGE_DAYS, "batch": fs.SYNC_BATCH}


class SyncIn(BaseModel):
    device_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    records: list[dict] = Field(max_length=fs.SYNC_BATCH)


@router.post("/sync")
def sync(body: SyncIn, user: User = Depends(staff), db: Session = Depends(get_db)):
    """Idempotent batch sync. Always 200 with one result per record; the device decides what to keep, retry or show."""
    results = fs.sync(db, user, body.device_id, body.records)
    db.commit()
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"results": results, "counts": counts}


@router.get("/surveys")
def surveys(status: str | None = None, district_id: int | None = None, limit: int = 100, user: User = Depends(staff), db: Session = Depends(get_db)):
    q = select(FieldSurvey).order_by(FieldSurvey.received_at.desc()).limit(min(limit, 300))
    if _scope(user) is not None:
        district_id = _scope(user)
    if district_id:
        q = q.where(FieldSurvey.district_id == district_id)
    q = q.where(FieldSurvey.status == status) if status else q.where(FieldSurvey.status != "superseded")
    areas = {a.id: a for a in db.scalars(select(FieldArea))}
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    return [{"id": s.id, "client_id": s.client_id, "area": areas[s.area_id].name, "area_code": areas[s.area_id].code, "district_id": s.district_id, "kind": s.kind, "visit_date": s.visit_date.isoformat(),
             "checked": s.checked, "flagged": s.flagged, "households": s.households, "notes": s.notes, "by": users.get(s.user_id), "status": s.status, "conflict_with": s.conflict_with,
             "revision": s.revision, "source": s.source, "received_at": s.received_at.isoformat() + "Z"} for s in db.scalars(q)]


@router.post("/surveys/{survey_id}/resolve", dependencies=[Depends(require_roles("dmho", "admin"))])
def resolve(survey_id: int, db: Session = Depends(get_db)):
    """Keep this record; the ones it conflicted with are set aside (kept in the database, no longer counted)."""
    s = db.get(FieldSurvey, survey_id)
    if not s:
        raise HTTPException(404, "Survey not found")
    if s.status != "conflict":
        raise HTTPException(409, "This record is not in conflict")
    fs.resolve(db, s)
    db.commit()
    return {"id": s.id, "status": s.status}


@router.get("/coverage")
def coverage(district_id: int | None = None, user: User = Depends(staff), db: Session = Depends(get_db)):
    fs.ensure_areas(db)
    db.commit()
    return fs.coverage(db, district_id=_scope(user) or district_id)
