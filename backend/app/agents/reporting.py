"""Reports (9.3 task 10): daily/weekly summaries, predicted-vs-actual, alert accuracy.

ACCURACY IS MEASURED HONESTLY: the backtest trains only on data up to a cutoff (default 12 weeks ago), then
walks forward week by week, producing predictions using only what was known at the time and comparing them with
what actually happened. It runs on the simulated data, so the figures show the method works end to end, not
real-world performance.
"""
from __future__ import annotations

import time
from collections import Counter
from datetime import timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    ActionBrief, ActionEvent, Alert, Anomaly, AppConfig, DemandForecast, District, PipelineRun, Report, SpatialSignal, utcnow,
)
from ..services import risk_view as rv
from ..services.data_asof import data_as_of
from . import integration
from .common import CATEGORIES, CATEGORY_LABEL, DISEASE_NAME, DISEASES_BY_CAT, LEVELS, detection_settings, level_for, risk_settings, sat
from .forecast import FEATURES, ForecastService
from .risk import evidence, score_formula
from .weather_agent import _temp_suit

SURGE_RATIO, SURGE_MIN_CASES = 1.4, 15


def _wx_index(cat: str, r) -> float:
    g = lambda k: 0.0 if pd.isna(r[k]) else float(r[k])
    if cat == "vector_borne":
        t = _temp_suit(g("tmean_w0") or 28.0)
        return min(1.0, sat(g("rain_lag25") / 50.0) * t + 0.25 * sat(g("rain_next") / 60.0) * t)
    if cat == "waterborne":
        return min(1.0, sat(max(g("rain_w0"), g("rain_next")) / 120.0))
    return min(1.0, min(g("heat_days_w0") + g("heat_days_next"), 5) / 5 * 0.6 + max(0.0, min(1.0, (g("tmax_next") - 38) / 6)) * 0.4)


def backtest(db: Session, weeks: int = 12, return_df: bool = False):
    t0 = time.time()
    clean, _ = integration.build(db)
    cfg, det = risk_settings(db), detection_settings(db)
    svc = ForecastService(clean, cutoff_weeks=weeks)
    svc.get()
    pops = clean.districts["population"]
    wk = pd.DatetimeIndex(clean.weeks)
    recs = []
    for cat in CATEGORIES:
        F, model = svc.features[cat], svc.models[cat]
        ev = F[(F["week"] > svc.asof) & (F["week"] <= wk[-2])].dropna(subset=["y"])
        ev = ev[ev["r0"].notna()].copy()
        ev["pred"] = np.expm1(model.predict(ev[FEATURES]))
        catcnt = {}
        for did in clean.districts.index:
            parts = [(clean.rate[(did, d)] * pops[did] / 1e5) for d in DISEASES_BY_CAT[cat] if (did, d) in clean.rate]
            catcnt[did] = pd.concat(parts, axis=1).sum(axis=1, min_count=len(parts)).round()
        for _, r in ev.iterrows():
            did, t = int(r["district_id"]), r["week"]
            c = catcnt[did]
            hist = c.loc[:t]
            act = c.get(t + pd.Timedelta(days=7))
            act2 = c.get(t + pd.Timedelta(days=14))
            base = hist.dropna().tail(8)
            if act is None or pd.isna(act) or len(base) < 4:
                continue
            pred_cases = float(r["pred"] * pops[did] / 1e5)
            e_now = evidence(hist, cfg, det)["E"]
            e_fwd = min(evidence(hist, cfg, det, extra=pred_cases)["E"], e_now + cfg.projection_cap)
            W = _wx_index(cat, r)
            s7 = score_formula(e_fwd, W, cfg)
            best_next = max(float(act), float(act2) if act2 is not None and not pd.isna(act2) else 0.0)
            surge = best_next >= SURGE_RATIO * float(base.median()) and best_next >= SURGE_MIN_CASES
            recs.append({"cat": cat, "did": did, "week": t, "pred_cases": pred_cases, "act_cases": float(act), "last_cases": float(hist.dropna().iloc[-1]) if hist.notna().any() else 0.0,
                         "s7": s7, "level7": level_for(s7, cfg), "surge": bool(surge)})
    df = pd.DataFrame(recs)

    def conf(mask):
        tp = int((mask & df.surge).sum()); fp = int((mask & ~df.surge).sum()); fn = int((~mask & df.surge).sum()); tn = int((~mask & ~df.surge).sum())
        prec = tp / (tp + fp) if tp + fp else None
        rec = tp / (tp + fn) if tp + fn else None
        return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": round(prec, 3) if prec is not None else None, "recall": round(rec, 3) if rec is not None else None,
                "false_alarm_rate": round(fp / (fp + tn), 3) if fp + tn else None}
    out = {"generated_at": utcnow().isoformat() + "Z", "method": f"Model trained only on data up to {svc.asof.date()}; evaluated week-by-week on the following {weeks} weeks (simulated data).",
           "train_cutoff": svc.asof.date().isoformat(), "eval_weeks": weeks, "n_evaluations": int(len(df)), "surge_definition": f"next 1-2 weeks reach >= {SURGE_RATIO}x the prior 8-week median and >= {SURGE_MIN_CASES} cases",
           "base_rate": round(float(df.surge.mean()), 3) if len(df) else None, "categories": {}, "series": {}}
    for cat in CATEGORIES:
        d = df[df.cat == cat]
        if d.empty:
            continue
        mae_m, mae_p = float((d.pred_cases - d.act_cases).abs().mean()), float((d.last_cases - d.act_cases).abs().mean())
        denom = max(float(d.act_cases.sum()), 1.0)
        out["categories"][cat] = {"mae_model": round(mae_m, 2), "mae_persistence": round(mae_p, 2), "improvement_pct": round(100 * (1 - mae_m / mae_p), 1) if mae_p else None,
                                  "total_pct_error": round(100 * abs(d.pred_cases.sum() - d.act_cases.sum()) / denom, 1),
                                  "alert_watch_plus": conf(d.level7.isin(["Watch", "High Alert", "Critical"])), "alert_high_plus": conf(d.level7.isin(["High Alert", "Critical"])),
                                  "base_rate": round(float(d.surge.mean()), 3)}
        g = d.groupby("week")[["pred_cases", "act_cases"]].sum().reset_index()
        out["series"][cat] = [{"week": (r.week + pd.Timedelta(days=7)).date().isoformat(), "predicted": round(r.pred_cases), "actual": round(r.act_cases)} for r in g.itertuples()]
    out["overall"] = {"alert_watch_plus": conf(df.level7.isin(["Watch", "High Alert", "Critical"])), "alert_high_plus": conf(df.level7.isin(["High Alert", "Critical"]))} if len(df) else {}
    out["seconds"] = round(time.time() - t0, 1)
    return (out, df) if return_df else out


def get_backtest(db: Session, refresh: bool = False) -> dict | None:
    row = db.get(AppConfig, "backtest")
    if row and not refresh:
        return row.value
    val, df = backtest(db, return_df=True)
    _store(db, "backtest", val)
    # the per-week records behind the aggregates feed the per-district feedback page (agents/feedback.py)
    recs = [{"cat": r.cat, "did": int(r.did), "week": r.week.date().isoformat(), "pred_cases": round(r.pred_cases, 2), "act_cases": r.act_cases, "last_cases": r.last_cases,
             "score_7d": round(r.s7, 1), "level_7d": r.level7, "surge": bool(r.surge)} for r in df.itertuples()]
    _store(db, "backtest_records", {"generated_at": val["generated_at"], "train_cutoff": val["train_cutoff"], "eval_weeks": val["eval_weeks"], "surge_definition": val["surge_definition"],
                                    "method": val["method"], "records": recs})
    db.flush()
    return val


def _store(db: Session, key: str, val: dict) -> None:
    row = db.get(AppConfig, key)
    if row:
        row.value = val
    else:
        db.add(AppConfig(key=key, value=val))


# ------------------------------------------------------------------------------------------------------
def _content(db: Session, run_id: int, kind: str) -> dict:
    run = db.get(PipelineRun, run_id)
    names = {d.id: d.name for d in db.scalars(select(District))}
    table = rv.risk_table(db, run_id)
    ranking = rv.ranked(db, table)
    counts = Counter(r["level"] for r in ranking)
    counts7 = Counter(r["level_7d"] for r in ranking)
    top = []
    for r in ranking[:8]:
        c = max(table[r["district_id"]].values(), key=lambda x: x["score"])
        top.append({"district": r["district"], "level": r["level"], "score": r["score"], "level_7d": r["level_7d"], "score_7d": r["score_7d"], "category": CATEGORY_LABEL[r["category"]],
                    "why": [f["label"] for f in c["factors"][:3]]})
    since = utcnow() - timedelta(days=7 if kind == "weekly" else 1)
    alerts = db.scalars(select(Alert).where(Alert.status.in_(["open", "acknowledged", "assigned", "under_review"]))).all()
    opened = db.scalars(select(Alert).where(Alert.opened_at >= since)).all()
    resolved = db.scalars(select(Alert).where(Alert.resolved_at >= since)).all()
    briefs = db.scalars(select(ActionBrief).where(ActionBrief.status != "superseded")).all()
    bc = Counter(b.status for b in briefs)
    decided = db.scalars(select(ActionEvent).where(ActionEvent.brief_id.is_not(None), ActionEvent.at >= since, ActionEvent.event.in_(["approved", "rejected", "modified", "executed"]))).all()
    last_week = db.scalar(select(Anomaly.week_start).where(Anomaly.run_id == run_id).order_by(Anomaly.week_start.desc()).limit(1))
    anoms = db.scalars(select(Anomaly).where(Anomaly.run_id == run_id, Anomaly.week_start == last_week)).all() if last_week else []
    ak = Counter(a.kind for a in anoms)
    dem = db.scalars(select(DemandForecast).where(DemandForecast.run_id == run_id)).all()
    shortfalls = [{"district": names[d.district_id], "gap": d.gap_level, "beds_gap": d.detail["beds"]["gap"], "projected_occupancy_pct": d.detail["beds"]["projected_occupancy_pct"],
                   "short_items": [m["name"] for m in d.detail["medicines"] if m["status"] == "shortfall" and m["surge_units_7d"] > 0]} for d in dem if d.gap_level != "none"]
    spread = [{"from": s.detail["from"], "to": s.detail["to"], "category": CATEGORY_LABEL[s.category], "pressure": s.strength} for s in
              db.scalars(select(SpatialSignal).where(SpatialSignal.run_id == run_id, SpatialSignal.kind == "spread").order_by(SpatialSignal.strength.desc()).limit(6))]
    quality = (run.summary or {}).get("quality", {})
    content = {
        "data_as_of": data_as_of(db), "kind": kind, "run_id": run_id, "as_of_week": run.as_of_week.isoformat() if run.as_of_week else None, "generated_at": utcnow().isoformat() + "Z",
        "scenario": rv.scenario(db),
        "headline": f"{counts.get('Critical', 0)} Critical Alert, {counts.get('High Alert', 0)} High Alert, {counts.get('Watch', 0)} Moderate Alert districts; "
                    f"7-day outlook: {counts7.get('Critical', 0)} Critical Alert, {counts7.get('High Alert', 0)} High Alert.",
        "levels_now": {l: counts.get(l, 0) for l in LEVELS}, "levels_7d": {l: counts7.get(l, 0) for l in LEVELS},
        "top_districts": top, "ranking": [{"district": r["district"], "level": r["level"], "score": r["score"], "level_7d": r["level_7d"], "score_7d": r["score_7d"],
                                           "category": CATEGORY_LABEL[r["category"]], "advisory": r["advisory"]} for r in ranking],
        "alerts": {"open": len(alerts), "under_review": sum(a.status == "under_review" for a in alerts), "escalated": sum(a.escalated for a in alerts),
                   "opened_in_period": len(opened), "resolved_in_period": len(resolved),
                   "list": [{"district": names[a.district_id], "category": CATEGORY_LABEL[a.category], "level": a.level, "status": a.status, "escalated": a.escalated, "headline": a.headline} for a in sorted(alerts, key=lambda x: -LEVELS.index(x.level))[:10]]},
        "briefs": {"by_status": dict(bc), "pending_approval": [{"district": names[b.district_id], "title": b.title, "priority": b.priority} for b in briefs if b.status == "proposed"][:10],
                   "decisions_in_period": len(decided)},
        "data_quality": {"mean_completeness_8w": quality.get("mean_completeness_8w"), "missing_latest_report": quality.get("latest_week_missing_districts", []),
                         "anomalies_latest_week": dict(ak), "notable": [a.explanation for a in anoms if a.kind in ("real_spike", "backlog_artifact", "unconfirmed_spike")][:8]},
        "demand": {"districts_with_gap": shortfalls}, "spread": spread,
        "model": (run.summary or {}).get("model_card"), "pipeline_trace": [{"agent": s["agent"], "summary": s["summary"]} for s in run.steps],
    }
    if kind == "weekly":
        content["accuracy"] = get_backtest(db)
        prev = db.scalar(select(PipelineRun).where(PipelineRun.status == "success", PipelineRun.finished_at <= utcnow() - timedelta(days=6)).order_by(PipelineRun.id.desc()).limit(1))
        if prev:
            pt = rv.risk_table(db, prev.id)
            pr = {r["district_id"]: r["level"] for r in rv.ranked(db, pt)}
            content["week_over_week"] = [{"district": r["district"], "was": pr[r["district_id"]], "now": r["level"]} for r in ranking if r["district_id"] in pr and pr[r["district_id"]] != r["level"]][:15]
    return content


def generate_daily(db: Session, run_id: int) -> Report:
    run = db.get(PipelineRun, run_id)
    label = f"{utcnow().date().isoformat()}"
    c = _content(db, run_id, "daily")
    rep = db.scalar(select(Report).where(Report.kind == "daily", Report.period_label == label))
    title = f"Daily early-warning summary — {label}"
    if rep:
        rep.content, rep.run_id, rep.title = c, run_id, title
    else:
        rep = Report(kind="daily", period_label=label, run_id=run_id, title=title, content=c)
        db.add(rep)
    db.flush()
    return rep


def generate_weekly(db: Session, run_id: int) -> Report:
    d = utcnow().date()
    label = f"Week of {(d - timedelta(days=d.weekday())).isoformat()}"
    c = _content(db, run_id, "weekly")
    rep = db.scalar(select(Report).where(Report.kind == "weekly", Report.period_label == label))
    title = f"Weekly early-warning report — {label}"
    if rep:
        rep.content, rep.run_id, rep.title = c, run_id, title
    else:
        rep = Report(kind="weekly", period_label=label, run_id=run_id, title=title, content=c)
        db.add(rep)
    db.flush()
    return rep
