"""Prediction accuracy and model feedback (9.4 #10).

Two sources of evaluation, always labelled apart:

  LIVE      Every pipeline run stores its 7-day risk prediction (level + projected cases) per district x category. Once the
            case data for the predicted week has been loaded, the stored prediction is compared with what actually happened.
            Predictions whose week has not been reported yet are shown as "pending", never guessed at.
  BACKTEST  A leak-free walk-forward replay (agents/reporting.py): the model is trained only on data up to a cutoff and then
            predicts week by week. This is what fills the page before there is a live track record.

Outcome ("surge"): in the next 1-2 weeks the category reaches >= 1.4x its prior 8-week median and >= 15 cases. An ALERT is a
7-day level at or above the chosen threshold (Watch by default = early warning, or High Alert = formal alert).
  false alert  = alert raised, no surge followed          missed event = surge followed, no alert
Over/under-estimation compares projected cases with actual cases (signed bias, per group).

THIS IS SELF-EVALUATION. On the simulated data it shows whether the method works end to end, not how it would fare against
real-world outcomes; on uploaded data it is still not an independent validation. Every output says so.
"""
from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AppConfig, District, ModelVersion, PipelineRun, RiskScore, WeeklyCase
from .common import CATEGORIES, CATEGORY_LABEL, DISEASES_BY_CAT, LEVELS, DetectionSettings, RiskSettings
from .forecast import FEATURES, HOLDOUT_WEEKS

# Bump when the scoring / forecasting LOGIC changes in a way the settings below do not capture, so the history shows it.
MODEL_CODE_VERSION = "2026.12.0"
SURGE_RATIO, SURGE_MIN_CASES = 1.4, 15
MIN_GROUP = 4              # fewest evaluations before a group gets a verdict
BIAS_BAND = 15.0           # |bias| within this many % is "balanced"
CAVEAT = ("Self-evaluation against simulated/sample data. It shows whether the method works end to end; it is NOT validated against real-world outcomes, "
          "and with few evaluated weeks per district the per-district figures are noisy.")


# ------------------------------------------------------------------------------------------------ model version history
XGB_PARAMS = dict(n_estimators=300, max_depth=4, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, min_child_weight=3)


def current_config(db: Session) -> dict:
    from .common import detection_settings, risk_settings
    return {"code_version": MODEL_CODE_VERSION, "risk": vars(risk_settings(db)).copy(), "detection": vars(detection_settings(db)).copy(),
            "features": list(FEATURES), "xgboost": dict(XGB_PARAMS), "holdout_weeks": HOLDOUT_WEEKS}


def fingerprint(cfg: dict) -> str:
    return hashlib.sha1(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()


def describe_changes(old: dict | None, new: dict) -> list[str]:
    if old is None:
        return ["Initial version"]
    out = []
    if old.get("code_version") != new.get("code_version"):
        out.append(f"Model logic version {old.get('code_version')} → {new.get('code_version')}")
    for sec in ("risk", "detection", "xgboost"):
        for k in sorted(set(old.get(sec, {})) | set(new.get(sec, {}))):
            a, b = old.get(sec, {}).get(k), new.get(sec, {}).get(k)
            if a != b:
                out.append(f"{sec}.{k}: {a} → {b}")
    if old.get("features") != new.get("features"):
        added = sorted(set(new["features"]) - set(old.get("features", [])))
        gone = sorted(set(old.get("features", [])) - set(new["features"]))
        out.append("features" + (f" added {', '.join(added)}" if added else "") + (f" removed {', '.join(gone)}" if gone else ""))
    if old.get("holdout_weeks") != new.get("holdout_weeks"):
        out.append(f"holdout_weeks: {old.get('holdout_weeks')} → {new.get('holdout_weeks')}")
    return out or ["Configuration changed"]


def register_version(db: Session, run: PipelineRun, model_card: dict | None, trained_through) -> ModelVersion:
    """Called once per pipeline run: reuse the latest version if nothing changed, otherwise record a new one."""
    cfg = current_config(db)
    fp = fingerprint(cfg)
    last = db.scalar(select(ModelVersion).order_by(ModelVersion.id.desc()).limit(1))
    if last and last.fingerprint == fp:
        last.runs += 1
        last.last_run_id, last.model_card, last.trained_through = run.id, model_card or {}, trained_through
        return last
    n = (db.scalar(select(ModelVersion.id).order_by(ModelVersion.id.desc()).limit(1)) or 0) + 1
    v = ModelVersion(label=f"v{n}", fingerprint=fp, config=cfg, changes=describe_changes(last.config if last else None, cfg), model_card=model_card or {},
                     first_run_id=run.id, last_run_id=run.id, runs=1, trained_through=trained_through)
    db.add(v)
    db.flush()
    return v


def versions(db: Session) -> list[dict]:
    out = []
    for v in db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc())):
        card = v.model_card or {}
        out.append({"id": v.id, "label": v.label, "created_at": v.created_at.isoformat() + "Z", "last_used": v.updated_at.isoformat() + "Z", "runs": v.runs, "first_run_id": v.first_run_id,
                    "last_run_id": v.last_run_id, "trained_through": v.trained_through.isoformat() if v.trained_through else None, "changes": v.changes, "notes": v.notes,
                    "holdout": {c: {"mae_model": card[c]["mae_per_100k_model"], "mae_persistence": card[c]["mae_per_100k_persistence"], "r2_log": card[c]["r2_log"]} for c in card},
                    "settings": {"risk": v.config.get("risk", {}), "detection": v.config.get("detection", {})}})
    return out


# ------------------------------------------------------------------------------------------------ evaluation records
def _category_counts(db: Session) -> dict:
    """{(district, category): {week_start: cases or None}} — None if any disease of the category is missing that week."""
    got: dict[tuple[int, str, object], dict] = defaultdict(dict)
    for did, dis, wk, cases, status in db.execute(select(WeeklyCase.district_id, WeeklyCase.disease_code, WeeklyCase.week_start, WeeklyCase.cases, WeeklyCase.report_status)):
        got[(did, dis)][wk] = cases if status == "reported" else None
    out: dict[tuple[int, str], dict] = {}
    for did in {k[0] for k in got}:
        for cat, diseases in DISEASES_BY_CAT.items():
            weeks = set().union(*[set(got.get((did, d), {})) for d in diseases])
            out[(did, cat)] = {w: (sum(got[(did, d)][w] for d in diseases) if all(got.get((did, d), {}).get(w) is not None for d in diseases) else None) for w in weeks}
    return out


def _surge(series: dict, wk, act1, act2) -> tuple[bool, float | None]:
    prior = []                         # the last 8 REPORTED weeks up to and including `wk`, as the backtest does
    for i in range(0, 20):
        v = series.get(wk - timedelta(days=7 * i))
        if v is not None:
            prior.append(v)
        if len(prior) == 8:
            break
    if len(prior) < 4:
        return False, None
    med = statistics.median(prior)
    best = max(act1, act2 if act2 is not None else 0.0)
    return bool(best >= SURGE_RATIO * med and best >= SURGE_MIN_CASES), med


def live_records(db: Session) -> tuple[list[dict], dict]:
    """Stored predictions from past pipeline runs vs the case data loaded since. Returns (records, info)."""
    counts = _category_counts(db)
    runs = db.scalars(select(PipelineRun).where(PipelineRun.status == "success", PipelineRun.as_of_week.is_not(None)).order_by(PipelineRun.id)).all()
    # keep the LAST run for each as-of week (re-runs of the same week are the same prediction, refreshed)
    by_week: dict = {}
    for r in runs:
        by_week[r.as_of_week] = r
    vlabel = {v.id: v.label for v in db.scalars(select(ModelVersion))}
    recs, pending, skipped = [], [], 0
    for wk, run in sorted(by_week.items()):
        mv = (run.summary or {}).get("model_version") or {}
        target = wk + timedelta(days=7)
        for rs in db.scalars(select(RiskScore).where(RiskScore.run_id == run.id)):
            series = counts.get((rs.district_id, rs.category), {})
            act1, act2 = series.get(target), series.get(target + timedelta(days=7))
            proj = (rs.detail or {}).get("projection") or {}
            if target not in series:
                pending.append(wk)
                continue
            if act1 is None or "cases_next" not in proj:
                skipped += 1               # the predicted week's report is incomplete (a gap, not a zero) — cannot be judged
                continue
            surge, base = _surge(series, wk, act1, act2)
            if base is None:
                skipped += 1
                continue
            recs.append({"cat": rs.category, "did": rs.district_id, "week": wk.isoformat(), "pred_cases": float(proj["cases_next"]), "act_cases": float(act1), "last_cases": float(series.get(wk) or 0.0),
                         "score_7d": rs.score_7d, "level_7d": rs.level_7d, "surge": surge, "run_id": run.id, "version": vlabel.get(mv.get("id"), mv.get("label"))})
    weeks_pending = sorted({w.isoformat() for w in pending})
    info = {"runs_considered": len(by_week), "evaluated": len(recs), "pending_weeks": weeks_pending, "skipped_incomplete": skipped,
            "latest_run_week": max(by_week).isoformat() if by_week else None}
    return recs, info


def backtest_records(db: Session, refresh: bool = False) -> dict:
    from . import reporting
    row = db.get(AppConfig, "backtest_records")
    if row is None or refresh:
        reporting.get_backtest(db, refresh=True)
        row = db.get(AppConfig, "backtest_records")
    return row.value


# ------------------------------------------------------------------------------------------------ metrics
def _alert(level: str, thr: str) -> bool:
    return LEVELS.index(level) >= LEVELS.index(thr)


def group_metrics(recs: list[dict], thr: str) -> dict:
    tp = sum(1 for r in recs if _alert(r["level_7d"], thr) and r["surge"])
    fp = sum(1 for r in recs if _alert(r["level_7d"], thr) and not r["surge"])
    fn = sum(1 for r in recs if not _alert(r["level_7d"], thr) and r["surge"])
    tn = len(recs) - tp - fp - fn
    pred, act = sum(r["pred_cases"] for r in recs), sum(r["act_cases"] for r in recs)
    bias = 100 * (pred - act) / act if act else None
    mae = sum(abs(r["pred_cases"] - r["act_cases"]) for r in recs) / len(recs) if recs else None
    mae_p = sum(abs(r["last_cases"] - r["act_cases"]) for r in recs) / len(recs) if recs else None
    n = len(recs)
    if n < MIN_GROUP or bias is None:
        pattern = "too few evaluations"
    else:
        pattern = "over-estimates" if bias > BIAS_BAND else "under-estimates" if bias < -BIAS_BAND else "balanced"
    return {"n": n, "events": tp + fn, "alerts": tp + fp, "true_alerts": tp, "false_alerts": fp, "missed_events": fn, "correct_quiet": tn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "false_alert_rate": round(fp / (fp + tn), 3) if fp + tn else None,
            "bias_pct": round(bias, 1) if bias is not None else None, "mae": round(mae, 2) if mae is not None else None, "mae_persistence": round(mae_p, 2) if mae_p is not None else None,
            "pred_cases": round(pred), "actual_cases": round(act), "pattern": pattern}


def calibration(recs: list[dict]) -> list[dict]:
    out = []
    for lv in LEVELS:
        g = [r for r in recs if r["level_7d"] == lv]
        out.append({"level": lv, "n": len(g), "surges": sum(1 for r in g if r["surge"]), "surge_rate": round(sum(1 for r in g if r["surge"]) / len(g), 3) if g else None})
    return out


def evaluate(recs: list[dict], names: dict[int, str], thr: str) -> dict:
    by_cat = {c: group_metrics([r for r in recs if r["cat"] == c], thr) for c in CATEGORIES}
    by_district = []
    for did, nm in sorted(names.items(), key=lambda kv: kv[1]):
        g = [r for r in recs if r["did"] == did]
        if not g:
            continue
        row = {"district_id": did, "district": nm, "overall": group_metrics(g, thr), "categories": {c: group_metrics([r for r in g if r["cat"] == c], thr) for c in CATEGORIES}}
        by_district.append(row)
    by_district.sort(key=lambda r: -(r["overall"]["false_alerts"] + r["overall"]["missed_events"]))
    events = []
    for r in recs:
        a = _alert(r["level_7d"], thr)
        if a != r["surge"]:
            events.append({"kind": "false_alert" if a else "missed_event", "district": names.get(r["did"], str(r["did"])), "category": CATEGORY_LABEL[r["cat"]], "week": r["week"],
                           "predicted_level": r["level_7d"], "score_7d": r["score_7d"], "predicted_cases": round(r["pred_cases"]), "actual_cases": round(r["act_cases"]),
                           "gap": round(abs(r["pred_cases"] - r["act_cases"]))})
    events.sort(key=lambda e: (-e["gap"], e["week"]))
    return {"overall": group_metrics(recs, thr), "by_category": by_cat, "by_district": by_district, "calibration": calibration(recs), "events": events[:30], "patterns": patterns(recs, by_cat, by_district, names, thr)}


def patterns(recs: list[dict], by_cat: dict, by_district: list[dict], names: dict, thr: str) -> list[str]:
    out: list[str] = []
    for c, m in by_cat.items():
        if m["pattern"] in ("over-estimates", "under-estimates"):
            out.append(f"{CATEGORY_LABEL[c]}: the model {m['pattern']} next-week cases ({m['bias_pct']:+.0f}% over {m['n']} evaluations).")
    missed = [r for r in recs if r["surge"] and not _alert(r["level_7d"], thr)]
    if missed:
        mean_ratio = statistics.mean(r["pred_cases"] / r["act_cases"] for r in missed if r["act_cases"] > 0) if any(r["act_cases"] > 0 for r in missed) else None
        if mean_ratio is not None:
            out.append(f"Missed events: projected cases averaged {100 * mean_ratio:.0f}% of the actual surge, so abrupt jumps are under-called.")
    fa = [r for r in recs if _alert(r["level_7d"], thr) and not r["surge"]]
    if fa:
        over = [r for r in fa if r["pred_cases"] > r["act_cases"]]
        out.append(f"False alerts: {len(fa)}, of which {len(over)} had projected cases above what happened ({100 * len(over) // len(fa)}%).")
    worst = [d for d in by_district if d["overall"]["false_alerts"] + d["overall"]["missed_events"] > 0][:3]
    if worst:
        out.append("Most errors: " + "; ".join(f"{d['district']} ({d['overall']['false_alerts']} false, {d['overall']['missed_events']} missed)" for d in worst) + ".")
    if not out:
        out.append("No systematic over- or under-estimation detected in the evaluated weeks.")
    return out


def data_basis(db: Session) -> dict:
    n_sim = db.scalar(select(func.count()).select_from(WeeklyCase).where(WeeklyCase.source == "simulated")) or 0
    n_all = db.scalar(select(func.count()).select_from(WeeklyCase)) or 0
    kind = "none" if not n_all else "simulated" if n_sim == n_all else "uploaded" if n_sim == 0 else "mixed"
    label = {"simulated": "Simulated case data", "uploaded": "Uploaded surveillance data", "mixed": "Mixed simulated and uploaded case data", "none": "No case data"}[kind]
    return {"kind": kind, "label": label, "simulated_share_pct": round(100 * n_sim / n_all) if n_all else 0}


def summary(db: Session, threshold: str = "Watch", refresh: bool = False) -> dict:
    if threshold not in ("Watch", "High Alert", "Critical"):
        raise ValueError("threshold must be Watch, High Alert or Critical")
    names = {d.id: d.name for d in db.scalars(select(District))}
    live, info = live_records(db)
    bt = backtest_records(db, refresh=refresh)
    for r in bt["records"]:
        r.setdefault("version", None)
    out = {"threshold": threshold, "caveat": CAVEAT, "data_basis": data_basis(db), "surge_definition": bt["surge_definition"],
           "definitions": {"false_alert": f"A warning was raised (7-day outlook of {({'Watch': 'Moderate Alert', 'High Alert': 'High Alert', 'Critical': 'Critical Alert'})[threshold]} or higher) but no surge followed.", "missed_event": "A surge followed but no warning had been raised.",
                           "bias": "Projected cases minus actual cases, as a % of actual (positive = over-estimates)."},
           "live": {**info, **evaluate(live, names, threshold), "note": "Stored predictions from past pipeline runs, compared with case data loaded after them."},
           "backtest": {"method": bt["method"], "train_cutoff": bt["train_cutoff"], "eval_weeks": bt["eval_weeks"], "generated_at": bt["generated_at"], **evaluate(bt["records"], names, threshold),
                        "trend": trend(bt["records"], threshold), "note": "Walk-forward replay: trained only on data before each week, then scored on what followed."},
           "versions": versions(db)}
    return out


def trend(recs: list[dict], thr: str) -> list[dict]:
    wk = defaultdict(list)
    for r in recs:
        wk[r["week"]].append(r)
    out = []
    for w in sorted(wk):
        m = group_metrics(wk[w], thr)
        out.append({"week": w, "n": m["n"], "events": m["events"], "false_alerts": m["false_alerts"], "missed_events": m["missed_events"], "bias_pct": m["bias_pct"]})
    return out
