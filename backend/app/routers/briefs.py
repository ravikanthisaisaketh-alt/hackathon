"""Action briefs (human-in-the-loop) and the alert workflow (assignment, tracking, escalation, history).

RULES enforced here, server-side (the UI is not trusted):
- Only DMHO/admin can approve / reject / modify / execute.
- A brief can be marked EXECUTED only from 'approved' or 'modified'. Anything else is a 409.
- Every transition is written to an immutable history (action_events) with who/when/why.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.common import CATEGORY_LABEL
from ..db import get_db
from ..deps import current_user, require_roles
from ..models import ActionBrief, ActionEvent, Alert, District, User, utcnow
from ..services import community
from ..services.data_asof import data_as_of
from ..services import risk_view as rv

router = APIRouter(prefix="/api", tags=["briefs"], dependencies=[Depends(current_user)])
DECIDERS = ("dmho", "admin")
OPEN_BRIEF = ("proposed", "approved", "modified")


class ItemIn(BaseModel):
    id: str = Field(max_length=16)
    text: str = Field(min_length=3, max_length=600)
    owner: str = Field(max_length=120)
    due_days: int = Field(ge=0, le=90)
    why: str = Field(default="", max_length=400)
    source: str = Field(default="officer", max_length=16)


class DecisionIn(BaseModel):
    action: str
    note: str = Field(default="", max_length=1000)
    items: list[ItemIn] | None = Field(default=None, max_length=40)

    @field_validator("action")
    @classmethod
    def _a(cls, v):
        if v not in ("approve", "reject", "modify"):
            raise ValueError("action must be approve, reject or modify")
        return v


def _brief_out(b: ActionBrief, names: dict, users: dict, events: list | None = None) -> dict:
    return {"id": b.id, "district_id": b.district_id, "district": names.get(b.district_id), "category": b.category, "category_label": CATEGORY_LABEL[b.category],
            "priority": b.priority, "level": b.level, "title": b.title, "summary": b.summary, "items": b.items, "rationale": b.rationale, "status": b.status,
            "decided_by": users.get(b.decided_by), "decided_at": b.decided_at.isoformat() + "Z" if b.decided_at else None, "decision_note": b.decision_note,
            "executed_by": users.get(b.executed_by), "executed_at": b.executed_at.isoformat() + "Z" if b.executed_at else None,
            "created_at": b.created_at.isoformat() + "Z", "updated_at": b.updated_at.isoformat() + "Z", **({"events": events} if events is not None else {})}


def _names(db): return {d.id: d.name for d in db.scalars(select(District))}
def _users(db): return {u.id: u.full_name for u in db.scalars(select(User))}


def _events(db: Session, **where) -> list[dict]:
    users = _users(db)
    q = select(ActionEvent).order_by(ActionEvent.id)
    q = q.where(ActionEvent.brief_id == where["brief_id"]) if "brief_id" in where else q.where(ActionEvent.alert_id == where["alert_id"])
    return [{"event": e.event, "by": users.get(e.user_id) or "system", "note": e.note, "at": e.at.isoformat() + "Z"} for e in db.scalars(q)]


# ---------------------------------------------------------------- briefs
@router.get("/briefs")
def list_briefs(status: str | None = None, db: Session = Depends(get_db)):
    names, users = _names(db), _users(db)
    q = select(ActionBrief).where(ActionBrief.status != "superseded").order_by(ActionBrief.priority, ActionBrief.id.desc())
    if status:
        q = q.where(ActionBrief.status == status)
    return [_brief_out(b, names, users) for b in db.scalars(q)]


@router.get("/briefs/{brief_id}")
def get_brief(brief_id: int, db: Session = Depends(get_db)):
    b = db.get(ActionBrief, brief_id)
    if not b:
        raise HTTPException(404, "Brief not found")
    return {**_brief_out(b, _names(db), _users(db), _events(db, brief_id=b.id)), "community": community.for_context(db, b.district_id, b.category), "data_as_of": data_as_of(db)}


@router.post("/briefs/{brief_id}/decision")
def decide(brief_id: int, body: DecisionIn, user: User = Depends(require_roles(*DECIDERS)), db: Session = Depends(get_db)):
    b = db.get(ActionBrief, brief_id)
    if not b:
        raise HTTPException(404, "Brief not found")
    if b.status not in OPEN_BRIEF:
        raise HTTPException(409, f"This brief is '{b.status}' and can no longer be changed.")
    if body.action == "approve":
        if b.status == "approved":
            raise HTTPException(409, "Already approved")
        b.status = "approved"
    elif body.action == "reject":
        if not body.note.strip():
            raise HTTPException(422, "A reason is required to reject a brief")
        b.status = "rejected"
    else:  # modify = officer edits the plan; the edited plan is approved-with-changes
        if not body.items:
            raise HTTPException(422, "Provide the modified action items")
        ids = [i.id for i in body.items]
        if len(set(ids)) != len(ids):
            raise HTTPException(422, "Action item ids must be unique")
        before = {i["id"]: i for i in b.items}
        b.items = [i.model_dump() for i in body.items]
        b.status = "modified"
        changed = sum(1 for i in b.items if before.get(i["id"], {}).get("text") != i["text"] or before.get(i["id"], {}).get("due_days") != i["due_days"] or i["id"] not in before)
        removed = len([k for k in before if k not in ids])
        body.note = (body.note + f" [{changed} item(s) edited/added, {removed} removed]").strip()
    b.decided_by, b.decided_at, b.decision_note = user.id, utcnow(), body.note or None
    db.add(ActionEvent(brief_id=b.id, event={"approve": "approved", "reject": "rejected", "modify": "modified"}[body.action], user_id=user.id, note=body.note or None))
    db.commit()
    return _brief_out(b, _names(db), _users(db), _events(db, brief_id=b.id))


@router.post("/briefs/{brief_id}/execute")
def execute(brief_id: int, user: User = Depends(require_roles(*DECIDERS)), db: Session = Depends(get_db)):
    b = db.get(ActionBrief, brief_id)
    if not b:
        raise HTTPException(404, "Brief not found")
    if b.status == "executed":
        raise HTTPException(409, "Already marked executed")
    if b.status not in ("approved", "modified"):
        raise HTTPException(409, f"Cannot mark as executed: the brief is '{b.status}'. An officer must approve (or modify) it first.")
    b.status, b.executed_by, b.executed_at = "executed", user.id, utcnow()
    db.add(ActionEvent(brief_id=b.id, event="executed", user_id=user.id, note="Marked as executed by the approving officer"))
    db.commit()
    return _brief_out(b, _names(db), _users(db), _events(db, brief_id=b.id))


# ---------------------------------------------------------------- alerts
def _alert_out(a: Alert, names, users, events=None) -> dict:
    return {"id": a.id, "district_id": a.district_id, "district": names.get(a.district_id), "category": a.category, "category_label": CATEGORY_LABEL[a.category],
            "level": a.level, "status": a.status, "escalated": a.escalated, "escalate_at": a.escalate_at.isoformat() + "Z" if a.escalate_at else None,
            "assigned_to": users.get(a.assigned_to), "assigned_to_id": a.assigned_to, "brief_id": a.brief_id, "headline": a.headline, "crosscheck": a.crosscheck,
            "opened_at": a.opened_at.isoformat() + "Z", "resolved_at": a.resolved_at.isoformat() + "Z" if a.resolved_at else None, **({"events": events} if events is not None else {})}


@router.get("/alerts")
def list_alerts(status: str | None = None, include_closed: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    names, users = _names(db), _users(db)
    q = select(Alert).order_by(Alert.id.desc()).limit(200)
    if status:
        q = q.where(Alert.status == status)
    elif not include_closed:
        q = q.where(Alert.status.in_(["under_review", "open", "acknowledged", "assigned"]))
    rows = list(db.scalars(q))
    if user.role == "field_worker":   # field workers see alerts for their district or assigned to them
        rows = [a for a in rows if a.assigned_to == user.id or a.district_id == user.district_id]
    table = rv.risk_table(db)
    return [{**_alert_out(a, names, users), "community": community.for_context(db, a.district_id, a.category, table)} for a in rows]


@router.get("/alerts/{alert_id}")
def get_alert(alert_id: int, db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    return {**_alert_out(a, _names(db), _users(db), _events(db, alert_id=a.id)), "community": community.for_context(db, a.district_id, a.category)}


class AlertAction(BaseModel):
    action: str
    note: str = Field(default="", max_length=1000)
    assignee_id: int | None = None

    @field_validator("action")
    @classmethod
    def _a(cls, v):
        if v not in ("acknowledge", "assign", "resolve", "dismiss"):
            raise ValueError("action must be acknowledge, assign, resolve or dismiss")
        return v


@router.post("/alerts/{alert_id}/action")
def alert_action(alert_id: int, body: AlertAction, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    if a.status in ("resolved", "dismissed"):
        raise HTTPException(409, f"Alert is already {a.status}")
    mine = user.role in DECIDERS or (user.role == "field_worker" and (a.assigned_to == user.id or a.district_id == user.district_id))
    if not mine:
        raise HTTPException(403, "Not permitted for this alert")
    if body.action in ("assign", "dismiss") and user.role not in DECIDERS:
        raise HTTPException(403, "Only a DMHO or admin can assign or dismiss alerts")
    if a.status == "under_review" and body.action in ("acknowledge", "assign"):
        raise HTTPException(409, "This alert is held for review (cross-check did not pass). Dismiss it, or wait for the next run to confirm it.")
    if body.action == "acknowledge":
        a.status = "acknowledged" if a.status == "open" else a.status
        ev = "acknowledged"
    elif body.action == "assign":
        tgt = db.get(User, body.assignee_id) if body.assignee_id else None
        if not tgt or not tgt.is_active:
            raise HTTPException(422, "Choose a valid assignee")
        a.assigned_to, a.status = tgt.id, "assigned"
        body.note = f"Assigned to {tgt.full_name}. {body.note}".strip()
        ev = "assigned"
    elif body.action == "resolve":
        if not body.note.strip():
            raise HTTPException(422, "A resolution note is required")
        a.status, a.resolved_at, ev = "resolved", utcnow(), "resolved"
    else:
        if not body.note.strip():
            raise HTTPException(422, "A reason is required to dismiss an alert")
        a.status, a.resolved_at, ev = "dismissed", utcnow(), "dismissed"
    db.add(ActionEvent(alert_id=a.id, event=ev, user_id=user.id, note=body.note or None))
    db.commit()
    return {**_alert_out(a, _names(db), _users(db), _events(db, alert_id=a.id)), "community": community.for_context(db, a.district_id, a.category)}


@router.get("/users/assignable", dependencies=[Depends(require_roles(*DECIDERS))])
def assignable(db: Session = Depends(get_db)):
    return [{"id": u.id, "name": u.full_name, "role": u.role} for u in db.scalars(select(User).where(User.is_active.is_(True)))]
