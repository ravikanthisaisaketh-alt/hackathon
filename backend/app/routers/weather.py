from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user, require_roles
from ..models import District, WeatherForecast, WeatherObservation
from ..services.weather import refresh_forecast
from ..timeutil import ist_today

router = APIRouter(prefix="/api/weather", tags=["weather"], dependencies=[Depends(current_user)])


def _obs(o):
    return {"date": o.date.isoformat(), "tmax_c": o.tmax_c, "tmin_c": o.tmin_c, "apparent_tmax_c": o.apparent_tmax_c,
            "precip_mm": o.precip_mm, "rh_mean_pct": o.rh_mean_pct}


def _fc(f):
    return {"date": f.target_date.isoformat(), "tmax_c": f.tmax_c, "tmin_c": f.tmin_c, "apparent_tmax_c": f.apparent_tmax_c,
            "precip_mm": f.precip_mm, "precip_prob_max_pct": f.precip_prob_max_pct, "rh_mean_pct": f.rh_mean_pct}


@router.get("/latest")
def latest(db: Session = Depends(get_db)):
    """Per district: latest observed day + next-7-day forecast summary (from the most recent forecast issue)."""
    today = ist_today()
    issued = db.scalar(select(func.max(WeatherForecast.issued_date)))
    obs_date = db.scalar(select(func.max(WeatherObservation.date)).where(WeatherObservation.date < today))
    last7 = today - timedelta(days=7)
    out = []
    for d in db.scalars(select(District).order_by(District.name)):
        o = db.scalar(select(WeatherObservation).where(WeatherObservation.district_id == d.id, WeatherObservation.date == obs_date)) if obs_date else None
        fcs = db.scalars(select(WeatherForecast).where(WeatherForecast.district_id == d.id, WeatherForecast.issued_date == issued)
                         .order_by(WeatherForecast.target_date)).all() if issued else []
        rain_past7 = db.scalar(select(func.sum(WeatherObservation.precip_mm)).where(
            WeatherObservation.district_id == d.id, WeatherObservation.date >= last7, WeatherObservation.date < today))
        out.append({
            "district_id": d.id, "district": d.name, "observed": _obs(o) if o else None,
            "rain_past_7d_mm": round(rain_past7, 1) if rain_past7 is not None else None,
            "forecast": {
                "issued": issued.isoformat() if issued else None,
                "rain_total_mm": round(sum(f.precip_mm or 0 for f in fcs), 1) if fcs else None,
                "tmax_peak_c": max((f.tmax_c for f in fcs if f.tmax_c is not None), default=None),
                "days_tmax_ge_40": sum(1 for f in fcs if (f.tmax_c or 0) >= 40),
                "days": [_fc(f) for f in fcs],
            },
        })
    return {"as_of": issued.isoformat() if issued else None, "districts": out}


@router.get("/district/{district_id}")
def district_weather(district_id: int, days_back: int = Query(30, ge=1, le=400), db: Session = Depends(get_db)):
    if not db.get(District, district_id):
        raise HTTPException(404, "District not found")
    today = ist_today()
    obs = db.scalars(select(WeatherObservation).where(WeatherObservation.district_id == district_id,
                                                      WeatherObservation.date >= today - timedelta(days=days_back)).order_by(WeatherObservation.date)).all()
    issued = db.scalar(select(func.max(WeatherForecast.issued_date)).where(WeatherForecast.district_id == district_id))
    fcs = db.scalars(select(WeatherForecast).where(WeatherForecast.district_id == district_id, WeatherForecast.issued_date == issued)
                     .order_by(WeatherForecast.target_date)).all() if issued else []
    return {"observed": [_obs(o) for o in obs], "forecast": [_fc(f) for f in fcs], "forecast_issued": issued.isoformat() if issued else None}


@router.post("/refresh", dependencies=[Depends(require_roles("dmho", "admin"))])
def refresh(db: Session = Depends(get_db)):
    """Manual refresh (the scheduler does this automatically). Blocks until Open-Meteo answers (<~30 s)."""
    run = refresh_forecast(db)
    return {"status": run.status, "message": run.message, "rows": run.rows_accepted}
