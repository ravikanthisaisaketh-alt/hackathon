from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user, require_roles
from ..services import scenario_view

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"], dependencies=[Depends(current_user)])


class ScenarioIn(BaseModel):
    scenario: dict = Field(default_factory=dict)
    strategies: list[dict] = Field(default_factory=list)
    assumptions: dict | None = None


@router.get("/defaults")
def defaults(db: Session = Depends(get_db)):
    return scenario_view.defaults(db)


@router.post("/simulate", dependencies=[Depends(require_roles("dmho", "admin"))])
def simulate(body: ScenarioIn, db: Session = Depends(get_db)):
    """Best / expected / worst outcomes of a scenario, optionally under up to two preventive strategies. Nothing is saved."""
    try:
        return scenario_view.simulate(db, body.scenario, body.strategies, body.assumptions)
    except ValueError as e:
        raise HTTPException(409 if "pipeline run" in str(e) else 422, str(e))
