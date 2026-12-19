"""Create the schema and load reference + SIMULATED sample data.

    python -m app.seed                 # first-time setup (skips if already seeded)
    python -m app.seed --reset         # drop everything and rebuild
    python -m app.seed --no-network    # skip Open-Meteo calls (weather tables stay empty; cases use climatology)

Weather is REAL (Open-Meteo). Cases, facilities, hospital status and supplies are SIMULATED.
"""
import argparse
import json
import logging
import math
from datetime import timedelta
from pathlib import Path

import numpy as np
from shapely import transform as shp_transform
from shapely.geometry import shape
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import BACKEND_DIR, get_settings
from .db import Base, SessionLocal, engine
from .models import (
    District, DistrictAdjacency, Disease, IngestionRun, User, utcnow,
)
from .reference import AP_TOTAL_POPULATION_2011, DISEASES, DISTRICTS, POPULATION_BASIS, SUPPLY_ITEMS
from .security import hash_password
from .services import sample_data
from .services.weather import backfill_archive, refresh_forecast
from .timeutil import ist_today

log = logging.getLogger("seed")
GEO = BACKEND_DIR / "data" / "geo" / "ap_districts.geojson"

DEMO_PASSWORD = "demo1234"  # local demo only; shown on the login screen
DEMO_USERS = [
    ("admin", "Platform Administrator", "admin", None),
    ("dmho", "Dr. DMHO (Demo)", "dmho", None),
    ("fieldworker", "Field Worker, Guntur (Demo)", "field_worker", "GNT"),
]


def area_km2(geom) -> float:
    k = math.cos(math.radians(16.0))  # local equal-area approximation; fine at state scale (<1% error)
    g = shp_transform(geom, lambda c: np.column_stack([c[:, 0] * k * 111.32, c[:, 1] * 110.57]))
    return g.area


def seed_reference(db: Session) -> None:
    from shapely.geometry import Point
    for code, name, group in DISEASES:
        db.add(Disease(code=code, name=name, risk_group=group))
    geo = {f["properties"]["name"]: f["geometry"] for f in json.loads(GEO.read_text())["features"]}
    missing = {r.name for r in DISTRICTS} ^ set(geo)
    if missing:
        raise RuntimeError(f"District list and GeoJSON disagree: {sorted(missing)}")
    scale = AP_TOTAL_POPULATION_2011 / sum(r.pop_k * 1000 for r in DISTRICTS)
    geoms = {}
    for r in DISTRICTS:
        g = shape(geo[r.name])
        geoms[r.code] = g
        lat, lon = r.lat, r.lon
        if not g.contains(Point(lon, lat)):  # approximate HQ point fell outside polygon: use an interior point
            rp = g.representative_point()
            lat, lon = rp.y, rp.x
            log.warning("HQ point for %s outside polygon; using representative point", r.name)
        db.add(District(code=r.code, name=r.name, region=r.region, hq_town=r.hq, lat=round(lat, 4), lon=round(lon, 4),
                        population=int(round(r.pop_k * 1000 * scale, -2)), population_basis=POPULATION_BASIS,
                        area_km2=round(area_km2(g), 1), geometry=geo[r.name]))
    db.flush()
    from .services import field
    field.ensure_areas(db)
    ids = {d.code: d.id for d in db.scalars(select(District))}
    codes = list(geoms)
    for i, a in enumerate(codes):
        for b in codes[i + 1:]:
            if geoms[a].buffer(0.005).intersects(geoms[b]):  # ~500 m tolerance for slivers between polygons
                db.add(DistrictAdjacency(district_id=ids[a], neighbor_id=ids[b]))
                db.add(DistrictAdjacency(district_id=ids[b], neighbor_id=ids[a]))
    for username, full, role, dcode in DEMO_USERS:
        db.add(User(username=username, full_name=full, role=role, password_hash=hash_password(DEMO_PASSWORD),
                    district_id=ids[dcode] if dcode else None))
    db.flush()


def _log_run(db: Session, kind: str, rows: int, msg: str) -> None:
    now = utcnow()
    db.add(IngestionRun(kind=kind, source_name="simulated-generator", status="success", rows_received=rows,
                        rows_accepted=rows, message=msg, started_at=now, finished_at=now))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="drop all tables first")
    ap.add_argument("--no-network", action="store_true", help="skip Open-Meteo calls")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    Path(BACKEND_DIR / "data").mkdir(exist_ok=True)
    if args.reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        if db.scalar(select(District.id).limit(1)) is not None:
            log.info("Database already seeded (use --reset to rebuild).")
            return
        log.info("Seeding districts, adjacency, users ...")
        seed_reference(db)
        db.commit()

        if not args.no_network:
            today = ist_today()
            start = today - timedelta(days=365 * sample_data.HISTORY_YEARS + 75)
            log.info("Fetching real weather history from Open-Meteo (ERA5), this takes a few minutes ...")
            r = backfill_archive(db, start, today - timedelta(days=6))
            log.info("  archive: %s - %s", r.status, r.message)
            r = refresh_forecast(db)
            log.info("  forecast: %s - %s", r.status, r.message)

        log.info("Generating SIMULATED weekly case counts ...")
        out = sample_data.generate_cases(db, np.random.default_rng(sample_data.SEED))
        _log_run(db, "cases", out["rows"], f"{out['weeks']} weeks x 28 districts x 5 diseases; {out['climatology_weeks']} district-weeks used climatology")
        if out["climatology_weeks"]:
            log.warning("  %d district-weeks had no stored weather -> climatology fallback", out["climatology_weeks"])
        log.info("Generating SIMULATED facilities, hospital status and supplies ...")
        nf = sample_data.generate_facilities(db)
        hs = sample_data.generate_hospital_data(db)
        _log_run(db, "hospital_status", hs["status_rows"], f"{nf} facilities")
        _log_run(db, "hospital_supplies", hs["supply_rows"], f"{len(SUPPLY_ITEMS)} tracked items")
        db.commit()
        log.info("Done. Cases: %s rows, facilities: %s, status rows: %s", out["rows"], nf, hs["status_rows"])


if __name__ == "__main__":
    main()
