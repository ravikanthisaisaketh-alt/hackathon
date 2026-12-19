"""Hospital Readiness Agent: current capacity picture (beds, ICU, staff vacancies, supply stock) per district."""
from __future__ import annotations

import time
from collections import defaultdict

from sqlalchemy.orm import Session

from ..services.hospital_view import district_rollup, facility_views, latest_status, latest_supplies
from .common import trace_step


def run(db: Session) -> tuple[dict, dict]:
    t0 = time.time()
    roll = {r["district_id"]: r for r in district_rollup(db)}
    st, sup = latest_status(db), latest_supplies(db)
    fac = facility_views(db)
    fdist = {f["id"]: f["district_id"] for f in fac}
    vac = defaultdict(lambda: {"doctors": 0, "nurses": 0})
    stock = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for fid, s in st.items():
        d = fdist.get(fid)
        if d is None:
            continue
        vac[d]["doctors"] += max(0, (s.doctors_sanctioned or 0) - (s.doctors_present or 0))
        vac[d]["nurses"] += max(0, (s.nurses_sanctioned or 0) - (s.nurses_present or 0))
    for fid, items in sup.items():
        d = fdist.get(fid)
        for x in items:
            stock[d][x.item_code][0] += x.stock_units
            stock[d][x.item_code][1] += x.avg_daily_use
    facs: dict[int, list[dict]] = defaultdict(list)
    for f in fac:
        facs[f["district_id"]].append({
            "id": f["id"], "name": f["name"], "type": f["type"], "lat": f["lat"], "lon": f["lon"],
            "beds_total": f["beds"]["total"] if f["beds"] else 0, "beds_occupied": f["beds"]["occupied"] if f["beds"] else 0,
            "icu_total": (f["icu"]["total"] or 0) if f["icu"] else 0, "icu_occupied": (f["icu"]["occupied"] or 0) if f["icu"] else 0,
            "supplies": {x.item_code: {"units": x.stock_units, "daily_use": x.avg_daily_use} for x in sup.get(f["id"], [])}})
    out = {}
    for did, r in roll.items():
        out[did] = {**r, "vacant_doctors": vac[did]["doctors"], "vacant_nurses": vac[did]["nurses"],
                    "stock": {c: {"units": v[0], "daily_use": v[1]} for c, v in stock[did].items()}, "facilities": facs.get(did, [])}
    over = [r["district"] for r in roll.values() if r["readiness_band"] == "Overstretched"]
    low = sum(1 for r in roll.values() if r["low_stock_items"])
    step = trace_step("hospital_readiness", t0, f"{sum(r['facilities'] for r in roll.values())} facilities scored; "
                      f"{len(over)} district(s) Overstretched; {low} district(s) with district-wide low stock")
    return out, step
