"""Demo scenario: "Monsoon dengue surge" — builds a SEPARATE demo database with pre-computed results.

    python -m app.demo_scenario           # copies data/ews.db -> data/demo.db, applies the scenario, runs the pipeline
    EWS_DATABASE_URL=sqlite:///.../data/demo.db uvicorn app.main:app     (or ./run-demo.sh)

Storyline (all SIMULATED, clearly flagged in the UI via the 'scenario' config):
  SURGE      NTR, Guntur, Krishna, Eluru: dengue (and chikungunya) rising for 6 weeks across touching districts;
             hospitals filling up, test kits running low.   West Godavari: milder rise.
  DECOYS     Anantapur, Visakhapatnam: extreme rain in the observed + forecast weather, but NO case growth.
             The platform must rank them BELOW the surge districts (weather is a factor, not proof).
  ARTIFACT   Kakinada: last week's "spike" is a reporting backlog catch-up (previous week under-reported).
  BLIP       Tirupati: a single-week jump with no corroboration -> held for review by the cross-check agents.
  GAP        Kurnool: no report at all for the latest week.
  Everywhere else the background is quiet, so the story is legible.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from .config import BACKEND_DIR
from .db import Base, make_engine
from .models import (
    ActionBrief, ActionEvent, Alert, Anomaly, AppConfig, DemandForecast, District, Facility, HospitalStatus, HospitalSupply, PipelineRun,
    Report, RiskScore, SpatialSignal, WeatherForecast, WeatherObservation, WeeklyCase,
)
from .timeutil import ist_today

SURGE = {"NTR": [1.0, 1.1, 1.4, 1.9, 2.6, 3.5], "GNT": [1.0, 1.1, 1.35, 1.8, 2.5, 3.3], "KRI": [1.0, 1.05, 1.3, 1.7, 2.3, 3.0], "ELR": [1.0, 1.1, 1.3, 1.7, 2.2, 2.9],
         "WG": [1.0, 1.0, 1.1, 1.3, 1.6, 2.0]}
DECOYS = ["ATP", "VSP"]
ARTIFACT, GAP, BLIP = "KKD", "KNL", "TPT"
VECTOR = ["dengue", "malaria", "chikungunya"]
QUIET = VECTOR + ["diarrheal"]


def _last_week(db: Session):
    return db.scalar(select(func.max(WeeklyCase.week_start)))


def _series(db, did, dis, weeks):
    rows = {w.week_start: w for w in db.scalars(select(WeeklyCase).where(WeeklyCase.district_id == did, WeeklyCase.disease_code == dis, WeeklyCase.week_start.in_(weeks)))}
    return rows


def apply_monsoon_dengue(db: Session, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    L = _last_week(db)
    weeks = [L - timedelta(weeks=i) for i in range(5, -1, -1)]               # the 6 scenario weeks, oldest first
    base_weeks = [L - timedelta(weeks=i) for i in range(13, 5, -1)]
    dist = {d.code: d for d in db.scalars(select(District))}

    def base(did, dis):
        vals = [r.cases for r in _series(db, did, dis, base_weeks).values() if r.cases is not None]
        return max(float(np.median(vals)) if vals else 10.0, 30.0 if dis == "dengue" else 8.0 if dis != "diarrheal" else 50.0)

    def put(did, dis, w, v):
        row = db.scalar(select(WeeklyCase).where(WeeklyCase.district_id == did, WeeklyCase.disease_code == dis, WeeklyCase.week_start == w))
        row.cases, row.report_status, row.source = (None, "missing", "scenario") if v is None else (int(round(v)), "reported", "scenario")

    focus = set(SURGE)
    for code, d in dist.items():
        for dis in QUIET:
            b = base(d.id, dis)
            for k, w in enumerate(weeks):
                if code in SURGE and dis == "dengue":
                    v = b * SURGE[code][k]
                elif code in SURGE and dis == "chikungunya":
                    v = b * (1 + (SURGE[code][k] - 1) * 0.6)
                else:
                    v = b                                                        # quiet / flat background (and the weather decoys)
                put(d.id, dis, w, v * rng.uniform(0.95, 1.05))
    # artifact: Kakinada dengue — previous week under-reported, latest week carries the catch-up
    kk = dist[ARTIFACT].id
    b = base(kk, "dengue")
    put(kk, "dengue", weeks[-2], 0.08 * b)
    put(kk, "dengue", weeks[-1], 2.4 * b)
    # blip: Tirupati dengue jumps for ONE week only (unconfirmed) -> cross-check agents should hold the alert
    tp = dist[BLIP].id
    put(tp, "dengue", weeks[-1], 3.2 * base(tp, "dengue"))
    # gap: Kurnool latest week missing for every disease
    for dis in QUIET + ["heat_illness"]:
        put(dist[GAP].id, dis, weeks[-1], None)
    # make sure other districts did not keep a leftover latest-week gap from the base data
    for d in dist.values():
        if d.code != GAP:
            for dis in QUIET + ["heat_illness"]:
                row = db.scalar(select(WeeklyCase).where(WeeklyCase.district_id == d.id, WeeklyCase.disease_code == dis, WeeklyCase.week_start == weeks[-1]))
                if row.cases is None:
                    put(d.id, dis, weeks[-1], base(d.id, dis) if dis != "heat_illness" else 0)

    # ---- weather: monsoon rain in surge + decoy districts (observed last 40 days + forecast) ----
    ref = db.scalar(select(func.max(WeatherObservation.date)))
    wx_codes = list(SURGE) + DECOYS
    for code in wx_codes:
        did = dist[code].id
        decoy = code in DECOYS
        for i in range(0, 40):
            day = ref - timedelta(days=i)
            o = db.scalar(select(WeatherObservation).where(WeatherObservation.district_id == did, WeatherObservation.date == day))
            if o is None:
                continue
            rain = (35 + 25 * np.sin(i / 2.5) + (110 if i in (1, 2, 3, 12) else 0)) if decoy else (18 + 14 * np.sin(i / 3) + (65 if i in (9, 10, 16) else 0))
            o.precip_mm, o.tmax_c, o.tmin_c, o.apparent_tmax_c, o.rh_mean_pct, o.source = round(float(max(rain, 0)), 1), round(31.6 + 0.9 * float(np.sin(i / 4.0)), 1), 24.0, 38.0, 86.0, "scenario"
        for f in db.scalars(select(WeatherForecast).where(WeatherForecast.district_id == did)):
            j = (f.target_date - (ref + timedelta(days=1))).days
            f.precip_mm = float(75 + 30 * np.sin(j)) if decoy else float(35 + 15 * np.sin(j))
            f.tmax_c, f.tmin_c, f.apparent_tmax_c, f.precip_prob_max_pct, f.rh_mean_pct, f.source = 31.5, 24.0, 37.5, 90.0, 87.0, "scenario"

    # ---- hospitals under strain in the surge districts ----
    snaps = db.scalars(select(HospitalStatus.as_of).distinct().order_by(HospitalStatus.as_of.desc()).limit(3)).all()
    # Strain is uneven in real surges: referral hospitals (teaching/district) fill first, smaller facilities keep some slack.
    type_occ = {"TH": 0.97, "DH": 0.96, "AH": 0.86, "CHC": 0.66}
    for code in ("NTR", "GNT", "KRI", "ELR"):
        for f in db.scalars(select(Facility).where(Facility.district_id == dist[code].id)):
            for k, asof in enumerate(snaps):
                s = db.scalar(select(HospitalStatus).where(HospitalStatus.facility_id == f.id, HospitalStatus.as_of == asof))
                if s:
                    occ = type_occ[f.type] - [0.0, 0.06, 0.13][k]
                    s.general_beds_occupied = min(s.general_beds_total, int(s.general_beds_total * occ * rng.uniform(0.985, 1.01)))
                    if s.icu_beds_total:
                        s.icu_beds_occupied = min(s.icu_beds_total, int(s.icu_beds_total * min(1.0, occ + 0.03)))
                    if code in ("ELR",):
                        s.doctors_present = int((s.doctors_sanctioned or 0) * 0.6)
            for sup in db.scalars(select(HospitalSupply).where(HospitalSupply.facility_id == f.id, HospitalSupply.as_of == snaps[0], HospitalSupply.item_code.in_(["dengue_test_kits", "paracetamol"]))):
                sup.stock_units = int(sup.avg_daily_use * rng.uniform(1.2, 3.5))
    db.merge(AppConfig(key="scenario", value={
        "key": "monsoon_dengue", "name": "Monsoon dengue surge — DEMO SCENARIO",
        "description": "Simulated storyline: dengue rising across NTR, Guntur, Krishna and Eluru; heavy-rain decoys (Anantapur, Visakhapatnam) with no case growth; a reporting-backlog artifact (Kakinada); a one-week unconfirmed jump held for a second check (Tirupati); a missing report (Kurnool).",
        "surge": list(SURGE), "decoys": DECOYS, "artifact": ARTIFACT, "gap": GAP, "blip": BLIP}))
    db.flush()
    return {"last_week": L.isoformat(), "weeks": [w.isoformat() for w in weeks]}


def reset_pipeline_outputs(db: Session):
    for m in (ActionEvent, Alert, ActionBrief, Report, RiskScore, Anomaly, SpatialSignal, DemandForecast, PipelineRun):
        db.execute(delete(m))
    db.execute(delete(AppConfig).where(AppConfig.key.in_(["weather_analysis", "backtest"])))
    db.flush()


def build_demo(src: Path | None = None, out: Path | None = None) -> Path:
    src = src or BACKEND_DIR / "data" / "ews.db"
    out = out or BACKEND_DIR / "data" / "demo.db"
    for ext in ("", "-wal", "-shm"):
        Path(str(out) + ext).unlink(missing_ok=True)
    s, d = sqlite3.connect(src), sqlite3.connect(out)
    s.backup(d)                                       # consistent copy even while the API is running
    s.close(); d.close()
    eng = make_engine(f"sqlite:///{out}")
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    with Sess() as db:
        reset_pipeline_outputs(db)
        info = apply_monsoon_dengue(db)
        db.commit()
    from .agents import coordinator, reporting
    rid = coordinator.run_pipeline("demo", allow_network=False, sf=Sess)
    with Sess() as db:
        reporting.get_backtest(db, refresh=True)
        reporting.generate_weekly(db, rid)
        reporting.generate_daily(db, rid)
        db.commit()
    with Sess() as db:                                  # simulated community reports + field surveys (clearly labelled), after the pipeline so alerts exist
        import numpy as np
        from .services import community, field
        rng = np.random.default_rng(11)
        community.simulate(db, rng)
        field.simulate(db, rng)
        db.commit()
    eng.dispose()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    p = build_demo(a.src, a.out)
    print("demo database ready:", p)
