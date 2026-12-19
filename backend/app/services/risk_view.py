"""Read-side helpers for the cached pipeline results (latest successful run)."""
from __future__ import annotations

from datetime import date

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
    """District-level summary: the HIGHEST category level now and in 7 days (never an average of different diseases).
    If that highest level is Normal but some category lacks data to confirm it, the district is reported as having insufficient data, not as all-clear."""
    now = max(cats.values(), key=lambda r: (LEVELS.index(r["level"]), r["score"]))
    fwd = max(cats.values(), key=lambda r: (LEVELS.index(r["level_7d"]), r["score_7d"]))
    gaps = [r["category"] for r in cats.values() if r.get("data_status") == "insufficient"]
    allclear = now["level"] == "Normal" and fwd["level_7d"] == "Normal"
    return {"level": now["level"], "score": now["score"], "category": now["category"], "level_7d": fwd["level_7d"], "score_7d": fwd["score_7d"], "category_7d": fwd["category"],
            "advisory": any(r["weather_advisory"] for r in cats.values()), "data_status": "insufficient" if (allclear and gaps) else "ok", "insufficient_categories": gaps}


def data_status(detail: dict, level: str, level_7d: str, as_of: date | None) -> tuple[str, str | None]:
    """Is there enough reported data behind this category's level?  Missing reports are never read as zero cases.
    insufficient: a Normal level that cannot be confirmed (latest report missing, or too little history);  limited: a raised level built on partial data."""
    dis = (detail or {}).get("diseases", {})
    reasons = []
    if any(v.get("note") == "insufficient history" for v in dis.values()):
        reasons.append("not enough weekly history to judge")
    if as_of is not None:
        late = [d for d, v in dis.items() if v.get("last_reported_week") and v["last_reported_week"] < as_of.isoformat()]
        if late:
            reasons.append("no case report yet for the latest week (last report: week of " + min(dis[d]["last_reported_week"] for d in late) + ")")
    if not reasons:
        return "ok", None
    return ("insufficient" if level == "Normal" and level_7d == "Normal" else "limited"), "; ".join(reasons)


def risk_table(db: Session, run_id: int | None = None) -> dict[int, dict]:
    """{district_id: {category: row}} for the run (default latest)."""
    run_id = run_id or (latest_run(db).id if latest_run(db) else None)
    if run_id is None:
        return {}
    out: dict[int, dict] = {}
    run = db.get(PipelineRun, run_id)
    as_of = run.as_of_week if run else None
    for r in db.scalars(select(RiskScore).where(RiskScore.run_id == run_id)):
        ds, dn = data_status(r.detail, r.level, r.level_7d, as_of)
        out.setdefault(r.district_id, {})[r.category] = {"data_status": ds, "data_note": dn,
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
