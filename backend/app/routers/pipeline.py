from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import coordinator
from ..agents.common import DetectionSettings, RiskSettings, detection_settings, risk_settings
from ..db import get_db
from ..deps import current_user, require_roles
from ..models import AppConfig, PipelineRun, User

router = APIRouter(prefix="/api", tags=["pipeline"], dependencies=[Depends(current_user)])


def _run(r: PipelineRun, steps=False) -> dict:
    d = {"id": r.id, "trigger": r.trigger, "status": r.status, "as_of_week": r.as_of_week.isoformat() if r.as_of_week else None, "error": r.error,
         "started_at": r.started_at.isoformat() + "Z", "finished_at": r.finished_at.isoformat() + "Z" if r.finished_at else None,
         "duration_s": round((r.finished_at - r.started_at).total_seconds(), 1) if r.finished_at else None}
    if steps:
        d["steps"], d["summary"] = r.steps, r.summary
    return d


@router.get("/pipeline/runs")
def runs(db: Session = Depends(get_db)):
    return [_run(r) for r in db.scalars(select(PipelineRun).order_by(PipelineRun.id.desc()).limit(15))]


@router.get("/pipeline/runs/{run_id}")
def run_detail(run_id: int, db: Session = Depends(get_db)):
    r = db.get(PipelineRun, run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    return _run(r, steps=True)


@router.get("/pipeline/latest")
def latest(db: Session = Depends(get_db)):
    r = db.scalar(select(PipelineRun).where(PipelineRun.status == "success").order_by(PipelineRun.id.desc()).limit(1))
    running = db.scalar(select(PipelineRun.id).where(PipelineRun.status == "running").limit(1))
    return {"running": running is not None, "latest": _run(r, steps=True) if r else None}


@router.post("/pipeline/run")
def trigger(user: User = Depends(require_roles("dmho", "admin"))):
    """Starts the agent pipeline in the background (never run per page load)."""
    if not coordinator.run_in_background("manual", user.id):
        raise HTTPException(409, "A pipeline run is already in progress")
    return {"started": True}


# ---- configurable thresholds (task 3: "configurable thresholds") -------------------------------------
class DetectionIn(BaseModel):
    z_watch: float = Field(ge=0.5, le=6)
    z_alert: float = Field(ge=1, le=10)
    min_cases: int = Field(ge=1, le=500)
    min_ratio: float = Field(ge=1.0, le=10)
    window_weeks: int = Field(ge=4, le=26)


class RiskIn(BaseModel):
    watch: float = Field(ge=1, le=90)
    high: float = Field(ge=2, le=95)
    critical: float = Field(ge=3, le=100)


@router.get("/config/thresholds")
def get_thresholds(db: Session = Depends(get_db)):
    d, r = detection_settings(db), risk_settings(db)
    return {"detection": {k: getattr(d, k) for k in ("z_watch", "z_alert", "min_cases", "min_ratio", "window_weeks")},
            "risk": {"watch": r.watch, "high": r.high, "critical": r.critical},
            "weights": {"evidence": r.w_evidence, "weather": r.w_weather, "weather_gate": r.weather_gate}}


@router.put("/config/thresholds", dependencies=[Depends(require_roles("admin", "dmho"))])
def put_thresholds(detection: DetectionIn, risk: RiskIn, db: Session = Depends(get_db)):
    if not (risk.watch < risk.high < risk.critical):
        raise HTTPException(422, "Thresholds must satisfy watch < high alert < critical")
    if detection.z_watch >= detection.z_alert:
        raise HTTPException(422, "z_watch must be below z_alert")
    for key, val in (("detection", detection.model_dump()), ("risk", risk.model_dump())):
        row = db.get(AppConfig, key)
        if row:
            row.value = {**row.value, **val}
        else:
            db.add(AppConfig(key=key, value=val))
    db.commit()
    return {"saved": True, "note": "Applied on the next pipeline run."}
