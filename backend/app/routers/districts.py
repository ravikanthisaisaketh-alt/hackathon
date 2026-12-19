from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import District, DistrictAdjacency, Disease, WeeklyCase
from ..reference import RISK_GROUPS
from ..services import case_view
from ..services import risk_view as rv
from ..services.hospital_view import district_rollup

router = APIRouter(prefix="/api", tags=["districts"], dependencies=[Depends(current_user)])


def _district_row(d: District) -> dict:
    return {"id": d.id, "code": d.code, "name": d.name, "region": d.region, "hq_town": d.hq_town, "population": d.population,
            "area_km2": d.area_km2, "density_per_km2": round(d.density, 1), "lat": d.lat, "lon": d.lon}


@router.get("/diseases")
def diseases(db: Session = Depends(get_db)):
    return [{"code": x.code, "name": x.name, "risk_group": x.risk_group, "risk_group_label": RISK_GROUPS[x.risk_group]} for x in db.scalars(select(Disease))]


@router.get("/districts")
def districts(db: Session = Depends(get_db)):
    wk, snap = case_view.snapshot(db)
    ready = {r["district_id"]: r for r in district_rollup(db)}
    out = []
    for d in db.scalars(select(District).order_by(District.name)):
        r = ready.get(d.id, {})
        out.append({**_district_row(d), "latest_week": wk.isoformat() if wk else None,
                    "cases": {dis: v["last"] for dis, v in snap.get(d.id, {}).items()},
                    "readiness_score": r.get("readiness_score"), "readiness_band": r.get("readiness_band")})
    return out


@router.get("/map/districts")
def map_districts(db: Session = Depends(get_db)):
    """GeoJSON for the state map: geometry + the metrics each layer needs (single fast read)."""
    wk, snap = case_view.snapshot(db)
    ready = {r["district_id"]: r for r in district_rollup(db)}
    run = rv.latest_run(db)
    risk = rv.risk_table(db, run.id) if run else {}
    feats = []
    for d in db.scalars(select(District).order_by(District.name)):
        r = ready.get(d.id, {})
        s = snap.get(d.id, {})
        cases = {dis: v["last"] for dis, v in s.items()}
        prev = {dis: v["prev"] for dis, v in s.items()}
        feats.append({"type": "Feature", "geometry": d.geometry, "properties": {
            **_district_row(d),
            "cases_last": cases, "cases_prev": prev,
            "report_complete": bool(s) and all(v["last_reported"] for v in s.values()),
            "readiness_score": r.get("readiness_score"), "readiness_band": r.get("readiness_band"),
            "bed_occupancy_pct": r.get("bed_occupancy_pct"), "icu_occupancy_pct": r.get("icu_occupancy_pct"),
            "facilities": r.get("facilities", 0), "low_stock_items": r.get("low_stock_items", []),
            "risk": ({c: {k: v[k] for k in ("score", "level", "score_7d", "level_7d", "weather_advisory", "lead_disease", "data_confidence", "data_status", "data_note")} for c, v in risk[d.id].items()}
                     | {"overall": rv.overall(risk[d.id])}) if d.id in risk else None,
        }})
    return {"type": "FeatureCollection", "latest_week": wk.isoformat() if wk else None, "run": rv.run_meta(run), "features": feats}


@router.get("/districts/{district_id}")
def district_detail(district_id: int, db: Session = Depends(get_db)):
    d = db.get(District, district_id)
    if not d:
        raise HTTPException(404, "District not found")
    wk, snap = case_view.snapshot(db)
    neighbours = db.scalars(select(District).join(DistrictAdjacency, DistrictAdjacency.neighbor_id == District.id)
                            .where(DistrictAdjacency.district_id == d.id).order_by(District.name)).all()
    roll = next((r for r in district_rollup(db) if r["district_id"] == d.id), None)
    return {**_district_row(d), "population_basis": d.population_basis, "geometry": d.geometry,
            "neighbours": [{"id": n.id, "name": n.name} for n in neighbours], "latest_week": wk.isoformat() if wk else None,
            "cases_latest": snap.get(d.id, {}), "readiness": roll}


@router.get("/districts/{district_id}/cases")
def district_cases(district_id: int, weeks: int = Query(26, ge=1, le=160), db: Session = Depends(get_db)):
    if not db.get(District, district_id):
        raise HTTPException(404, "District not found")
    wk = case_view.latest_week(db)
    if wk is None:
        return {"series": []}
    rows = db.execute(select(WeeklyCase.disease_code, WeeklyCase.week_start, WeeklyCase.cases, WeeklyCase.report_status)
                      .where(WeeklyCase.district_id == district_id, WeeklyCase.week_start > wk - timedelta(weeks=weeks))
                      .order_by(WeeklyCase.week_start)).all()
    return {"latest_week": wk.isoformat(), "series": [{"disease": r[0], "week_start": r[1].isoformat(), "cases": r[2], "reported": r[3] == "reported"} for r in rows]}
