"""Read-side assembly of hospital status + readiness (facility, district, state)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import District, Facility, HospitalStatus, HospitalSupply
from ..reference import FACILITY_TYPES, SUPPLY_ITEMS
from ..timeutil import ist_today
from . import readiness as rd


def latest_status(db: Session) -> dict[int, HospitalStatus]:
    sub = select(HospitalStatus.facility_id, func.max(HospitalStatus.as_of).label("m")).group_by(HospitalStatus.facility_id).subquery()
    q = select(HospitalStatus).join(sub, and_(HospitalStatus.facility_id == sub.c.facility_id, HospitalStatus.as_of == sub.c.m))
    return {s.facility_id: s for s in db.scalars(q)}


def latest_supplies(db: Session) -> dict[int, list[HospitalSupply]]:
    """Latest snapshot of each (facility, item) — items may be reported on different dates."""
    sub = (select(HospitalSupply.facility_id, HospitalSupply.item_code, func.max(HospitalSupply.as_of).label("m"))
           .group_by(HospitalSupply.facility_id, HospitalSupply.item_code).subquery())
    q = select(HospitalSupply).join(sub, and_(HospitalSupply.facility_id == sub.c.facility_id,
                                              HospitalSupply.item_code == sub.c.item_code, HospitalSupply.as_of == sub.c.m))
    out: dict[int, list[HospitalSupply]] = defaultdict(list)
    for s in db.scalars(q):
        out[s.facility_id].append(s)
    return out


def _status_in(s: HospitalStatus) -> rd.StatusIn:
    return rd.StatusIn(**{k: getattr(s, k) for k in rd.StatusIn.__dataclass_fields__})


def data_age(as_of: date | None, today: date) -> tuple[int | None, str]:
    s = get_settings()
    if as_of is None:
        return None, "missing"
    age = (today - as_of).days
    return age, "fresh" if age <= s.hospital_fresh_days else "aging" if age <= s.hospital_stale_days else "stale"


def _pct(n, d):
    return round(100 * n / d, 1) if d else None


def facility_views(db: Session, district_id: int | None = None) -> list[dict]:
    today = ist_today()
    st, sup = latest_status(db), latest_supplies(db)
    q = select(Facility, District.name).join(District, District.id == Facility.district_id).order_by(District.name, Facility.id)
    if district_id:
        q = q.where(Facility.district_id == district_id)
    out = []
    for f, dname in db.execute(q):
        s = st.get(f.id)
        items = [(x.item_code, x.stock_units, x.avg_daily_use) for x in sup.get(f.id, [])]
        r = rd.score_facility(_status_in(s) if s else None, items)
        age, fresh = data_age(s.as_of if s else None, today)
        if fresh == "stale":
            r["flags"].append(f"Data is {age} days old")
        out.append({
            "id": f.id, "code": f.code, "name": f.name, "type": f.type, "type_label": FACILITY_TYPES[f.type],
            "district_id": f.district_id, "district": dname, "lat": f.lat, "lon": f.lon, "is_simulated": f.is_simulated,
            "as_of": s.as_of.isoformat() if s else None, "data_age_days": age, "freshness": fresh,
            "source": s.source if s else None,
            "beds": {"total": s.general_beds_total, "occupied": s.general_beds_occupied,
                     "occupancy_pct": _pct(s.general_beds_occupied, s.general_beds_total)} if s else None,
            "icu": {"total": s.icu_beds_total, "occupied": s.icu_beds_occupied,
                    "occupancy_pct": _pct(s.icu_beds_occupied, s.icu_beds_total) if s.icu_beds_occupied is not None else None} if s and s.icu_beds_total is not None else None,
            "ventilators": {"total": s.ventilators_total, "in_use": s.ventilators_in_use} if s and s.ventilators_total is not None else None,
            "readiness": r,
        })
    return out


def facility_detail(db: Session, facility_id: int) -> dict | None:
    f = db.get(Facility, facility_id)
    if not f:
        return None
    view = facility_views(db, f.district_id)
    base = next(v for v in view if v["id"] == facility_id)
    s = latest_status(db).get(facility_id)
    supplies = []
    for x in sorted(latest_supplies(db).get(facility_id, []), key=lambda x: x.item_code):
        item = SUPPLY_ITEMS.get(x.item_code)
        cover = rd.days_of_cover(x.stock_units, x.avg_daily_use)
        supplies.append({
            "item_code": x.item_code, "item": item.name if item else x.item_code, "unit": item.unit if item else "",
            "supports": list(item.diseases) if item else [], "stock_units": x.stock_units, "avg_daily_use": x.avg_daily_use,
            "days_cover": round(cover, 1) if cover is not None else None, "as_of": x.as_of.isoformat(),
            "status": "ok" if cover is None or cover >= rd.SUPPLY_LOW_DAYS else "low" if cover >= rd.SUPPLY_CRITICAL_DAYS else "critical",
        })
    hist = db.scalars(select(HospitalStatus).where(HospitalStatus.facility_id == facility_id).order_by(HospitalStatus.as_of)).all()
    base["supplies"] = supplies
    base["status_detail"] = {c: getattr(s, c) for c in (
        "isolation_beds_total", "isolation_beds_occupied", "oxygen_cylinders_available", "ambulances_available",
        "doctors_sanctioned", "doctors_present", "nurses_sanctioned", "nurses_present")} if s else None
    base["history"] = [{
        "as_of": h.as_of.isoformat(),
        "bed_occupancy_pct": _pct(h.general_beds_occupied, h.general_beds_total),
        "icu_occupancy_pct": _pct(h.icu_beds_occupied, h.icu_beds_total) if h.icu_beds_total and h.icu_beds_occupied is not None else None,
    } for h in hist]
    return base


def district_rollup(db: Session) -> list[dict]:
    """One row per district: beds/ICU totals, bed-weighted readiness, band mix, district-level supply cover."""
    views = facility_views(db)
    st, sup = latest_status(db), latest_supplies(db)
    by_d: dict[int, list[dict]] = defaultdict(list)
    for v in views:
        by_d[v["district_id"]].append(v)
    out = []
    for d in db.scalars(select(District).order_by(District.name)):
        fs = by_d.get(d.id, [])
        scored = [f for f in fs if f["readiness"]["score"] is not None]
        beds_t = sum(f["beds"]["total"] for f in fs if f["beds"])
        beds_o = sum(f["beds"]["occupied"] for f in fs if f["beds"])
        icu_known = [f for f in fs if f["icu"] and f["icu"]["occupied"] is not None]          # facilities with unreported ICU occupancy are left out, not counted as empty
        icu_t = sum(f["icu"]["total"] or 0 for f in icu_known)
        icu_o = sum(f["icu"]["occupied"] for f in icu_known)
        w = sum(f["beds"]["total"] for f in scored if f["beds"]) or 0
        score = round(sum(f["readiness"]["score"] * f["beds"]["total"] for f in scored if f["beds"]) / w, 1) if w else None
        worst = min((f["readiness"]["score"] for f in scored), default=None)
        stock: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for f in fs:
            for x in sup.get(f["id"], []):
                stock[x.item_code][0] += x.stock_units
                stock[x.item_code][1] += x.avg_daily_use
        cover = {c: (round(a / b, 1) if b > 0 else None) for c, (a, b) in stock.items()}
        # worst band decides the district's flag; the bed-weighted score alone can hide one failing hospital
        bands = [f["readiness"]["band"] for f in scored]
        out.append({
            "district_id": d.id, "district": d.name, "code": d.code,
            "facilities": len(fs), "reporting": len(scored),
            "beds_total": beds_t, "beds_occupied": beds_o, "bed_occupancy_pct": _pct(beds_o, beds_t),
            "icu_total": icu_t, "icu_occupied": icu_o, "icu_occupancy_pct": _pct(icu_o, icu_t),
            "readiness_score": score, "readiness_band": rd.band(score), "worst_facility_score": worst,
            "bands": {b: bands.count(b) for b in ("Ready", "Strained", "Overstretched")},
            "stale_facilities": sum(1 for f in fs if f["freshness"] == "stale"),
            "supply_cover_days": cover,
            "low_stock_items": sorted([c for c, v in cover.items() if v is not None and v < rd.SUPPLY_LOW_DAYS]),
        })
    return out
