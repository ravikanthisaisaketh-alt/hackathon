"""Staff side of community reporting: the district action queue, review actions, and the risk correlation."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agents.common import CATEGORIES
from ..config import get_settings
from ..db import get_db
from ..deps import require_roles
from ..models import CommunityReport, District, User
from ..services import community as cm
from ..services import risk_view as rv

router = APIRouter(prefix="/api/community", tags=["community"])
staff = require_roles("field_worker", "dmho", "admin")
OPEN = ("pending", "validated", "assigned")


def _scope(user: User):
    """Field workers see their own district only; DMHO and admin see all."""
    return user.district_id if user.role == "field_worker" else None


def _row(r: CommunityReport, names: dict, table: dict, users: dict) -> dict:
    cats = table.get(r.district_id) or {}
    cat_levels = {c: cats[c]["level"] for c in CATEGORIES if c in cats}
    fam_cats = cm.TYPES[r.type]["categories"]
    worst = max((cat_levels.get(c, "Normal") for c in fam_cats), key=lambda l: cm.LEVELS.index(l), default="Normal")
    return {"id": r.id, "ref": r.ref, "type": r.type, "type_label": cm.TYPES[r.type]["label"], "district_id": r.district_id, "district": names[r.district_id], "area": r.area,
            "lat": r.lat, "lon": r.lon, "location_basis": r.location_basis, "accuracy_m": r.accuracy_m, "description": r.description, "has_photo": bool(r.photo), "status": r.status,
            "source": r.source, "score": r.score, "confirmations": r.confirmations, "duplicate_of": r.duplicate_of, "created_at": r.created_at.isoformat() + "Z",
            "validated_at": r.validated_at.isoformat() + "Z" if r.validated_at else None, "assigned_to": users.get(r.assigned_to), "events": r.events or [],
            "risk_level": worst, "priority": cm.queue_priority(worst, False)}


@router.get("/reports")
def list_reports(status: str | None = None, district_id: int | None = None, type: str | None = None, include_duplicates: bool = False,
                 user: User = Depends(staff), db: Session = Depends(get_db)):
    q = select(CommunityReport).order_by(CommunityReport.created_at.desc()).limit(300)
    only = _scope(user)
    if only is not None:
        district_id = only
    if district_id:
        q = q.where(CommunityReport.district_id == district_id)
    if status:
        q = q.where(CommunityReport.status == status)
    elif not include_duplicates:
        q = q.where(CommunityReport.status != "duplicate")
    if type:
        q = q.where(CommunityReport.type == type)
    reports = list(db.scalars(q))
    names = {d.id: d.name for d in db.scalars(select(District))}
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    table = rv.risk_table(db)
    cache: dict[tuple, bool] = {}

    def reinforced(did: int, cats: list[str]) -> bool:
        return any(cache.setdefault((did, c), cm.reinforcement(db, did, c, table)["reinforces"]) for c in cats)
    rows = []
    for r in reports:
        row = _row(r, names, table, users)
        row["priority"] = cm.queue_priority(row["risk_level"], r.status in ("validated", "assigned") and reinforced(r.district_id, cm.TYPES[r.type]["categories"]))
        rows.append(row)
    order = {"priority": 0, "elevated": 1, "routine": 2}
    rows.sort(key=lambda x: (x["status"] not in ("validated", "assigned"), order[x["priority"]], x["created_at"]), reverse=False)
    return rows


@router.get("/summary")
def summary(user: User = Depends(staff), db: Session = Depends(get_db)):
    only = _scope(user)
    cond = [CommunityReport.duplicate_of.is_(None)] + ([CommunityReport.district_id == only] if only is not None else [])
    by_status = {s: n for s, n in db.execute(select(CommunityReport.status, func.count()).where(*cond).group_by(CommunityReport.status))}
    table = rv.risk_table(db)
    dids = {did for (did,) in db.execute(select(CommunityReport.district_id).where(*cond, CommunityReport.status.in_(OPEN)).distinct())}
    corr = [cm.reinforcement(db, did, c, table) for did in sorted(dids) for c in CATEGORIES]
    corr = [x for x in corr if x["sites"] > 0]
    corr.sort(key=lambda x: (not x["reinforces"], not x["inspection_recommended"], -x["sites"]))
    return {"by_status": {s: by_status.get(s, 0) for s in ("pending", "validated", "assigned", "resolved", "dismissed")}, "needs_review": by_status.get("pending", 0),
            "correlation": corr, "rules": {"validate_at_points": cm.VALIDATE_AT, "reinforce_sites": cm.REINFORCE_SITES, "window_days": cm.REINFORCE_WINDOW_DAYS,
                                                                                 "duplicate_radius_m": int(cm.DUP_RADIUS_KM * 1000)}}


class Action(BaseModel):
    action: str
    note: str | None = Field(default=None, max_length=300)


@router.put("/reports/{rid}")
def act(rid: int, body: Action, user: User = Depends(staff), db: Session = Depends(get_db)):
    r = db.get(CommunityReport, rid)
    only = _scope(user)
    if not r or (only is not None and r.district_id != only):
        raise HTTPException(404, "Report not found")
    a, note = body.action, cm.clean_text(body.note, 300)
    if (msg := cm.pii_problem(note)):
        raise HTTPException(422, msg)
    if r.duplicate_of is not None:
        raise HTTPException(409, "This is a duplicate; act on the original report.")
    allowed = {"validate": ("dmho", "admin"), "dismiss": ("dmho", "admin"), "reopen": ("dmho", "admin"), "assign": ("field_worker", "dmho", "admin"), "resolve": ("field_worker", "dmho", "admin")}
    if a not in allowed:
        raise HTTPException(422, "action must be one of: " + ", ".join(allowed))
    if user.role not in allowed[a]:
        raise HTTPException(403, f"Your role cannot {a} a report.")
    flow = {"validate": ("pending", "validated"), "dismiss": (("pending", "validated", "assigned"), "dismissed"), "assign": (("validated", "assigned"), "assigned"),
            "resolve": (("validated", "assigned"), "resolved"), "reopen": (("resolved", "dismissed"), "validated")}
    frm, to = flow[a]
    if r.status not in ((frm,) if isinstance(frm, str) else frm):
        raise HTTPException(409, f"Cannot {a} a report that is {r.status}.")
    r.status = to
    if a in ("validate", "reopen"):
        r.validated_at = r.validated_at or cm.utcnow()
    if a == "assign":
        r.assigned_to = user.id
    cm._log(r, user.username, a, note)
    if to == "validated":
        cm.note_reinforcement(db, r.district_id)
    db.commit()
    return {"id": r.id, "status": r.status}


@router.get("/reports/{rid}/photo")
def photo(rid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    r = db.get(CommunityReport, rid)
    only = _scope(user)
    if not r or not r.photo or (only is not None and r.district_id != only):
        raise HTTPException(404, "No photo")
    path = Path(get_settings().community_upload_dir) / Path(r.photo).name       # a stored file name only, never a path
    if not path.is_file():
        raise HTTPException(404, "No photo")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})
