from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agents import feedback
from ..db import get_db
from ..deps import current_user, require_roles
from ..models import ModelVersion

router = APIRouter(prefix="/api/feedback", tags=["feedback"], dependencies=[Depends(current_user)])


@router.get("")
def get_feedback(threshold: str = "Watch", db: Session = Depends(get_db)):
    """Prediction accuracy: stored predictions vs later case data (live) and the walk-forward backtest, per district and category."""
    try:
        out = feedback.summary(db, threshold)
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.commit()           # the first call computes and caches the backtest records
    return out


@router.post("/refresh", dependencies=[Depends(require_roles("dmho", "admin"))])
def refresh(threshold: str = "Watch", db: Session = Depends(get_db)):
    """Recompute the backtest (trains models; takes a few seconds)."""
    try:
        out = feedback.summary(db, threshold, refresh=True)
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.commit()
    return out


class NoteIn(BaseModel):
    notes: str = Field(max_length=2000)


@router.put("/versions/{version_id}/notes", dependencies=[Depends(require_roles("dmho", "admin"))])
def set_notes(version_id: int, body: NoteIn, db: Session = Depends(get_db)):
    v = db.get(ModelVersion, version_id)
    if not v:
        raise HTTPException(404, "Model version not found")
    v.notes = body.notes.strip() or None
    db.commit()
    return {"id": v.id, "label": v.label, "notes": v.notes}
