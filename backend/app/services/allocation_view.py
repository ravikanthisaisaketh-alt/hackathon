"""Read-side for predictive resource allocation: gathers the latest run's risk, demand and stock into the pure allocation engine.
Nothing is written; nothing re-runs the pipeline."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import allocation as al
from ..agents import demand as dm
from ..agents import resources
from ..models import DemandForecast, District, DistrictAdjacency
from . import risk_view as rv
from .data_asof import data_as_of


def inputs(db: Session) -> tuple[list[dict], dict, object] | None:
    run = rv.latest_run(db)
    if not run:
        return None
    table = rv.risk_table(db, run.id)
    dem = {r.district_id: r.detail for r in db.scalars(select(DemandForecast).where(DemandForecast.run_id == run.id))}
    A = ((run.summary or {}).get("resource") or {}).get("assumptions") or dm.DEFAULT_ASSUMPTIONS
    adj: dict[int, list[int]] = {}
    for a, b in db.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id)):
        adj.setdefault(a, []).append(b)
    out = []
    for d in db.scalars(select(District).order_by(District.id)):
        cats = table.get(d.id)
        o = rv.overall(cats) if cats else {"level": "Normal", "score": 0.0, "level_7d": "Normal", "score_7d": 0.0}
        eff = al.LEVELS[max(al.LEVELS.index(o["level"]), al.LEVELS.index(o["level_7d"]))]
        dd = dem.get(d.id) or {}
        flagged = resources.risk_flag_scenario(eff, d.population, A, {}).get("flagged_cases", 0)
        out.append({"id": d.id, "code": d.code, "name": d.name, "lat": d.lat, "lon": d.lon, "pop": d.population, "density": d.density,
                    "level": o["level"], "score": o["score"], "level_7d": o["level_7d"], "score_7d": o["score_7d"],
                    "neighbors": adj.get(d.id, []), "gap_level": dd.get("gap_level", "none"), "flagged_cases": flagged, "medicines": dd.get("medicines", [])})
    return out, rv.run_meta(run), A


def plan(db: Session, overrides: dict | None) -> dict:
    """ValueError for invalid settings or when there is no pipeline run to build on."""
    P = al.merge_params(overrides)
    got = inputs(db)
    if not got:
        raise ValueError("No pipeline run available yet")
    districts, run, _ = got
    out = al.run(districts, overrides)
    out["run"] = run
    out["data_as_of"] = data_as_of(db)
    out["whatif"] = overrides is not None and bool(overrides)
    return out
