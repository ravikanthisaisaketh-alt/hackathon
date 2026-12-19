from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field

from ..agents import demand as dm
from ..agents.common import CATEGORIES, CATEGORY_LABEL, DISEASE_NAME, LEVELS, detection_settings, risk_settings
from ..db import get_db
from ..deps import current_user, require_roles
from ..models import Alert, Anomaly, AppConfig, DemandForecast, District, SpatialSignal
from ..services import community, demand_view
from ..services.data_asof import data_as_of
from ..services import risk_view as rv
from ..services.hospital_view import facility_views

router = APIRouter(prefix="/api", tags=["risk"], dependencies=[Depends(current_user)])


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    import os
    run = rv.latest_run(db)
    return {"scenario": rv.scenario(db), "latest_run": rv.run_meta(run),
            "llm": {"available": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")), "model": (os.environ.get("EWS_CLAUDE_MODEL", "claude-opus-5-5") if os.environ.get("ANTHROPIC_API_KEY") else os.environ.get("EWS_GEMINI_MODEL", "gemini-flash-lite-latest"))},
            "levels": list(LEVELS), "categories": {c: CATEGORY_LABEL[c] for c in CATEGORIES}}


@router.get("/risk/overview")
def overview(db: Session = Depends(get_db)):
    run = rv.latest_run(db)
    if not run:
        return {"run": None, "ranking": [], "alerts": [], "counts": {}}
    table = rv.risk_table(db, run.id)
    ranking = rv.ranked(db, table)
    names = {d.id: d.name for d in db.scalars(select(District))}
    alerts = []
    for a in db.scalars(select(Alert).where(Alert.status.in_(["open", "acknowledged", "assigned", "under_review"])).order_by(Alert.id.desc())):
        r = table.get(a.district_id, {}).get(a.category, {})
        alerts.append({"id": a.id, "district_id": a.district_id, "district": names[a.district_id], "category": a.category, "level": a.level, "status": a.status,
                       "escalated": a.escalated, "headline": a.headline, "score": r.get("score"), "score_7d": r.get("score_7d"),
                       "top_factors": [f["label"] for f in r.get("factors", [])[:2]], "brief_id": a.brief_id,
                       "community": community.for_context(db, a.district_id, a.category, table)})
    alerts.sort(key=lambda x: (-LEVELS.index(x["level"]), -(x["score"] or 0)))
    counts = {l: sum(1 for r in ranking if r["level"] == l) for l in LEVELS}
    counts7 = {l: sum(1 for r in ranking if r["level_7d"] == l) for l in LEVELS}
    return {"data_as_of": data_as_of(db), "run": rv.run_meta(run), "ranking": ranking, "alerts": alerts[:12], "counts": counts, "counts_7d": counts7,
            "advisories": [r["district"] for r in ranking if r["advisory"] and r["level_rank"] <= 1], "moran_i": (run.summary or {}).get("moran_i")}


@router.get("/risk/district/{district_id}")
def district_risk(district_id: int, db: Session = Depends(get_db)):
    d = db.get(District, district_id)
    if not d:
        raise HTTPException(404, "District not found")
    run = rv.latest_run(db)
    if not run:
        return {"run": None}
    cats = rv.risk_table(db, run.id).get(district_id, {})
    anoms = db.scalars(select(Anomaly).where(Anomaly.run_id == run.id, Anomaly.district_id == district_id).order_by(Anomaly.week_start.desc(), Anomaly.id)).all()
    names = {x.id: x.name for x in db.scalars(select(District))}
    sig = db.scalars(select(SpatialSignal).where(SpatialSignal.run_id == run.id, (SpatialSignal.district_id == district_id) | (SpatialSignal.target_id == district_id))).all()
    dem = db.scalar(select(DemandForecast).where(DemandForecast.run_id == run.id, DemandForecast.district_id == district_id))
    wa = db.get(AppConfig, "weather_analysis")
    alerts = db.scalars(select(Alert).where(Alert.district_id == district_id, Alert.status.in_(["under_review", "open", "acknowledged", "assigned"]))).all()
    rank = next((i + 1 for i, r in enumerate(rv.ranked(db, rv.risk_table(db, run.id))) if r["district_id"] == district_id), None)
    return {
        "data_as_of": data_as_of(db), "run": rv.run_meta(run), "district": {"id": d.id, "name": d.name, "region": d.region, "population": d.population, "density": round(d.density, 1)},
        "overall": rv.overall(cats) if cats else None, "rank": rank, "categories": cats,
        "anomalies": [{"disease": a.disease_code, "disease_name": DISEASE_NAME[a.disease_code], "week_start": a.week_start.isoformat(), "kind": a.kind, "z": a.z_score,
                       "observed": a.observed, "expected": a.expected, "confidence": a.confidence, "explanation": a.explanation} for a in anoms if a.kind != "elevated" or a.week_start >= anoms[0].week_start - timedelta(days=7)],
        "spatial": [{"kind": s.kind, "category": s.category, "from": names.get(s.district_id), "to": names.get(s.target_id), "strength": s.strength, "detail": s.detail} for s in sig],
        "demand": dem.detail if dem else None, "weather": (wa.value["districts"].get(str(district_id)) if wa else None),
        "alerts": [{"id": a.id, "category": a.category, "level": a.level, "status": a.status, "headline": a.headline} for a in alerts],
        "community": {c: community.for_context(db, district_id, c, {district_id: cats}) for c in cats},
        "facilities": [{"id": f["id"], "name": f["name"], "type_label": f["type_label"], "readiness": f["readiness"]["score"], "band": f["readiness"]["band"],
                        "bed_occupancy_pct": f["beds"]["occupancy_pct"] if f["beds"] else None} for f in facility_views(db, district_id)],
    }


@router.get("/demand")
def demand(db: Session = Depends(get_db)):
    return demand_view.persisted(db)


class AssumptionsIn(BaseModel):
    assumptions: dict = Field(default_factory=dict)


@router.get("/demand/assumptions")
def get_assumptions(db: Session = Depends(get_db)):
    saved = dm.load_assumptions(db)
    return {"saved": saved, "defaults": dm.DEFAULT_ASSUMPTIONS, "bounds": dm.BOUNDS, "methods": list(dm.METHODS),
            "note": "Planning assumptions, not hard predictions. Changes apply to the next pipeline run; use what-if to preview instantly."}


@router.put("/demand/assumptions", dependencies=[Depends(require_roles("dmho", "admin"))])
def put_assumptions(body: AssumptionsIn, db: Session = Depends(get_db)):
    try:
        A = dm.merge_assumptions(body.assumptions)
    except ValueError as e:
        raise HTTPException(422, str(e))
    row = db.get(AppConfig, "demand")
    if row:
        row.value = A
    else:
        db.add(AppConfig(key="demand", value=A))
    db.commit()
    return {"saved": A, "note": "Applied on the next pipeline run."}


@router.post("/demand/assumptions/reset", dependencies=[Depends(require_roles("dmho", "admin"))])
def reset_assumptions(db: Session = Depends(get_db)):
    row = db.get(AppConfig, "demand")
    if row:
        db.delete(row)
        db.commit()
    return {"saved": dm.DEFAULT_ASSUMPTIONS}


@router.post("/demand/simulate", dependencies=[Depends(require_roles("dmho", "admin"))])
def simulate(body: AssumptionsIn, db: Session = Depends(get_db)):
    """What-if: recompute demand, facility projections and redistribution with the given assumptions. Nothing is saved."""
    try:
        return demand_view.simulate(db, body.assumptions)
    except ValueError as e:
        raise HTTPException(422, str(e))
