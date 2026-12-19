from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import IngestionRun, User
from ..services.freshness import compute_freshness

router = APIRouter(prefix="/api/data", tags=["data"], dependencies=[Depends(current_user)])


@router.get("/freshness")
def freshness(db: Session = Depends(get_db)):
    return compute_freshness(db)


@router.get("/runs")
def runs(limit: int = Query(30, ge=1, le=200), kind: str | None = None, db: Session = Depends(get_db)):
    q = select(IngestionRun, User.username).outerjoin(User, User.id == IngestionRun.user_id).order_by(IngestionRun.id.desc()).limit(limit)
    if kind:
        q = q.where(IngestionRun.kind == kind)
    return [{
        "id": r.id, "kind": r.kind, "source": r.source_name, "status": r.status, "user": uname,
        "rows_received": r.rows_received, "rows_accepted": r.rows_accepted, "rows_rejected": r.rows_rejected,
        "error_count": len(r.errors or []), "warning_count": len(r.warnings or []), "message": r.message,
        "started_at": r.started_at.isoformat() + "Z", "finished_at": r.finished_at.isoformat() + "Z" if r.finished_at else None,
    } for r, uname in db.execute(q)]
