"""Geospatial Intelligence Agent (9.4 #2): hotspots and spatiotemporal spread over district adjacency.

- Hotspot: a district at High Alert+, or at Watch+ with hot neighbours (spatial lag of risk scores).
- Spread: a district with rising case evidence puts "pressure" on adjacent districts that are not (yet)
  rising, weighted by centroid distance. Pressure >= 0.25 is reported as a predicted spread edge, and nudges
  the neighbour's 7-day forward score by at most +8 points (visible in its factor list).  It never changes
  today's score: spread is a forecast, not an observation.
- Moran's I: one global number per category saying whether high-risk districts cluster in space (>0) or not.
"""
from __future__ import annotations

import math
import time

import numpy as np

from .common import CATEGORIES, CATEGORY_LABEL, RiskSettings, level_for, trace_step
from .integration import CleanData

MAX_SPREAD_POINTS = 8.0


def km(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def morans_i(values: dict[int, float], adj: dict[int, list[int]]) -> float | None:
    ids = list(values)
    x = np.array([values[i] for i in ids], float)
    if x.std() == 0:
        return None
    z = x - x.mean()
    idx = {d: i for i, d in enumerate(ids)}
    num, w_sum = 0.0, 0.0
    for d in ids:
        for n in adj.get(d, []):
            if n in idx:
                num += z[idx[d]] * z[idx[n]]
                w_sum += 1
    return float((len(ids) / w_sum) * num / np.sum(z ** 2)) if w_sum else None


def analyse(clean: CleanData, risk: dict, clusters: list[dict], cfg: RiskSettings) -> tuple[list[dict], dict]:
    t0 = time.time()
    d = clean.districts
    name = d["name"].to_dict()
    coord = {int(i): (d.at[i, "lat"], d.at[i, "lon"]) for i in d.index}
    signals: list[dict] = []
    edges_found, bumped = 0, 0
    moran = {}
    for cat in CATEGORIES:
        scores = {did: risk[did][cat]["score"] for did in risk}
        moran[cat] = morans_i(scores, clean.adjacency)
        for did in risk:
            nb = clean.adjacency.get(did, [])
            lag = float(np.mean([scores[n] for n in nb])) if nb else 0.0
            own = risk[did][cat]
            if own["level_rank"] >= 2 or (own["level_rank"] >= 1 and lag >= cfg.high):
                signals.append({"kind": "hotspot", "category": cat, "district_id": did, "target_id": None, "strength": round(0.7 * own["score"] + 0.3 * lag, 1),
                                "detail": {"own_score": own["score"], "neighbour_mean": round(lag, 1), "level": own["level"], "neighbours": [name[n] for n in nb]}})
        # spread edges
        incoming: dict[int, list[dict]] = {}
        for s in risk:
            Es = risk[s][cat]["evidence"]
            growth = max((v.get("growth", 0.0) for v in risk[s][cat]["detail"]["diseases"].values()), default=0.0)
            if Es < 0.35 or growth <= 0.1:
                continue
            for n in clean.adjacency.get(s, []):
                En = risk[n][cat]["evidence"]
                if En >= Es - 0.15:
                    continue
                dist = km(coord[s], coord[n])
                pressure = Es * (1.0 / (1.0 + dist / 60.0)) * 1.6
                if pressure >= 0.25:
                    edge = {"from": int(s), "to": int(n), "pressure": round(min(pressure, 1.0), 2), "km": round(dist), "disease": risk[s][cat]["lead_disease"]}
                    incoming.setdefault(n, []).append(edge)
                    signals.append({"kind": "spread", "category": cat, "district_id": int(s), "target_id": int(n), "strength": edge["pressure"],
                                    "detail": {"disease": edge["disease"], "km": edge["km"], "from": name[s], "to": name[n], "eta": "1–2 weeks"}})
                    edges_found += 1
        for n, edges in incoming.items():
            top = max(edges, key=lambda e: e["pressure"])
            pts = round(min(MAX_SPREAD_POINTS, MAX_SPREAD_POINTS * top["pressure"]), 1)
            r = risk[n][cat]
            before = r["level_7d"]
            r["score_7d"] = round(r["score_7d"] + pts, 1)
            r["level_7d"] = level_for(r["score_7d"], cfg)
            r["detail"]["spread"] = [{"from": name[e["from"]], "pressure": e["pressure"], "km": e["km"]} for e in sorted(edges, key=lambda e: -e["pressure"])]
            r["detail"]["factors"].append({"group": "spread", "label": f"Spread pressure from {name[top['from']]} ({top['km']} km, {top['disease']} rising): +{pts} pts to the 7-day outlook",
                                           "points": pts})
            if r["level_7d"] != before:
                bumped += 1
    for c in clusters:
        signals.append({"kind": "cluster", "category": None, "district_id": c["districts"][0], "target_id": None, "strength": float(len(c["districts"])),
                        "detail": {"disease": c["disease"], "districts": c["names"], "district_ids": c["districts"]}})
    hs = sum(1 for s in signals if s["kind"] == "hotspot")
    step = trace_step("geospatial_intelligence", t0, f"{hs} hotspot(s), {len(clusters)} case cluster(s), {edges_found} predicted spread edge(s) ({bumped} 7-day level(s) raised); "
                      "Moran's I " + ", ".join(f"{CATEGORY_LABEL[c]} {moran[c]:.2f}" for c in CATEGORIES if moran[c] is not None), moran_i={c: (round(v, 3) if v is not None else None) for c, v in moran.items()})
    return signals, step
