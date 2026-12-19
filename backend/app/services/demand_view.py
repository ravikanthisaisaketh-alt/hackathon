"""Read-side + what-if for hospital resource forecasting. The what-if recomputes from the STORED case forecasts and live
capacity with changed assumptions — no pipeline run, no writes — so officers can explore adjustable assumptions instantly."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import demand as dm
from ..agents import readiness_agent, resources
from ..agents.common import LEVELS
from ..models import DemandForecast, District, DistrictAdjacency
from . import risk_view as rv
from .data_asof import data_as_of


def _shape(did: int, name: str, d: dict) -> dict:
    return {"district_id": did, "district": name, "gap_level": d["gap_level"], "basis": d.get("basis"), "method": d.get("method"), "beds": d["beds"], "icu": d["icu"], "staff": d["staff"],
            "medicines": [m for m in d["medicines"] if m["status"] != "ok" or m["surge_units_7d"] > 0], "scenario": d.get("scenario"),
            "base_case_forecast": d.get("base_case_forecast"), "facilities": d.get("facilities", []), "explanation": d.get("explanation"), "unresolved": d.get("unresolved", [])}


def persisted(db: Session) -> dict:
    run = rv.latest_run(db)
    if not run:
        return {"run": None, "districts": [], "transfers": [], "assumptions": [], "assumptions_used": None, "data_as_of": data_as_of(db)}
    names = {x.id: x.name for x in db.scalars(select(District))}
    rows = db.scalars(select(DemandForecast).where(DemandForecast.run_id == run.id)).all()
    res = (run.summary or {}).get("resource") or {}
    A = res.get("assumptions") or dm.DEFAULT_ASSUMPTIONS
    return {"data_as_of": data_as_of(db), "run": rv.run_meta(run), "whatif": False, "method": res.get("method", "cases"), "assumptions": rows[0].detail["assumptions"] if rows else [],
            "assumptions_used": A, "target_week": rows[0].detail["target_week"] if rows else None,
            "transfers": res.get("transfers", []), "districts": (ds := [_shape(r.district_id, names[r.district_id], r.detail) for r in rows]), "unresolved_total": sum(len(x["unresolved"]) for x in ds)}


def simulate(db: Session, overrides: dict) -> dict:
    """Raises ValueError for invalid assumptions or when there is no pipeline run to build on."""
    A = dm.merge_assumptions(overrides)
    run = rv.latest_run(db)
    if not run:
        raise ValueError("No pipeline run available yet")
    names = {x.id: x.name for x in db.scalars(select(District))}
    pops = {x.id: x.population for x in db.scalars(select(District))}
    stored = {r.district_id: r.detail for r in db.scalars(select(DemandForecast).where(DemandForecast.run_id == run.id))}
    tw = next(iter(stored.values()))["target_week"] if stored else None
    ready, _ = readiness_agent.run(db)                       # live capacity
    base = {did: dm.district_demand(d["diseases"], ready.get(did, {}), A, tw) for did, d in stored.items()}
    table = rv.risk_table(db, run.id)
    levels = {did: LEVELS[max(max(LEVELS.index(r["level"]) for r in c.values()), max(LEVELS.index(r["level_7d"]) for r in c.values()))] for did, c in table.items()}
    adj: dict[int, list[int]] = {i: [] for i in names}
    for a, b in db.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id)):
        adj[a].append(b)
    out, transfers = resources.extend(base, levels, ready, adj, names, pops, A, tw)
    return {"data_as_of": data_as_of(db), "run": rv.run_meta(run), "whatif": True, "method": A["method"], "assumptions": next(iter(out.values()))["assumptions"] if out else [], "assumptions_used": A,
            "target_week": tw, "transfers": transfers, "districts": (ds := [_shape(did, names[did], d) for did, d in out.items()]), "unresolved_total": sum(len(x["unresolved"]) for x in ds)}
