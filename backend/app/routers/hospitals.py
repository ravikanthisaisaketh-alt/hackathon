from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..reference import SUPPLY_ITEMS
from ..services import readiness as rd
from ..services.hospital_view import district_rollup, facility_detail, facility_views

router = APIRouter(prefix="/api/hospitals", tags=["hospitals"], dependencies=[Depends(current_user)])


@router.get("")
def list_facilities(district_id: int | None = None, db: Session = Depends(get_db)):
    return facility_views(db, district_id)


@router.get("/summary")
def summary(db: Session = Depends(get_db)):
    rows = district_rollup(db)
    bt, bo = sum(r["beds_total"] for r in rows), sum(r["beds_occupied"] for r in rows)
    it, io = sum(r["icu_total"] for r in rows), sum(r["icu_occupied"] for r in rows)
    bands = {b: sum(r["bands"][b] for r in rows) for b in ("Ready", "Strained", "Overstretched")}
    return {
        "districts": rows,
        "state": {"facilities": sum(r["facilities"] for r in rows), "beds_total": bt, "beds_occupied": bo,
                  "bed_occupancy_pct": round(100 * bo / bt, 1) if bt else None, "icu_total": it, "icu_occupied": io,
                  "icu_occupancy_pct": round(100 * io / it, 1) if it else None, "bands": bands},
        "assumptions": rd.ASSUMPTIONS,
        "supply_items": [{"code": i.code, "name": i.name, "unit": i.unit, "supports": list(i.diseases)} for i in SUPPLY_ITEMS.values()],
        "thresholds": {"low_days": rd.SUPPLY_LOW_DAYS, "critical_days": rd.SUPPLY_CRITICAL_DAYS},
    }


@router.get("/{facility_id}")
def detail(facility_id: int, db: Session = Depends(get_db)):
    d = facility_detail(db, facility_id)
    if not d:
        raise HTTPException(404, "Facility not found")
    return d
