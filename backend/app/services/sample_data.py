"""SIMULATED data generators. Everything produced here is stored with source='simulated'.

Not calibrated to real IDSP/NVBDCP surveillance. The goal is a *plausible* shape so the platform can be
developed and demoed: seasonality, regional hot-spots, persistence (so case growth is meaningful),
weather coupling (lagged real Open-Meteo rainfall/heat where available), plus deliberately injected
reporting gaps / backlog dumps / genuine surges that the Sprint-2 anomaly agent must tell apart.
The injected events are written to data/sample/injected_events.json as ground truth for testing.
"""
from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
from shapely.geometry import Point, shape
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import BACKEND_DIR
from ..models import (
    District, Facility, HospitalStatus, HospitalSupply, WeatherObservation, WeeklyCase,
)
from ..reference import DISTRICTS, SUPPLY_ITEMS
from ..timeutil import last_complete_week_start, week_start

SEED = 20260101
HISTORY_YEARS = 3
SNAPSHOT_WEEKS = 8

DISEASE_CODES = ("dengue", "malaria", "chikungunya", "diarrheal", "heat_illness")

# peak weekly cases per 100,000 population at driver = 1.0, before district multipliers
PEAK_RATE = {"dengue": 5.0, "malaria": 3.0, "chikungunya": 1.5, "diarrheal": 45.0, "heat_illness": 6.0}


def _mult(code: str, region: str, disease: str) -> float:
    tribal = {"ASR", "PVM", "PLV"}
    if disease == "malaria":
        return {"ASR": 5.0, "PVM": 3.5, "PLV": 3.5, "ANK": 1.2, "VZM": 1.2, "VSP": 1.0, "SKL": 1.0}.get(
            code, 0.4 if region == "Coastal Andhra" else 0.25)
    if disease == "dengue":
        return {"VSP": 1.6, "NTR": 1.8, "GNT": 1.5, "KKD": 1.3, "EG": 1.3, "TPT": 1.2, "NLR": 1.1, "ASR": 0.5, "PVM": 0.6}.get(code, 0.9)
    if disease == "chikungunya":
        return {"NTR": 1.5, "GNT": 1.5, "KRI": 1.3, "WG": 1.2, "ELR": 1.2}.get(code, 0.8)
    if disease == "diarrheal":
        return 1.3 if code in tribal else 1.15 if region == "Rayalaseema" else 1.0
    if disease == "heat_illness":
        special = {"KDP": 1.4, "KNL": 1.3, "NDL": 1.3, "ATP": 1.2, "PLN": 1.2, "PKM": 1.2, "MKP": 1.2, "SKL": 1.0, "GNT": 1.0}
        return special.get(code, 0.9 if region == "Rayalaseema" else 0.6 if region == "Coastal Andhra" else 0.5)
    return 1.0


def _sat(x: float) -> float:
    return x / (1.0 + x)


def _temp_suit(t: float) -> float:
    return math.exp(-(((t - 28.0) / 7.0) ** 2))


# --------------------------------------------------------------------------------------------------
# weather features per (district, week)
# --------------------------------------------------------------------------------------------------
def _climatology_week(region: str, wk: date) -> dict:
    """Crude fallback when no real weather is stored for that week. Flagged by the caller."""
    doy = wk.timetuple().tm_yday + 3
    amp = 6.0 if region == "Rayalaseema" else 5.0
    tmax = 33.0 + amp * math.sin(2 * math.pi * (doy - 44) / 365.0)  # peaks mid-May
    monsoon = max(0.0, math.sin(math.pi * (doy - 150) / 150.0)) if 150 <= doy <= 300 else 0.0
    ne = max(0.0, math.sin(math.pi * (doy - 285) / 70.0)) if 285 <= doy <= 355 and region != "Uttarandhra" else 0.0
    rain = 55.0 * monsoon + 35.0 * ne
    return {"rain": rain, "tmax": tmax, "tmean": tmax - 6.0, "heat_days": max(0.0, min(7.0, (tmax - 37.0) * 1.5)), "n": 7, "clim": True}


def weekly_weather(db: Session, districts: list[District], weeks: list[date]) -> tuple[dict, int]:
    """{(district_id, week_start): features}. Returns (features, n_weeks_from_climatology)."""
    lo, hi = min(weeks), max(weeks) + timedelta(days=6)
    acc: dict[tuple, dict] = {}
    for o in db.scalars(select(WeatherObservation).where(WeatherObservation.date.between(lo, hi))):
        k = (o.district_id, week_start(o.date))
        a = acc.setdefault(k, {"rain": 0.0, "tmax": [], "tmin": [], "heat": 0, "n": 0})
        a["rain"] += o.precip_mm or 0.0
        if o.tmax_c is not None:
            a["tmax"].append(o.tmax_c)
            a["heat"] += 1 if o.tmax_c >= 40.0 else 0
        if o.tmin_c is not None:
            a["tmin"].append(o.tmin_c)
        a["n"] += 1
    out, clim = {}, 0
    for d in districts:
        for w in weeks:
            a = acc.get((d.id, w))
            if a and a["n"] >= 5 and a["tmax"]:
                tmax = sum(a["tmax"]) / len(a["tmax"])
                tmin = sum(a["tmin"]) / len(a["tmin"]) if a["tmin"] else tmax - 8
                out[(d.id, w)] = {"rain": a["rain"] * 7 / a["n"], "tmax": tmax, "tmean": (tmax + tmin) / 2,
                                  "heat_days": a["heat"] * 7 / a["n"], "n": a["n"], "clim": False}
            else:
                out[(d.id, w)] = _climatology_week(d.region, w)
                clim += 1
    return out, clim


def _driver(disease: str, feats: dict[date, dict], w: date) -> float:
    def lagmean(lo: int, hi: int) -> float:
        vals = [feats[w - timedelta(weeks=i)]["rain"] for i in range(lo, hi + 1) if (w - timedelta(weeks=i)) in feats]
        return sum(vals) / len(vals) if vals else 0.0
    f = feats[w]
    if disease == "dengue":
        return 0.12 + _sat(lagmean(2, 5) / 50.0) * _temp_suit(f["tmean"])
    if disease == "malaria":
        return 0.08 + _sat(lagmean(3, 6) / 60.0) * _temp_suit(f["tmean"])
    if disease == "chikungunya":
        return 0.08 + _sat(lagmean(4, 7) / 60.0) * _temp_suit(f["tmean"])
    if disease == "diarrheal":
        return 0.45 + 0.35 * _sat(f["rain"] / 60.0) + 0.25 * _sat(max(f["tmax"] - 33.0, 0.0) / 4.0)
    if disease == "heat_illness":
        return 0.7 * (f["heat_days"] / 7.0) ** 1.3 + 0.3 * _sat(max(f["tmax"] - 37.0, 0.0) / 3.0) * (1 if f["tmax"] > 35 else 0)
    raise KeyError(disease)


# --------------------------------------------------------------------------------------------------
# weekly cases
# --------------------------------------------------------------------------------------------------
def generate_cases(db: Session, rng: np.random.Generator, today: date | None = None) -> dict:
    districts = list(db.scalars(select(District).order_by(District.id)))
    last = last_complete_week_start(today)
    first = last - timedelta(weeks=52 * HISTORY_YEARS)
    weeks = [first + timedelta(weeks=i) for i in range(int((last - first).days // 7) + 1)]
    feat_first = first - timedelta(weeks=8)  # lagged drivers need earlier weeks
    feat_weeks = [feat_first + timedelta(weeks=i) for i in range(int((last - feat_first).days // 7) + 1)]
    feats, n_clim = weekly_weather(db, districts, feat_weeks)

    series: dict[tuple, list[int]] = {}
    for d in districts:
        dfeats = {w: feats[(d.id, w)] for w in feat_weeks}
        for dis in DISEASE_CODES:
            year_level: dict[int, float] = {}
            u = 0.0
            vals = []
            for w in weeks:
                iso_year = w.isocalendar().year
                if iso_year not in year_level:  # epidemic-year level shift, per district x disease x year
                    year_level[iso_year] = math.exp(rng.normal(0.0, 0.25))
                u = 0.8 * u + rng.normal(0.0, 0.22)  # persistence => meaningful growth rates
                rate = PEAK_RATE[dis] * _mult(d.code, d.region, dis) * _driver(dis, dfeats, w) * year_level[iso_year] * math.exp(u)
                m = d.population / 100_000.0 * rate
                k = 20.0
                vals.append(int(rng.negative_binomial(k, k / (k + m))) if m > 0.01 else 0)
            series[(d.id, dis)] = vals

    # ---- injected ground-truth events (for testing anomaly detection later) -----------------------
    events: list[dict] = []
    by_id = {d.id: d for d in districts}
    nweeks = len(weeks)
    pick = list(districts)
    rng_py = random.Random(SEED)
    rng_py.shuffle(pick)

    # 1) genuine surges: sustained, multi-week, strong
    surge_cfg = [("diarrheal", 2.6, 4), ("dengue", 3.0, 5)]
    for (dis, factor, length), d in zip(surge_cfg, pick[:2]):
        start = nweeks - rng_py.randint(14, 26)
        for i in range(length):
            ramp = 1 + (factor - 1) * math.sin(math.pi * (i + 1) / (length + 1))
            series[(d.id, dis)][start + i] = int(series[(d.id, dis)][start + i] * ramp)
        events.append({"type": "real_surge", "district": d.name, "disease": dis, "week_start": weeks[start].isoformat(),
                       "weeks": length, "peak_multiplier": factor})

    # 2) reporting outage: all diseases missing for 1-2 weeks in a district
    missing: set[tuple[int, str, int]] = set()
    for d in pick[2:5]:
        start = nweeks - rng_py.randint(6, 30)
        length = rng_py.randint(1, 2)
        for i in range(length):
            for dis in DISEASE_CODES:
                missing.add((d.id, dis, start + i))
        events.append({"type": "reporting_outage", "district": d.name, "disease": "all", "week_start": weeks[start].isoformat(), "weeks": length})

    # 3) backlog dump: week t under-reported, week t+1 carries both => artificial spike
    for d in pick[5:7]:
        dis = rng_py.choice(["dengue", "diarrheal"])
        t = nweeks - rng_py.randint(5, 20)
        a, b = series[(d.id, dis)][t], series[(d.id, dis)][t + 1]
        reported_now = int(a * 0.1)            # only ~10% of week t's cases get reported on time...
        series[(d.id, dis)][t] = reported_now
        series[(d.id, dis)][t + 1] = b + (a - reported_now)  # ...the rest lands in week t+1 as an artificial spike
        events.append({"type": "backlog_dump", "district": d.name, "disease": dis, "week_start": weeks[t].isoformat(), "weeks": 2})

    # 4) latest week incomplete for a few districts (realistic: the newest week lags)
    for d in pick[7:10]:
        for dis in DISEASE_CODES:
            missing.add((d.id, dis, nweeks - 1))
        events.append({"type": "latest_week_missing", "district": d.name, "disease": "all", "week_start": weeks[-1].isoformat(), "weeks": 1})

    # 5) background random single-week gaps (~0.8%)
    n_random = 0
    for d in districts:
        for dis in DISEASE_CODES:
            for i in range(nweeks):
                if rng.random() < 0.008:
                    missing.add((d.id, dis, i))
                    n_random += 1
    events.append({"type": "random_gaps", "count": n_random})

    rows = []
    for (did, dis), vals in series.items():
        for i, w in enumerate(weeks):
            gap = (did, dis, i) in missing
            rows.append(WeeklyCase(district_id=did, disease_code=dis, week_start=w, cases=None if gap else max(0, int(vals[i])),
                                   report_status="missing" if gap else "reported", source="simulated"))
    db.bulk_save_objects(rows)
    db.flush()

    out = BACKEND_DIR / "data" / "sample"
    out.mkdir(parents=True, exist_ok=True)
    (out / "injected_events.json").write_text(json.dumps({
        "note": "Ground truth for SIMULATED data. Do not feed to the detection agents; use only to evaluate them.",
        "generated_through_week": last.isoformat(), "events": events}, indent=2))
    return {"rows": len(rows), "weeks": nweeks, "climatology_weeks": n_clim, "events": len(events), "last_week": last}


# --------------------------------------------------------------------------------------------------
# facilities, hospital status, supplies
# --------------------------------------------------------------------------------------------------
def _point_in(geom, rng: random.Random):
    minx, miny, maxx, maxy = geom.bounds
    for _ in range(500):
        p = Point(rng.uniform(minx, maxx), rng.uniform(miny, maxy))
        if geom.contains(p):
            return p.y, p.x
    rp = geom.representative_point()
    return rp.y, rp.x


def generate_facilities(db: Session) -> int:
    rng = random.Random(SEED + 1)
    refs = {r.code: r for r in DISTRICTS}
    n = 0
    for d in db.scalars(select(District).order_by(District.id)):
        ref = refs[d.code]
        geom = shape(d.geometry)

        def add(code, name, typ, lat, lon):
            nonlocal n
            db.add(Facility(district_id=d.id, code=code, name=name, type=typ, lat=lat, lon=lon, is_simulated=True))
            n += 1
        add(f"{d.code}-DH-1", f"District Hospital, {d.hq_town}", "DH", d.lat, d.lon)
        if ref.teaching:
            add(f"{d.code}-TH-1", f"Government General Hospital, {d.hq_town}", "TH", d.lat + 0.01, d.lon + 0.01)
        for k in range(1, (3 if d.population > 2_000_000 else 2) + 1):
            la, lo = _point_in(geom, rng)
            add(f"{d.code}-AH-{k}", f"Area Hospital {k}, {d.name}", "AH", la, lo)
        for k in range(1, 3):
            la, lo = _point_in(geom, rng)
            add(f"{d.code}-CHC-{k}", f"CHC {k}, {d.name}", "CHC", la, lo)
    db.flush()
    return n


_SPEC = {  # type: (beds, icu, iso, vents, docs, nurses, ambulances)
    "TH": ((600, 1100), (40, 90), (20, 40), (25, 60), (150, 300), (300, 500), (4, 10)),
    "DH": ((200, 400), (12, 30), (10, 25), (8, 20), (40, 80), (100, 180), (3, 7)),
    "AH": ((100, 200), (4, 10), (6, 12), (2, 6), (15, 30), (40, 70), (2, 4)),
    "CHC": ((30, 100), (0, 4), (4, 8), (0, 2), (4, 10), (10, 25), (0, 2)),
}


def generate_hospital_data(db: Session, today: date | None = None) -> dict:
    rng = random.Random(SEED + 2)
    from ..timeutil import ist_today
    latest = week_start(today or ist_today())
    snaps = [latest - timedelta(weeks=i) for i in range(SNAPSHOT_WEEKS - 1, -1, -1)]

    # district burden: recent weekly cases vs trailing-year mean => occupancy pressure
    cut = latest - timedelta(weeks=60)
    tot: dict[tuple, int] = defaultdict(int)
    for did, wk, c in db.execute(select(WeeklyCase.district_id, WeeklyCase.week_start, WeeklyCase.cases).where(
            WeeklyCase.week_start >= cut, WeeklyCase.cases.is_not(None), WeeklyCase.disease_code != "heat_illness")):
        tot[(did, wk)] += c
    burden: dict[tuple, float] = {}
    districts = {d.id: d for d in db.scalars(select(District))}
    for did in districts:
        hist = [v for (d, w), v in tot.items() if d == did]
        mean = sum(hist) / len(hist) if hist else 1.0
        for s in snaps:
            recent = [tot.get((did, s - timedelta(weeks=k))) for k in (1, 2)]
            recent = [r for r in recent if r is not None]
            burden[(did, s)] = (sum(recent) / len(recent) / mean) if recent and mean else 1.0

    n_status = n_sup = 0
    for f in db.scalars(select(Facility).order_by(Facility.id)):
        sp = _SPEC[f.type]
        pop_scale = min(1.3, max(0.8, districts[f.district_id].population / 2_000_000)) if f.type == "DH" else 1.0
        beds = int(rng.uniform(*sp[0]) * pop_scale)
        icu = rng.randint(*sp[1])
        iso = rng.randint(*sp[2])
        vents = rng.randint(*sp[3])
        docs = rng.randint(*sp[4])
        nurses = rng.randint(*sp[5])
        stressed = rng.random() < 0.14
        base_occ = rng.gauss(0.88 if stressed else 0.60, 0.05 if stressed else 0.09)
        attend = rng.uniform(0.52, 0.72) if stressed else rng.uniform(0.80, 0.97)
        weak_items = set(rng.sample(list(SUPPLY_ITEMS), rng.randint(2, 3))) if stressed else set()
        cover = {c: (rng.uniform(1.5, 5.0) if c in weak_items else rng.uniform(14, 32)) for c in SUPPLY_ITEMS}
        use = {c: max(0.5, it.typical_daily_use_per_100_beds * beds / 100 * rng.uniform(0.7, 1.3)) for c, it in SUPPLY_ITEMS.items()}
        occ_state = 0.0
        for s in snaps:
            occ_state = 0.6 * occ_state + rng.gauss(0, 0.03)
            pressure = 0.15 * max(-0.5, min(1.0, burden[(f.district_id, s)] - 1.0))
            occ = max(0.15, min(1.0, base_occ + pressure + occ_state))
            icu_occ = max(0.1, min(1.0, occ + rng.gauss(0.05, 0.1)))
            gen_occ = int(round(beds * occ))
            doc_p = int(round(docs * min(1.0, attend + rng.gauss(0, 0.03))))
            nur_p = int(round(nurses * min(1.0, attend + rng.gauss(0.02, 0.03))))
            db.add(HospitalStatus(
                facility_id=f.id, as_of=s,
                general_beds_total=beds, general_beds_occupied=min(beds, gen_occ),
                icu_beds_total=icu, icu_beds_occupied=min(icu, int(round(icu * icu_occ))),
                isolation_beds_total=iso, isolation_beds_occupied=min(iso, int(round(iso * max(0.05, min(1, occ - 0.15 + rng.gauss(0, 0.1)))))),
                ventilators_total=vents, ventilators_in_use=min(vents, int(round(vents * max(0.0, min(1, occ - 0.25 + rng.gauss(0, 0.1)))))),
                oxygen_cylinders_available=int(beds * (rng.uniform(0.02, 0.07) if stressed else rng.uniform(0.10, 0.30))),
                ambulances_available=rng.randint(*sp[6]),
                doctors_sanctioned=docs, doctors_present=doc_p, nurses_sanctioned=nurses, nurses_present=nur_p,
                source="simulated"))
            n_status += 1
            for code in SUPPLY_ITEMS:
                u = use[code] * (1 + 0.3 * max(0.0, burden[(f.district_id, s)] - 1.0)) * rng.uniform(0.9, 1.1)
                db.add(HospitalSupply(facility_id=f.id, as_of=s, item_code=code, stock_units=int(cover[code] * u),
                                      avg_daily_use=round(u, 1), source="simulated"))
                n_sup += 1
                cover[code] -= 7.0  # a week of consumption
                if rng.random() < (0.35 if code in weak_items else 0.55):  # restock event
                    cover[code] += rng.uniform(8, 22) if code not in weak_items else rng.uniform(2, 6)
                cover[code] = max(0.8, cover[code])
    db.flush()
    return {"status_rows": n_status, "supply_rows": n_sup, "snapshots": snaps[-1].isoformat()}
