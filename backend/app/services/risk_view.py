"""Read-side helpers for the cached pipeline results (latest successful run)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.common import CATEGORIES, LEVELS
from ..agents.risk import rank_key
from ..models import AppConfig, District, PipelineRun, RiskScore


def latest_run(db: Session) -> PipelineRun | None:
    return db.scalar(select(PipelineRun).where(PipelineRun.status == "success").order_by(PipelineRun.id.desc()).limit(1))


def run_meta(r: PipelineRun | None) -> dict | None:
    if not r:
        return None
    return {"id": r.id, "trigger": r.trigger, "as_of_week": r.as_of_week.isoformat() if r.as_of_week else None,
            "finished_at": r.finished_at.isoformat() + "Z" if r.finished_at else None}


def scenario(db: Session) -> dict | None:
    row = db.get(AppConfig, "scenario")
    return row.value if row else None


def overall(cats: dict) -> dict:
    """District-level summary: the worst category now and in 7 days."""
    now = max(cats.values(), key=lambda r: (LEVELS.index(r["level"]), r["score"]))
    fwd = max(cats.values(), key=lambda r: (LEVELS.index(r["level_7d"]), r["score_7d"]))
    return {"level": now["level"], "score": now["score"], "category": now["category"], "level_7d": fwd["level_7d"], "score_7d": fwd["score_7d"], "category_7d": fwd["category"],
            "advisory": any(r["weather_advisory"] for r in cats.values())}


def risk_table(db: Session, run_id: int | None = None) -> dict[int, dict]:
    """{district_id: {category: row}} for the run (default latest)."""
    run_id = run_id or (latest_run(db).id if latest_run(db) else None)
    if run_id is None:
        return {}
    out: dict[int, dict] = {}
    for r in db.scalars(select(RiskScore).where(RiskScore.run_id == run_id)):
        out.setdefault(r.district_id, {})[r.category] = {
            "category": r.category, "score": r.score, "level": r.level, "score_7d": r.score_7d, "level_7d": r.level_7d, "evidence": r.evidence,
            "weather": r.weather, "data_confidence": r.data_confidence, "weather_advisory": r.weather_advisory,
            "lead_disease": r.detail.get("lead_disease"), "factors": r.detail.get("factors", []), "diseases": r.detail.get("diseases", {}),
            "projection": r.detail.get("projection"), "spread": r.detail.get("spread", []), "weather_range": r.detail.get("weather_range"),
            "uncertainty": r.detail.get("uncertainty"), "weather_model": r.detail.get("weather_model")}
    return out


def ranked(db: Session, table: dict[int, dict]) -> list[dict]:
    """Districts ranked by (level, score, then density as tie-break only)."""
    dens = {d.id: d.density for d in db.scalars(select(District))}
    names = {d.id: d.name for d in db.scalars(select(District))}
    rows = []
    for did, cats in table.items():
        o = overall(cats)
        rows.append({"district_id": did, "district": names[did], **o, "level_rank": LEVELS.index(o["level"]), "density": dens[did]})
    rows.sort(key=lambda r: rank_key(r, r["density"]))
    return rows
