"""9.4 #10: prediction accuracy & model feedback — stored predictions vs later-loaded actual cases, per district and category."""
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.agents import feedback as fb
from app.agents.common import DISEASES_BY_CAT, DetectionSettings
from app.models import AppConfig, District, ModelVersion, PipelineRun, RiskScore, WeeklyCase

CAT = "vector_borne"


def _set_series(db, did, cat, start, values, source="csv_upload"):
    """Overwrite a district's weekly cases so the CATEGORY total for week start+7i equals values[i] (split evenly across its diseases)."""
    diseases = DISEASES_BY_CAT[cat]
    for i, v in enumerate(values):
        wk = start + timedelta(days=7 * i)
        for k, dis in enumerate(diseases):
            row = db.scalar(select(WeeklyCase).where(WeeklyCase.district_id == did, WeeklyCase.disease_code == dis, WeeklyCase.week_start == wk))
            share = v // len(diseases) + (1 if k < v % len(diseases) else 0) if v is not None else None
            if row is None:
                db.add(WeeklyCase(district_id=did, disease_code=dis, week_start=wk, cases=share, report_status="reported" if v is not None else "missing", source=source))
            else:
                row.cases, row.report_status, row.source = share, "reported" if v is not None else "missing", source
    db.flush()


def _run(db, as_of, version=None):
    r = PipelineRun(trigger="test", status="success", as_of_week=as_of, summary={"model_version": version or {}})
    db.add(r)
    db.flush()
    return r


def _score(db, run, did, level, proj, cat=CAT, score=50.0):
    db.add(RiskScore(run_id=run.id, district_id=did, category=cat, score=score, level="Normal", score_7d=score, level_7d=level, evidence=0.1, weather=0.1, data_confidence=0.8,
                     detail={"projection": {"cases_next": proj}} if proj is not None else {}))
    db.flush()


@pytest.fixture()
def scene(db):
    """Four districts, 9 flat weeks (20/wk), then the predicted week W+7 and W+14 hold the 'actual' outcomes."""
    ids = [d.id for d in db.scalars(select(District).order_by(District.id).limit(4))]
    W = db.scalar(select(func.max(WeeklyCase.week_start))) - timedelta(days=7 * 3)       # an as-of week with actuals already loaded after it
    start = W - timedelta(days=7 * 8)
    flat, surge = [20] * 9 + [20, 20], [20] * 9 + [70, 80]
    plan = {ids[0]: flat, ids[1]: surge, ids[2]: surge, ids[3]: flat}
    for did, vals in plan.items():
        _set_series(db, did, CAT, start, vals)
    run = _run(db, W, {"id": 1, "label": "v1"})
    _score(db, run, ids[0], "High Alert", 60)       # predicted a rise that did not happen            -> false alert
    _score(db, run, ids[1], "Normal", 20)           # no warning, then a 3.5x surge                    -> missed event
    _score(db, run, ids[2], "High Alert", 70)       # warned and it happened                           -> true alert
    _score(db, run, ids[3], "Normal", 21)           # quiet and quiet                                  -> correct
    return ids, W, run


def test_live_evaluation_classifies_each_outcome_correctly(db, scene):
    ids, W, _ = scene
    recs, info = fb.live_records(db)
    got = {r["did"]: r for r in recs if r["cat"] == CAT and r["week"] == W.isoformat() and r["did"] in ids}
    assert [got[i]["surge"] for i in ids] == [False, True, True, False]
    names = {i: f"D{i}" for i in ids}
    mine = [r for r in recs if r["did"] in ids and r["cat"] == CAT]
    m = fb.evaluate(mine, names, "High Alert")["overall"]
    assert (m["true_alerts"], m["false_alerts"], m["missed_events"], m["correct_quiet"]) == (1, 1, 1, 1)
    assert m["precision"] == 0.5 and m["recall"] == 0.5 and m["false_alert_rate"] == 0.5
    assert info["evaluated"] >= 4 and info["runs_considered"] == 1


def test_per_district_metrics_are_attributed_to_the_right_district(db, scene):
    ids, _, _ = scene
    recs, _ = fb.live_records(db)
    ev = fb.evaluate([r for r in recs if r["did"] in ids], {i: f"D{i}" for i in ids}, "High Alert")
    by = {d["district_id"]: d["categories"][CAT] for d in ev["by_district"]}
    assert by[ids[0]]["false_alerts"] == 1 and by[ids[0]]["missed_events"] == 0
    assert by[ids[1]]["missed_events"] == 1 and by[ids[1]]["false_alerts"] == 0
    assert by[ids[2]]["true_alerts"] == 1 and by[ids[3]]["correct_quiet"] == 1
    kinds = {(e["district"], e["kind"]) for e in ev["events"]}
    assert (f"D{ids[0]}", "false_alert") in kinds and (f"D{ids[1]}", "missed_event") in kinds and len(kinds) == 2


def test_over_and_under_estimation_is_signed_and_labelled(db, scene):
    ids, _, _ = scene
    recs, _ = fb.live_records(db)
    one = lambda i: [r for r in recs if r["did"] == i and r["cat"] == CAT]
    over, under = fb.group_metrics(one(ids[0]) * 5, "Watch"), fb.group_metrics(one(ids[1]) * 5, "Watch")       # x5 only to clear the minimum-sample rule
    assert over["bias_pct"] == pytest.approx(200.0) and over["pattern"] == "over-estimates"          # predicted 60 vs actual 20
    assert under["bias_pct"] == pytest.approx(-100 * 50 / 70, abs=0.2) and under["pattern"] == "under-estimates"      # predicted 20 vs actual 70
    assert fb.group_metrics(one(ids[3]) * 5, "Watch")["pattern"] == "balanced"                      # predicted 21 vs actual 20
    assert fb.group_metrics(one(ids[0]), "Watch")["pattern"] == "too few evaluations"             # one week is not a pattern


def test_threshold_changes_what_counts_as_an_alert(db, scene):
    ids, _, _ = scene
    recs, _ = fb.live_records(db)
    mine = [r for r in recs if r["did"] in ids and r["cat"] == CAT]
    assert fb.group_metrics(mine, "Critical")["alerts"] == 0 and fb.group_metrics(mine, "Watch")["alerts"] == 2


def test_predictions_without_actuals_are_pending_not_scored(db):
    W = db.scalar(select(func.max(WeeklyCase.week_start)))            # predicted week W+7 has no data yet
    run = _run(db, W)
    _score(db, run, 1, "High Alert", 80)
    recs, info = fb.live_records(db)
    assert [r for r in recs if r["week"] == W.isoformat()] == []
    assert W.isoformat() in info["pending_weeks"]


def test_loading_the_next_week_turns_pending_into_evaluated(db):
    W = db.scalar(select(func.max(WeeklyCase.week_start)))
    run = _run(db, W)
    _score(db, run, 1, "High Alert", 80)
    assert not [r for r in fb.live_records(db)[0] if r["week"] == W.isoformat()]
    _set_series(db, 1, CAT, W + timedelta(days=7), [90])
    got = [r for r in fb.live_records(db)[0] if r["week"] == W.isoformat() and r["did"] == 1]
    assert len(got) == 1 and got[0]["act_cases"] == 90 and got[0]["pred_cases"] == 80


def test_an_incomplete_report_week_is_skipped_not_scored_as_zero(db, scene):
    ids, W, _ = scene
    _set_series(db, ids[1], CAT, W + timedelta(days=7), [None])          # the predicted week was never reported
    recs, info = fb.live_records(db)
    assert not [r for r in recs if r["did"] == ids[1] and r["week"] == W.isoformat() and r["cat"] == CAT]
    assert info["skipped_incomplete"] >= 1


def test_rerunning_the_same_week_counts_once(db, scene):
    ids, W, _ = scene
    again = _run(db, W)
    _score(db, again, ids[0], "Normal", 20)               # the later run corrected its mind
    recs, info = fb.live_records(db)
    mine = [r for r in recs if r["did"] == ids[0] and r["cat"] == CAT and r["week"] == W.isoformat()]
    assert len(mine) == 1 and mine[0]["level_7d"] == "Normal" and info["runs_considered"] == 1


def test_calibration_shows_surge_rate_by_predicted_level(db, scene):
    ids, _, _ = scene
    recs, _ = fb.live_records(db)
    cal = {c["level"]: c for c in fb.calibration([r for r in recs if r["did"] in ids and r["cat"] == CAT])}
    assert (cal["High Alert"]["n"], cal["High Alert"]["surge_rate"]) == (2, 0.5) and cal["Normal"]["surge_rate"] == 0.5 and cal["Critical"]["surge_rate"] is None


# ------------------------------------------------------------------ model version history
def test_same_configuration_reuses_the_version_and_a_change_creates_a_new_one(db):
    r1 = _run(db, None)
    v1 = fb.register_version(db, r1, {"vector_borne": {"mae_per_100k_model": 1.0, "mae_per_100k_persistence": 2.0, "r2_log": 0.5}}, None)
    r2 = _run(db, None)
    again = fb.register_version(db, r2, {}, None)
    assert again.id == v1.id and again.label == "v1" and again.runs == 2 and again.last_run_id == r2.id and again.first_run_id == r1.id
    db.add(AppConfig(key="risk", value={"high": 50.0}))
    db.flush()
    r3 = _run(db, None)
    v2 = fb.register_version(db, r3, {}, None)
    assert v2.label == "v2" and v2.id != v1.id and any("risk.high: 45.0 → 50.0" in c for c in v2.changes)
    hist = fb.versions(db)
    assert [h["label"] for h in hist] == ["v2", "v1"] and hist[1]["runs"] == 2 and hist[0]["settings"]["risk"]["high"] == 50.0
    assert db.scalar(select(func.count()).select_from(ModelVersion)) == 2


def test_code_version_bump_is_a_new_version(db, monkeypatch):
    fb.register_version(db, _run(db, None), {}, None)
    monkeypatch.setattr(fb, "MODEL_CODE_VERSION", "9.9.9")
    v = fb.register_version(db, _run(db, None), {}, None)
    assert v.label == "v2" and any("Model logic version" in c for c in v.changes)


def test_summary_is_labelled_as_self_evaluation(db, scene, monkeypatch):
    monkeypatch.setattr(fb, "backtest_records", lambda db, refresh=False: {"records": [], "surge_definition": "x", "method": "m", "train_cutoff": "2026-01-01", "eval_weeks": 12, "generated_at": "now"})
    s = fb.summary(db, "Watch")
    assert "NOT validated against real-world" in s["caveat"] and s["data_basis"]["kind"] in ("simulated", "mixed", "uploaded") and "false_alert" in s["definitions"]
    with pytest.raises(ValueError):
        fb.summary(db, "Severe")
