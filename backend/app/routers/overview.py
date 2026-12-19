from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import District, WeatherForecast
from ..reference import DISEASES, RISK_GROUPS
from ..services import case_view
from ..services.freshness import compute_freshness
from ..services.hospital_view import district_rollup

router = APIRouter(prefix="/api", tags=["overview"], dependencies=[Depends(current_user)])


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    wk, snap = case_view.snapshot(db)
    dists = {d.id: d for d in db.scalars(select(District))}
    pop = sum(d.population for d in dists.values())
    group_of = {c: g for c, _, g in DISEASES}
    totals: dict[str, dict] = {}
    for did, per in snap.items():
        for dis, v in per.items():
            t = totals.setdefault(dis, {"last": 0, "prev": 0, "districts_reporting": 0, "same_basis_last": 0, "same_basis_prev": 0})
            if v["last"] is not None:
                t["last"] += v["last"]
                t["districts_reporting"] += 1
            if v["prev"] is not None:
                t["prev"] += v["prev"]
            if v["last"] is not None and v["prev"] is not None:  # like-for-like: only districts that reported both weeks
                t["same_basis_last"] += v["last"]
                t["same_basis_prev"] += v["prev"]
    cases = []
    for code, name, grp in DISEASES:
        t = totals.get(code, {"last": 0, "prev": 0, "districts_reporting": 0, "same_basis_last": 0, "same_basis_prev": 0})
        chg = round(100 * (t["same_basis_last"] - t["same_basis_prev"]) / t["same_basis_prev"], 1) if t["same_basis_prev"] else None
        cases.append({"disease": code, "name": name, "risk_group": grp, "risk_group_label": RISK_GROUPS[grp], "cases_last_week": t["last"],
                      "districts_reporting": t["districts_reporting"], "wow_change_pct_like_for_like": chg})
    not_reporting = sorted(dists[did].name for did, per in snap.items() if per and not all(v["last_reported"] for v in per.values()))

    roll = district_rollup(db)
    scored = [r for r in roll if r["readiness_score"] is not None]
    watch = sorted(scored, key=lambda r: r["readiness_score"])[:5]

    today_issue = db.scalar(select(func.max(WeatherForecast.issued_date)))
    wx = []
    if today_issue:
        rows = db.execute(select(WeatherForecast.district_id, func.sum(WeatherForecast.precip_mm), func.max(WeatherForecast.tmax_c))
                          .where(WeatherForecast.issued_date == today_issue).group_by(WeatherForecast.district_id)).all()
        wx = [{"district_id": r[0], "district": dists[r[0]].name, "rain_7d_mm": round(r[1] or 0, 1), "tmax_peak_c": r[2]} for r in rows]
    return {
        "latest_week": wk.isoformat() if wk else None,
        "state": {"districts": len(dists), "population": pop, "facilities": sum(r["facilities"] for r in roll),
                  "beds_total": sum(r["beds_total"] for r in roll), "beds_occupied": sum(r["beds_occupied"] for r in roll),
                  "icu_total": sum(r["icu_total"] for r in roll), "icu_occupied": sum(r["icu_occupied"] for r in roll)},
        "cases": cases, "districts_not_reporting": not_reporting,
        "readiness_watchlist": [{"district_id": r["district_id"], "district": r["district"], "score": r["readiness_score"], "band": r["readiness_band"],
                                 "bed_occupancy_pct": r["bed_occupancy_pct"], "low_stock_items": r["low_stock_items"],
                                 "worst_facility_score": r["worst_facility_score"]} for r in watch],
        "readiness_bands": {b: sum(1 for r in scored if r["readiness_band"] == b) for b in ("Ready", "Strained", "Overstretched")},
        "weather_hot": sorted(wx, key=lambda x: -(x["tmax_peak_c"] or 0))[:5],
        "weather_wet": sorted(wx, key=lambda x: -x["rain_7d_mm"])[:5],
        "freshness": compute_freshness(db),
    }
