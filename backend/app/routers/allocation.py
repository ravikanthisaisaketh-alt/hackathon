from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agents import allocation as al
from ..db import get_db
from ..deps import current_user, require_roles
from ..services import allocation_view

router = APIRouter(prefix="/api/allocation", tags=["allocation"], dependencies=[Depends(current_user)])


class PlanIn(BaseModel):
    settings: dict = Field(default_factory=dict)


@router.get("/defaults")
def defaults():
    return {"defaults": al.DEFAULT_PARAMS, "bounds": al.BOUNDS, "levels": list(al.LEVELS), "strategies": al.STRATEGY_INFO, "network_strategies": al.NET_INFO,
            "note": "Advisory planning scenario, not a prediction. Nothing is dispatched; act on it through the approved action briefs."}


@router.get("/plan")
def default_plan(db: Session = Depends(get_db)):
    """Allocation under the default budget, computed from the latest pipeline run (read-only, instant)."""
    try:
        return allocation_view.plan(db, None)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/plan", dependencies=[Depends(require_roles("dmho", "admin"))])
def custom_plan(body: PlanIn, db: Session = Depends(get_db)):
    """Re-plan with a different budget / weights / eligibility. Nothing is saved."""
    try:
        return allocation_view.plan(db, body.settings)
    except ValueError as e:
        raise HTTPException(422, str(e))
