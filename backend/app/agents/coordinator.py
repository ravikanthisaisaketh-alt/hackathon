"""Coordinator: runs the agent pipeline (LangGraph) in the background and caches results for fast reads.

    integrate -> [weather | surveillance | readiness] (parallel) -> [risk | demand] (parallel)
              -> geospatial (after risk) -> cross-check (after geospatial + demand) -> actions -> persist

The dashboard NEVER triggers this on a page load: it reads the latest successful run from the database.
Triggers: APScheduler (daily + after weather refresh), or an authorised user via the API.
"""
from __future__ import annotations

import logging
import operator
import threading
import time
from datetime import timedelta
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    ActionBrief, AppConfig, ActionEvent, Alert, Anomaly, DemandForecast, PipelineRun, RiskScore, SpatialSignal, User, utcnow,
)
from . import actions, crosscheck, demand, geospatial, integration, readiness_agent, resources, risk, surveillance, weather_agent
from .common import CATEGORY_LABEL, LEVELS, detection_settings, risk_settings, trace_step
from .forecast import ForecastService

log = logging.getLogger(__name__)
_RUN_LOCK = threading.Lock()


class PState(TypedDict, total=False):
    run_id: int
    allow_network: bool
    clean: Any
    weather: dict
    anoms: list
    clusters: list
    latest: dict
    ready: dict
    fsvc: Any
    risk: dict
    demand: dict
    assump: dict
    transfers: list
    spatial: list
    crosscheck: dict
    briefs: list
    trace: Annotated[list, operator.add]


def build_graph(sf=SessionLocal):
    def n_integrate(s: PState):
        with sf() as db:
            clean, step = integration.build(db)
        return {"clean": clean, "trace": [step], "fsvc": ForecastService(clean)}

    def n_weather(s: PState):
        with sf() as db:
            wx, step = weather_agent.analyse(db, s["clean"], s.get("allow_network", True))
            db.commit()
        return {"weather": wx, "trace": [step]}

    def n_surv(s: PState):
        with sf() as db:
            det = detection_settings(db)
        rows, clusters, latest, step = surveillance.detect(s["clean"], det)
        return {"anoms": rows, "clusters": clusters, "latest": latest, "trace": [step]}

    def n_ready(s: PState):
        with sf() as db:
            ready, step = readiness_agent.run(db)
        return {"ready": ready, "trace": [step]}

    def n_risk(s: PState):
        with sf() as db:
            cfg, det = risk_settings(db), detection_settings(db)
        out, step = risk.assess(s["clean"], s["weather"], s["latest"], s["fsvc"], cfg, det)
        card = s["fsvc"].get()
        return {"risk": out, "trace": [card["step"], step]}

    def n_demand(s: PState):
        with sf() as db:
            det = detection_settings(db)
            A = demand.load_assumptions(db)           # adjustable admission-rate etc. assumptions
        out, step = demand.run(s["clean"], s["fsvc"], s["ready"], det, A)
        return {"demand": out, "assump": A, "trace": [step]}

    def n_resources(s: PState):
        """Extension of demand forecasting: risk-flag scenario, facility-level projection, redistribution recommendations."""
        rk = s["risk"]
        levels = {d: LEVELS[max(max(r["level_rank"] for r in c.values()), max(LEVELS.index(r["level_7d"]) for r in c.values()))] for d, c in rk.items()}
        out, transfers, step = resources.run(s["demand"], levels, s["ready"], s["clean"], s["assump"])
        return {"demand": out, "transfers": transfers, "trace": [step]}

    def n_geo(s: PState):
        with sf() as db:
            cfg = risk_settings(db)
        sig, step = geospatial.analyse(s["clean"], s["risk"], s["clusters"], cfg)
        return {"spatial": sig, "trace": [step]}

    def n_cross(s: PState):
        out, step = crosscheck.run(s["clean"], s["risk"], s["weather"], s["demand"])
        return {"crosscheck": out, "trace": [step]}

    def n_actions(s: PState):
        briefs, step = actions.generate(s["clean"], s["risk"], s["demand"], s["weather"], s["spatial"], s["crosscheck"])
        return {"briefs": briefs, "trace": [step]}

    def n_coord(s: PState):
        t0 = time.time()
        with sf() as db:
            summary = persist(db, s)
            db.commit()
        step = trace_step("coordinator", t0, f"Wrote results to the database: {summary['counts']}; alerts {summary['alerts']}; briefs {summary['briefs']}")
        return {"trace": [step]}

    g = StateGraph(PState)
    for name, fn in [("integrate", n_integrate), ("weather", n_weather), ("surveillance", n_surv), ("readiness", n_ready), ("risk", n_risk),
                     ("demand", n_demand), ("resources", n_resources), ("geospatial", n_geo), ("crosscheck", n_cross), ("actions", n_actions), ("coordinator", n_coord)]:
        g.add_node(name, fn)
    g.add_edge(START, "integrate")
    for n in ("weather", "surveillance", "readiness"):
        g.add_edge("integrate", n)
    g.add_edge(["weather", "surveillance", "readiness"], "risk")
    g.add_edge(["weather", "surveillance", "readiness"], "demand")
    g.add_edge("risk", "geospatial")
    g.add_edge(["risk", "demand"], "resources")
    g.add_edge(["geospatial", "resources"], "crosscheck")
    g.add_edge("crosscheck", "actions")
    g.add_edge("actions", "coordinator")
    g.add_edge("coordinator", END)
    return g.compile()


# ------------------------------------------------------------------------------------------------------
# persistence + alert/brief lifecycle
# ------------------------------------------------------------------------------------------------------
def _event(db: Session, event: str, brief_id=None, alert_id=None, user_id=None, note=None, data=None):
    db.add(ActionEvent(brief_id=brief_id, alert_id=alert_id, event=event, user_id=user_id, note=note, data=data))


def persist(db: Session, s: PState) -> dict:
    run = db.get(PipelineRun, s["run_id"])
    clean = s["clean"]
    name = clean.districts["name"].to_dict()
    rk = s["risk"]
    for did, cats in rk.items():
        for cat, r in cats.items():
            db.add(RiskScore(run_id=run.id, district_id=did, category=cat, score=r["score"], level=r["level"], score_7d=r["score_7d"], level_7d=r["level_7d"],
                             evidence=r["evidence"], weather=r["weather"], data_confidence=r["data_confidence"], weather_advisory=r["weather_advisory"],
                             detail={**r["detail"], "lead_disease": r["lead_disease"], "evidence_7d": r["evidence_7d"], "weather_range": r["weather_range"]}))
    for a in s["anoms"]:
        db.add(Anomaly(run_id=run.id, district_id=a["district_id"], disease_code=a["disease"], week_start=a["week_start"], kind=a["kind"], z_score=a["z"],
                       observed=a["observed"], expected=a["expected"], confidence=a["confidence"], explanation=a["explanation"]))
    for sig in s["spatial"]:
        db.add(SpatialSignal(run_id=run.id, kind=sig["kind"], category=sig["category"], district_id=sig["district_id"], target_id=sig["target_id"],
                             strength=sig["strength"], detail=sig["detail"]))
    for did, dm in s["demand"].items():
        db.add(DemandForecast(run_id=run.id, district_id=did, detail=dm, gap_level=dm["gap_level"]))
    wa = db.get(AppConfig, "weather_analysis")
    payload = {"run_id": run.id, "districts": {str(k): v for k, v in s["weather"].items()}}
    if wa:
        wa.value = payload
    else:
        db.add(AppConfig(key="weather_analysis", value=payload))
    db.flush()

    brief_counts = _sync_briefs(db, run, s["briefs"], name)
    alert_counts = _sync_alerts(db, run, s, name)
    process_escalations(db)
    run.summary = {"counts": {"risk": sum(len(v) for v in rk.values()), "anomalies": len(s["anoms"]), "signals": len(s["spatial"]), "demand": len(s["demand"])},
                   "briefs": brief_counts, "alerts": alert_counts, "quality": clean.quality, "model_card": s["fsvc"].get()["card"], "resource": {"method": s["assump"]["method"], "assumptions": s["assump"], "transfers": s.get("transfers", [])},
                   "moran_i": next((t.get("moran_i") for t in s["trace"] if t["agent"] == "geospatial_intelligence"), None),
                   "levels": {l: sum(1 for v in rk.values() for r in v.values() if r["level"] == l) for l in LEVELS}}
    from . import feedback
    mv = feedback.register_version(db, run, s["fsvc"].get()["card"], clean.as_of_week.date())
    run.summary = {**run.summary, "model_version": {"id": mv.id, "label": mv.label}}      # which model made these predictions (9.4 #10)
    db.flush()
    return {"counts": run.summary["counts"], "alerts": alert_counts, "briefs": brief_counts}


def _sync_briefs(db: Session, run: PipelineRun, new: list[dict], name: dict) -> dict:
    counts = {"created": 0, "refreshed": 0, "superseded": 0, "kept": 0}
    wanted = set()
    now = utcnow()
    for b in new:
        key = (b["district_id"], b["category"])
        wanted.add(key)
        ex = db.scalar(select(ActionBrief).where(ActionBrief.district_id == key[0], ActionBrief.category == key[1],
                                                 ActionBrief.status != "superseded").order_by(ActionBrief.id.desc()).limit(1))
        fields = dict(run_id=run.id, priority=b["priority"], level=b["level"], title=b["title"], summary=b["summary"], items=b["items"], rationale=b["rationale"])
        if ex is None:
            nb = ActionBrief(district_id=key[0], category=key[1], **fields)
            db.add(nb); db.flush()
            _event(db, "created", brief_id=nb.id, note="Drafted by the system from the latest analysis")
            counts["created"] += 1
        elif ex.status == "proposed":
            for k, v in fields.items():
                setattr(ex, k, v)
            counts["refreshed"] += 1
        else:
            escalated = LEVELS.index(b["level"]) > LEVELS.index(ex.level)
            stale = ex.decided_at is not None and now - ex.decided_at >= timedelta(days=7)
            if escalated or stale:
                if ex.status in ("approved", "modified"):
                    ex.status = "superseded"
                    _event(db, "superseded", brief_id=ex.id, note="Replaced by a newer brief" + (" (risk escalated)" if escalated else ""))
                    counts["superseded"] += 1
                nb = ActionBrief(district_id=key[0], category=key[1], **fields)
                db.add(nb); db.flush()
                _event(db, "created", brief_id=nb.id, note="Re-drafted: risk escalated" if escalated else "Re-drafted: previous decision older than 7 days")
                counts["created"] += 1
            else:
                counts["kept"] += 1
    for ex in db.scalars(select(ActionBrief).where(ActionBrief.status == "proposed")):
        if (ex.district_id, ex.category) not in wanted:
            ex.status = "superseded"
            _event(db, "superseded", brief_id=ex.id, note="Risk fell below the action threshold")
            counts["superseded"] += 1
    return counts


def _sync_alerts(db: Session, run: PipelineRun, s: PState, name: dict) -> dict:
    counts = {"opened": 0, "held": 0, "updated": 0, "auto_resolved": 0}
    seen = set()
    for (did, cat), cc in s["crosscheck"].items():
        seen.add((did, cat))
        r = s["risk"][did][cat]
        rank = max(r["level_rank"], LEVELS.index(r["level_7d"]))
        level = LEVELS[rank]
        now_cases = sum(max(v.get("recent", 0), 0) for v in r["detail"]["diseases"].values())
        headline = (f"{CATEGORY_LABEL[cat]} risk {level} in {name[did]} — {now_cases:.0f} cases/wk now, ~{r['detail']['projection']['cases_next']:.0f} projected next week"
                    if r["detail"].get("projection") else f"{CATEGORY_LABEL[cat]} risk {level} in {name[did]}")
        brief = db.scalar(select(ActionBrief).where(ActionBrief.district_id == did, ActionBrief.category == cat, ActionBrief.status != "superseded").order_by(ActionBrief.id.desc()).limit(1))
        ex = db.scalar(select(Alert).where(Alert.district_id == did, Alert.category == cat, Alert.status.in_(["under_review", "open", "acknowledged", "assigned"])).order_by(Alert.id.desc()).limit(1))
        hours = 6 if level == "Critical" else 24
        if ex is None:
            a = Alert(district_id=did, category=cat, level=level, status="open" if cc["issued"] else "under_review", headline=headline, crosscheck=cc,
                      brief_id=brief.id if brief else None, opened_run_id=run.id, escalate_at=utcnow() + timedelta(hours=hours) if cc["issued"] else None)
            db.add(a); db.flush()
            _event(db, "issued" if cc["issued"] else "held_for_review", alert_id=a.id, note="; ".join(cc["hold_reasons"])[:500] if not cc["issued"] else f"{cc['agrees']}/3 verifiers agree",
                   data={"level": level})
            counts["opened" if cc["issued"] else "held"] += 1
        else:
            changed = ex.level != level
            ex.level, ex.headline, ex.crosscheck = level, headline, cc
            if brief:
                ex.brief_id = brief.id
            if ex.status == "under_review" and cc["issued"]:
                ex.status, ex.escalate_at = "open", utcnow() + timedelta(hours=hours)
                _event(db, "issued", alert_id=ex.id, note="Cross-check now passes")
            elif ex.status == "open" and not cc["issued"]:
                ex.status, ex.escalate_at = "under_review", None
                _event(db, "held_for_review", alert_id=ex.id, note="; ".join(cc["hold_reasons"])[:500])
            if changed:
                _event(db, "level_changed", alert_id=ex.id, note=f"Now {level}")
            counts["updated"] += 1
    for ex in db.scalars(select(Alert).where(Alert.status.in_(["under_review", "open"]))):
        if (ex.district_id, ex.category) not in seen:
            ex.status, ex.resolved_at = "resolved", utcnow()
            _event(db, "auto_resolved", alert_id=ex.id, note="Risk fell below High Alert in the latest run")
            counts["auto_resolved"] += 1
    return counts


def process_escalations(db: Session) -> int:
    """Escalate unacknowledged alerts past their deadline (6 h Critical, 24 h High Alert)."""
    n = 0
    for a in db.scalars(select(Alert).where(Alert.status == "open", Alert.escalated.is_(False), Alert.escalate_at.is_not(None), Alert.escalate_at <= utcnow())):
        a.escalated = True
        _event(db, "escalated", alert_id=a.id, note=f"Not acknowledged within the {'6' if a.level == 'Critical' else '24'} h window — escalated to State/Admin")
        n += 1
    return n


# ------------------------------------------------------------------------------------------------------
def latest_run_id(db: Session) -> int | None:
    return db.scalar(select(PipelineRun.id).where(PipelineRun.status == "success").order_by(PipelineRun.id.desc()).limit(1))


def run_pipeline(trigger: str = "manual", user_id: int | None = None, allow_network: bool = True, sf=SessionLocal, with_reports: bool = True) -> int:
    """Run the whole pipeline synchronously; returns the run id. Only one run at a time."""
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("A pipeline run is already in progress")
    try:
        with sf() as db:
            run = PipelineRun(trigger=trigger, status="running", user_id=user_id)
            db.add(run); db.commit()
            rid = run.id
        try:
            graph = build_graph(sf)
            final = graph.invoke({"run_id": rid, "allow_network": allow_network, "trace": []})
        except Exception as e:  # noqa: BLE001
            log.exception("pipeline failed")
            with sf() as db:
                r = db.get(PipelineRun, rid)
                r.status, r.error, r.finished_at = "failed", f"{type(e).__name__}: {e}"[:1000], utcnow()
                db.commit()
            raise
        with sf() as db:
            r = db.get(PipelineRun, rid)
            r.steps = sorted(final["trace"], key=lambda t: t["t"])
            for st in r.steps:
                st.pop("t", None)
            r.as_of_week = final["clean"].as_of_week.date()
            r.status, r.finished_at = "success", utcnow()
            db.commit()
        if with_reports:
            try:
                from . import reporting
                with sf() as db:
                    reporting.generate_daily(db, rid)
                    if utcnow().weekday() == 0:
                        reporting.generate_weekly(db, rid)
                    db.commit()
            except Exception:  # noqa: BLE001 - a report failure must not invalidate risk results
                log.exception("report generation failed")
        return rid
    finally:
        _RUN_LOCK.release()


def run_in_background(trigger: str, user_id: int | None = None) -> bool:
    if _RUN_LOCK.locked():
        return False
    threading.Thread(target=lambda: _safe(trigger, user_id), daemon=True).start()
    return True


def _safe(trigger, user_id):
    try:
        run_pipeline(trigger, user_id)
    except Exception:  # noqa: BLE001
        pass
