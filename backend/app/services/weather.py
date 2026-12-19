"""Open-Meteo ingestion (free, no API key).

- refresh_forecast(): one batched call for all districts -> observed (past days) + forecast (next days)
- backfill_archive(): ERA5 reanalysis history, chunked, for seasonality / "compare to past years"

Failures never raise into the scheduler: they are recorded as a failed IngestionRun so the
freshness indicator turns amber/red instead of silently serving stale numbers as if they were fresh.
We never fabricate weather values on failure.
"""
import logging
import time
from datetime import date, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import District, IngestionRun, WeatherForecast, WeatherObservation, utcnow
from ..timeutil import ist_today

log = logging.getLogger(__name__)

FORECAST_VARS = ("temperature_2m_max,temperature_2m_min,apparent_temperature_max,precipitation_sum,"
                 "precipitation_probability_max,relative_humidity_2m_mean")
ARCHIVE_VARS = "temperature_2m_max,temperature_2m_min,apparent_temperature_max,precipitation_sum,relative_humidity_2m_mean"

# Physical sanity ranges. Out-of-range readings are dropped (set NULL) and counted as warnings.
RANGES = {
    "temperature_2m_max": (-5, 55), "temperature_2m_min": (-5, 50), "apparent_temperature_max": (-10, 70),
    "precipitation_sum": (0, 1500), "precipitation_probability_max": (0, 100), "relative_humidity_2m_mean": (0, 100),
}


class WeatherFetchError(RuntimeError):
    pass


def _get(client: httpx.Client, url: str, params: dict, retries: int = 3) -> list[dict]:
    """GET + retry with backoff. Returns a list with one entry per requested location."""
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = client.get(url, params=params)
            if r.status_code == 429 or r.status_code >= 500:
                raise WeatherFetchError(f"HTTP {r.status_code}")
            data = r.json()
            if isinstance(data, dict) and data.get("error"):
                raise WeatherFetchError(f"Open-Meteo: {data.get('reason', 'unknown error')}")
            r.raise_for_status()
            return data if isinstance(data, list) else [data]
        except (httpx.HTTPError, WeatherFetchError, ValueError) as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise WeatherFetchError(f"{type(last).__name__}: {last}")


def _clean(var: str, v):
    if v is None:
        return None
    lo, hi = RANGES[var]
    return float(v) if lo <= v <= hi else "BAD"


def _rows_from_payload(districts: list[District], payload: list[dict], variables: list[str]) -> tuple[list[dict], int]:
    if len(payload) != len(districts):
        raise WeatherFetchError(f"Expected {len(districts)} locations, got {len(payload)}")
    rows, bad = [], 0
    for d, loc in zip(districts, payload):
        daily = loc.get("daily") or {}
        times = daily.get("time") or []
        for i, t in enumerate(times):
            row = {"district_id": d.id, "date": date.fromisoformat(t)}
            for var in variables:
                series = daily.get(var)
                v = _clean(var, series[i]) if series and i < len(series) else None
                if v == "BAD":
                    bad += 1
                    v = None
                row[var] = v
            rows.append(row)
    return rows, bad


def _upsert(db: Session, model, rows: list[dict], date_col: str, field_map: dict[str, str],
            extra: dict, key_extra: tuple[str, ...] = ()) -> int:
    """Portable upsert (SQLite and PostgreSQL): load existing rows in the date range, update or insert.

    Unique key = (district_id, <date_col>, *key_extra) where key_extra names entries of `extra`.
    """
    if not rows:
        return 0
    dates = [r["date"] for r in rows]
    q = select(model).where(getattr(model, date_col).between(min(dates), max(dates)))
    for k in key_extra:
        q = q.where(getattr(model, k) == extra[k])
    existing = {(o.district_id, getattr(o, date_col), *(getattr(o, k) for k in key_extra)): o for o in db.scalars(q)}
    for r in rows:
        vals = {attr: r.get(var) for var, attr in field_map.items()}
        obj = existing.get((r["district_id"], r["date"], *(extra[k] for k in key_extra)))
        if obj is None:
            db.add(model(district_id=r["district_id"], **{date_col: r["date"]}, **vals, **extra))
        else:
            for k, v in {**vals, **extra}.items():
                setattr(obj, k, v)
    return len(rows)


OBS_MAP = {"temperature_2m_max": "tmax_c", "temperature_2m_min": "tmin_c", "apparent_temperature_max": "apparent_tmax_c",
           "precipitation_sum": "precip_mm", "relative_humidity_2m_mean": "rh_mean_pct"}
FC_MAP = {**OBS_MAP, "precipitation_probability_max": "precip_prob_max_pct"}


def _start_run(db: Session, kind: str, source: str) -> IngestionRun:
    run = IngestionRun(kind=kind, source_name=source, status="failed")
    db.add(run)
    db.flush()
    return run


def refresh_forecast(db: Session, past_days: int = 7, forecast_days: int = 7, client: httpx.Client | None = None) -> IngestionRun:
    """Fetch observed (recent past) + forecast for every district in a single batched request."""
    s = get_settings()
    run = _start_run(db, "weather_forecast", "open-meteo.com")
    districts = list(db.scalars(select(District).order_by(District.id)))
    own = client is None
    client = client or httpx.Client(timeout=s.weather_timeout_s)
    try:
        params = {
            "latitude": ",".join(f"{d.lat:.4f}" for d in districts),
            "longitude": ",".join(f"{d.lon:.4f}" for d in districts),
            "daily": FORECAST_VARS, "timezone": "Asia/Kolkata",
            "past_days": past_days, "forecast_days": forecast_days,
        }
        payload = _get(client, s.open_meteo_forecast_url, params)
        rows, bad = _rows_from_payload(districts, payload, FORECAST_VARS.split(","))
        today = ist_today()
        past = [r for r in rows if r["date"] < today]
        future = [r for r in rows if r["date"] >= today]
        fetched = utcnow()
        n_obs = _upsert(db, WeatherObservation, past, "date", OBS_MAP,
                        {"source": "open-meteo:analysis", "fetched_at": fetched})
        n_fc = _upsert(db, WeatherForecast, future, "target_date", FC_MAP,
                       {"source": "open-meteo:forecast", "fetched_at": fetched, "issued_date": today},
                       key_extra=("issued_date",))
        run.status = "success"
        run.rows_received = len(rows)
        run.rows_accepted = n_obs + n_fc
        run.rows_rejected = 0
        if bad:
            run.warnings = [{"message": f"{bad} out-of-range readings dropped"}]
        run.message = f"{n_obs} observed + {n_fc} forecast district-days"
    except Exception as e:  # noqa: BLE001 - recorded, not raised (scheduler-safe)
        log.warning("weather refresh failed: %s", e)
        run.status = "failed"
        run.message = str(e)[:500]
    finally:
        run.finished_at = utcnow()
        if own:
            client.close()
    db.commit()
    return run


def backfill_archive(db: Session, start: date, end: date, client: httpx.Client | None = None,
                     locations_per_call: int = 7, days_per_call: int = 366) -> IngestionRun:
    """ERA5 reanalysis history. ERA5 lags real time by ~5 days; the newest days come from refresh_forecast()."""
    s = get_settings()
    run = _start_run(db, "weather_archive", "open-meteo.com archive (ERA5)")
    districts = list(db.scalars(select(District).order_by(District.id)))
    own = client is None
    client = client or httpx.Client(timeout=max(s.weather_timeout_s, 90))
    total = 0
    try:
        for i in range(0, len(districts), locations_per_call):
            group = districts[i:i + locations_per_call]
            cur = start
            while cur <= end:
                chunk_end = min(cur + timedelta(days=days_per_call - 1), end)
                params = {
                    "latitude": ",".join(f"{d.lat:.4f}" for d in group),
                    "longitude": ",".join(f"{d.lon:.4f}" for d in group),
                    "start_date": cur.isoformat(), "end_date": chunk_end.isoformat(),
                    "daily": ARCHIVE_VARS, "timezone": "Asia/Kolkata",
                }
                payload = _get(client, s.open_meteo_archive_url, params)
                rows, _ = _rows_from_payload(group, payload, ARCHIVE_VARS.split(","))
                # Skip days with no data at all (ERA5 trails real time by several days)
                rows = [r for r in rows if any(r[v] is not None for v in OBS_MAP)]
                total += _upsert(db, WeatherObservation, rows, "date", OBS_MAP,
                                 {"source": "open-meteo:era5", "fetched_at": utcnow()})
                db.flush()
                cur = chunk_end + timedelta(days=1)
        run.status = "success"
        run.rows_received = run.rows_accepted = total
        run.message = f"{start} -> {end}: {total} district-days"
    except Exception as e:  # noqa: BLE001
        log.warning("weather archive backfill failed: %s", e)
        run.status = "partial" if total else "failed"
        run.rows_received = run.rows_accepted = total
        run.message = str(e)[:500]
    finally:
        run.finished_at = utcnow()
        if own:
            client.close()
    db.commit()
    return run
