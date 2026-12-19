"""Assembles the stored run + live capacity for the scenario simulator. Read-only: nothing is saved, no pipeline run."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import demand as dm
from ..agents import readiness_agent
from ..agents import scenarios as sc
from ..agents.common import CATEGORIES, DISEASE_NAME, LEVELS
from ..models import DemandForecast, District, RiskScore
from . import risk_view as rv
from .data_asof import data_as_of


def _inputs(db: Session):
    run = rv.latest_run(db)
    if not run:
        raise ValueError("No pipeline run available yet")
    table = rv.risk_table(db, run.id)
    dem = {r.district_id: r.detail for r in db.scalars(select(DemandForecast).where(DemandForecast.run_id == run.id))}
    DA = dm.merge_assumptions(((run.summary or {}).get("resource") or {}).get("assumptions") or None)
    districts = []
    for d in db.scalars(select(District).order_by(District.id)):
        cats = table.get(d.id)
        if not cats or d.id not in dem:
            continue
        o = rv.overall(cats)
        recent = {dis: max(float(v.get("recent") or 0.0), 0.0) for c in cats.values() for dis, v in c["diseases"].items()}
        band = {}
        for c, r in cats.items():
            p = r.get("projection") or {}
            n = p.get("cases_next") or 0
            band[c] = {"lo": (p["cases_lo"] / n) if n and "cases_lo" in p else 0.75, "hi": (p["cases_hi"] / n) if n and "cases_hi" in p else 1.3}
        districts.append({"id": d.id, "name": d.name, "pop": d.population, "eff_level": LEVELS[max(LEVELS.index(o["level"]), LEVELS.index(o["level_7d"]))], "score": max(o["score"], o["score_7d"]),
                          "diseases": dem[d.id]["diseases"], "recent": recent, "band": band})
    return run, districts, DA


def defaults(db: Session) -> dict:
    """Catalogue of levers and presets (presets name the currently highest-risk districts)."""
    run = rv.latest_run(db)
    top = []
    if run:
        _, ds, _ = _inputs(db)
        top = sorted(ds, key=lambda d: (-LEVELS.index(d["eff_level"]), -d["score"]))[:3]
    presets = [
        {"id": "rain", "label": "Heavy rain continues for 2 more weeks", "scenario": {"name": "Heavy rain continues 2 more weeks", "horizon_weeks": 4, "rain_weeks": 2, "heat_weeks": 0, "shocks": []}},
        {"id": "heat", "label": "Heatwave lasts 2 more weeks", "scenario": {"name": "Heatwave for 2 more weeks", "horizon_weeks": 4, "rain_weeks": 0, "heat_weeks": 2, "shocks": []}},
    ]
    if top:
        presets.append({"id": "double", "label": f"Cases double in {top[0]['name']}", "scenario": {"name": f"Cases double in {top[0]['name']}", "horizon_weeks": 4, "rain_weeks": 0, "heat_weeks": 0,
                                                                                                    "shocks": [{"district_id": top[0]["id"], "category": "all", "multiplier": 2.0}]}})
    return {"interventions": sc.intervention_catalog(), "assumptions": sc.DEFAULT_ASSUMPTIONS, "max_horizon": sc.MAX_HORIZON, "max_shock": sc.MAX_SHOCK, "presets": presets,
            "strategy_presets": [
                {"name": "Vector control + early care", "interventions": [{"id": "vector_control", "coverage_pct": 100}, {"id": "early_care", "coverage_pct": 100}], "scope": {"min_level": "Watch"}},
                {"name": "Surge capacity + pre-positioned stock", "interventions": [{"id": "surge_beds", "coverage_pct": 100}, {"id": "stock_prepositioning", "coverage_pct": 100}], "scope": {"min_level": "Watch"}}],
            "levels": list(LEVELS), "categories": list(CATEGORIES), "diseases": DISEASE_NAME, "note": sc.SCENARIO_NOTE}


def simulate(db: Session, scenario: dict, strategies: list[dict], overrides: dict | None = None) -> dict:
    """ValueError for an invalid request or when there is no pipeline run to build on."""
    run, districts, DA = _inputs(db)
    scenario, strategies = sc.validate(scenario, strategies, {d["id"] for d in districts})
    ready, _ = readiness_agent.run(db)
    out = sc.run(districts, ready, DA, scenario, strategies, overrides)
    out["run"] = rv.run_meta(run)
    out["data_as_of"] = data_as_of(db)
    out["districts"] = [{"id": d["id"], "name": d["name"], "level": d["eff_level"]} for d in districts]
    return out
