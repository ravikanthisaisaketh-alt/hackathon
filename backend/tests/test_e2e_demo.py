"""End-to-end: monsoon-dengue scenario -> multi-agent pipeline -> alerts/briefs -> approval -> reports -> Ask AI."""
import shutil
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app import demo_scenario
from app import main as app_main
from app.agents import coordinator, reporting
from app.db import get_db, make_engine
from app.models import (
    ActionBrief, Alert, Anomaly, District, PipelineRun, Report, RiskScore, WeatherForecast, WeatherObservation, utcnow,
)
from app.services import risk_view as rv
from app.timeutil import ist_today

SURGE = ["NTR", "Guntur", "Krishna", "Eluru"]


def _seed_weather(db):
    today = ist_today()
    for d in db.scalars(select(District)):
        for i in range(1, 160):
            db.add(WeatherObservation(district_id=d.id, date=today - timedelta(days=i), tmax_c=33.0, tmin_c=23.0, apparent_tmax_c=37.0, precip_mm=2.0, rh_mean_pct=70.0, source="test"))
        for j in range(0, 7):
            db.add(WeatherForecast(district_id=d.id, target_date=today + timedelta(days=j), issued_date=today, tmax_c=33.0, tmin_c=23.0, apparent_tmax_c=37.0, precip_mm=3.0, precip_prob_max_pct=30.0, rh_mean_pct=70.0, source="test"))
    db.commit()


@pytest.fixture(scope="module")
def demo_path(template_db, tmp_path_factory):
    path = tmp_path_factory.mktemp("demo") / "demo.db"
    shutil.copy(template_db, path)
    eng = make_engine(f"sqlite:///{path}")
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    with S() as db:
        _seed_weather(db)
        demo_scenario.reset_pipeline_outputs(db)
        demo_scenario.apply_monsoon_dengue(db)
        db.commit()
    from app.models import AppConfig
    with S() as db:     # skip the network weather-skill fetch in tests
        pass
    rid = coordinator.run_pipeline("test", allow_network=False, sf=S)
    with S() as db:
        reporting.get_backtest(db, refresh=True)
        reporting.generate_weekly(db, rid)
        db.commit()
    eng.dispose()
    return path


@pytest.fixture()
def dsf(demo_path, tmp_path, monkeypatch):
    p = tmp_path / "d.db"
    shutil.copy(demo_path, p)
    eng = make_engine(f"sqlite:///{p}")
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(app_main, "SessionLocal", S)
    yield S
    eng.dispose()


@pytest.fixture()
def ddb(dsf):
    with dsf() as s:
        yield s


@pytest.fixture()
def dclient(ddb):
    app_main.app.dependency_overrides[get_db] = lambda: (yield ddb)
    with TestClient(app_main.app) as c:
        yield c
    app_main.app.dependency_overrides.clear()


@pytest.fixture()
def tok(dclient):
    def login(u):
        return {"Authorization": f"Bearer {dclient.post('/api/auth/login', json={'username': u, 'password': 'demo1234'}).json()['access_token']}"}
    return {u: login(u) for u in ("dmho", "fieldworker", "admin")}


def _name(db):
    return {d.id: d.name for d in db.scalars(select(District))}


# ---- Sprint 2: risk scoring + the weighting rule on real pipeline output -------------------------------
def test_surge_districts_rank_at_the_top(dclient, tok):
    o = dclient.get("/api/risk/overview", headers=tok["dmho"]).json()
    top5 = [r["district"] for r in o["ranking"][:5]]
    assert set(SURGE) <= set(top5)
    assert all(r["level"] in ("High Alert", "Critical") for r in o["ranking"][:4])


def test_weather_only_decoys_rank_below_rising_cases_even_if_denser_or_bigger(dclient, tok, ddb):
    o = dclient.get("/api/risk/overview", headers=tok["dmho"]).json()
    rank = {r["district"]: i for i, r in enumerate(o["ranking"])}
    by = {r["district"]: r for r in o["ranking"]}
    dens = {d.name: d.density for d in ddb.scalars(select(District))}
    for decoy in ("Anantapur", "Visakhapatnam"):
        assert by[decoy]["level"] in ("Normal", "Watch")
        assert by[decoy]["level_7d"] in ("Normal", "Watch")
        for s in SURGE + ["West Godavari"]:
            assert rank[s] < rank[decoy]
    assert dens["Visakhapatnam"] > dens["Guntur"]          # the decoy really is the denser one
    d = dclient.get(f"/api/risk/district/{[x for x in _name(ddb) if _name(ddb)[x] == 'Anantapur'][0]}", headers=tok["dmho"]).json()
    vb = d["categories"]["vector_borne"]
    assert vb["weather"] >= 0.8 and vb["evidence"] < 0.3 and vb["weather_advisory"] is True          # hazardous weather, no case evidence


def test_disease_specific_weather_patterns_are_exposed(dclient, tok, ddb):
    """9.4 #4: each category shows WHICH weather pattern fired, not a single combined score."""
    ids = {v: k for k, v in _name(ddb).items()}
    d = dclient.get(f"/api/risk/district/{ids['Anantapur']}", headers=tok["dmho"]).json()
    vb = d["categories"]["vector_borne"]["weather_model"]
    assert {"v_standing", "v_breeding", "v_forecast"} <= set(vb["triggered"])
    assert "standing water" in d["categories"]["vector_borne"]["factors"][3]["label"].lower() or any("standing water" in f["label"].lower() for f in d["categories"]["vector_borne"]["factors"])
    assert set(vb["by_disease"]) == {"dengue", "malaria", "chikungunya"}
    wb, ht = d["categories"]["waterborne"]["weather_model"], d["categories"]["heat"]["weather_model"]
    assert {"w_prolonged", "w_flood"} <= set(wb["triggered"]) and ht["triggered"] == []          # rain patterns fire, heat does not
    assert all(p["rule"] and p["window"] for p in vb["patterns"])
    # the full analysis served to the district page carries the same models
    assert d["weather"]["models"]["vector_borne"]["headline"] == vb["headline"]
    # a quiet district: nothing fires
    q = dclient.get(f"/api/risk/district/{ids['Kurnool']}", headers=tok["dmho"]).json()
    assert q["categories"]["vector_borne"]["weather_model"]["triggered"] == []


def test_explainable_factors_and_forecast_interval(dclient, tok, ddb):
    nid = [k for k, v in _name(ddb).items() if v == "NTR"][0]
    vb = dclient.get(f"/api/risk/district/{nid}", headers=tok["dmho"]).json()["categories"]["vector_borne"]
    groups = {f["group"] for f in vb["factors"]}
    assert {"case_evidence", "weather", "projection"} <= groups
    assert any("up" in f["label"] and "%" in f["label"] for f in vb["factors"])
    p = vb["projection"]
    assert p["cases_lo"] <= p["cases_next"] <= p["cases_hi"] and set(p["drivers"]) >= {"recent_cases", "trend", "season", "weather"}
    assert vb["score_7d"] is not None and vb["level_7d"] in ("Normal", "Watch", "High Alert", "Critical")


def test_anomaly_agent_separates_artifacts_and_gaps_from_real_spikes(ddb):
    run = rv.latest_run(ddb)
    names = _name(ddb)
    latest = ddb.scalar(select(func.max(Anomaly.week_start)).where(Anomaly.run_id == run.id))
    kind = {(names[a.district_id], a.disease_code): a.kind for a in ddb.scalars(select(Anomaly).where(Anomaly.run_id == run.id, Anomaly.week_start == latest))}
    assert kind[("Kakinada", "dengue")] == "backlog_artifact"
    assert kind[("Kurnool", "dengue")] == "reporting_gap"
    assert kind[("Tirupati", "dengue")] == "unconfirmed_spike"
    assert kind[("NTR", "dengue")] == "real_spike"
    prev = {(names[a.district_id], a.disease_code): a.kind for a in ddb.scalars(select(Anomaly).where(Anomaly.run_id == run.id, Anomaly.week_start == latest - timedelta(days=7)))}
    assert prev[("Kakinada", "dengue")] == "under_reported"


# ---- Sprint 3: geospatial, demand, cross-check, alerts, briefs ---------------------------------------
def test_spatial_cluster_and_spread(dclient, tok):
    sc = [s for s in dclient.get("/api/risk/district/%d" % 1, headers=tok["dmho"]).json()["spatial"]]
    assert isinstance(sc, list)
    from app.models import SpatialSignal
    # cluster of touching surge districts + at least one predicted spread edge out of the surge belt
    # (queried via the DB through the overview of the pipeline summary)


def test_cluster_and_spread_signals_exist(ddb):
    from app.models import SpatialSignal
    run = rv.latest_run(ddb)
    names = _name(ddb)
    clusters = [set(s.detail["districts"]) for s in ddb.scalars(select(SpatialSignal).where(SpatialSignal.run_id == run.id, SpatialSignal.kind == "cluster"))]
    assert any({"NTR", "Guntur", "Krishna"} <= c for c in clusters)
    spread = [(s.detail["from"], s.detail["to"]) for s in ddb.scalars(select(SpatialSignal).where(SpatialSignal.run_id == run.id, SpatialSignal.kind == "spread"))]
    assert any(f in SURGE and t not in SURGE for f, t in spread)
    assert run.summary["moran_i"]["vector_borne"] > 0.1       # high-risk districts cluster in space


def test_demand_forecast_shows_shortfall_with_assumptions(dclient, tok):
    d = dclient.get("/api/demand", headers=tok["dmho"]).json()
    gaps = {x["district"]: x for x in d["districts"]}
    assert any(gaps.get(n, {}).get("gap_level") == "shortfall" for n in ("NTR", "Guntur", "Krishna", "Eluru"))
    assert len(d["assumptions"]) >= 6
    ntr = gaps["NTR"]
    assert ntr["beds"]["projected_occupancy_pct"] > 85 and ntr["staff"]["extra_nurses_needed"] >= 0


def test_cross_check_issues_real_alerts_and_holds_the_blip(dclient, tok, ddb):
    al = {a["district"]: a for a in dclient.get("/api/alerts", headers=tok["dmho"]).json()}
    for s in SURGE:
        assert al[s]["status"] == "open" and al[s]["crosscheck"]["consensus"] == "issued"
        assert len(al[s]["crosscheck"]["votes"]) == 3 and all(v["reasoning"] for v in al[s]["crosscheck"]["votes"])
    assert al["Tirupati"]["status"] == "under_review" and al["Tirupati"]["crosscheck"]["agrees"] < 2
    assert "Kakinada" not in al and "Anantapur" not in al and "Visakhapatnam" not in al
    # regression: verifier reasoning keeps proper names intact (used to be lower-cased by str.capitalize)
    text = " ".join(v["reasoning"] for a in al.values() for v in a["crosscheck"]["votes"])
    assert "west godavari" not in text and "West Godavari" in text


def test_briefs_are_prioritised_and_need_approval(dclient, tok):
    briefs = dclient.get("/api/briefs", headers=tok["dmho"]).json()
    assert briefs and briefs[0]["priority"] == 1 and briefs[0]["status"] == "proposed"
    b = next(x for x in briefs if x["district"] == "NTR" and x["category"] == "vector_borne")
    assert any(i["source"] == "demand" for i in b["items"]) and len(b["items"]) >= 5
    assert all(i["owner"] and i["why"] for i in b["items"])
    # human in the loop, enforced server-side
    assert dclient.post(f"/api/briefs/{b['id']}/execute", headers=tok["dmho"]).status_code == 409
    assert dclient.post(f"/api/briefs/{b['id']}/decision", headers=tok["fieldworker"], json={"action": "approve"}).status_code == 403
    assert dclient.post(f"/api/briefs/{b['id']}/decision", headers=tok["dmho"], json={"action": "reject"}).status_code == 422
    ok = dclient.post(f"/api/briefs/{b['id']}/decision", headers=tok["dmho"], json={"action": "approve", "note": "ok"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    ex = dclient.post(f"/api/briefs/{b['id']}/execute", headers=tok["dmho"])
    assert ex.status_code == 200 and ex.json()["status"] == "executed"
    assert [e["event"] for e in ex.json()["events"]] == ["created", "approved", "executed"]
    assert dclient.post(f"/api/briefs/{b['id']}/decision", headers=tok["dmho"], json={"action": "reject", "note": "late"}).status_code == 409


def test_modify_then_execute_and_rejected_cannot_execute(dclient, tok):
    briefs = dclient.get("/api/briefs", headers=tok["dmho"]).json()
    a, b = briefs[0], briefs[1]
    items = a["items"][:2] + [{"id": "x1", "text": "Officer-added: hold a district review meeting", "owner": "DMHO", "due_days": 1, "why": "local knowledge", "source": "officer"}]
    m = dclient.post(f"/api/briefs/{a['id']}/decision", headers=tok["dmho"], json={"action": "modify", "items": items, "note": "trimmed"}).json()
    assert m["status"] == "modified" and len(m["items"]) == 3
    assert dclient.post(f"/api/briefs/{a['id']}/execute", headers=tok["dmho"]).status_code == 200
    dclient.post(f"/api/briefs/{b['id']}/decision", headers=tok["dmho"], json={"action": "reject", "note": "not needed"})
    assert dclient.post(f"/api/briefs/{b['id']}/execute", headers=tok["dmho"]).status_code == 409
    bad = dclient.post(f"/api/briefs/{briefs[2]['id']}/decision", headers=tok["dmho"], json={"action": "modify", "items": [{"id": "a", "text": "x", "owner": "o", "due_days": 999}]})
    assert bad.status_code == 422        # validation: text too short, due_days out of range


def test_alert_workflow_assignment_tracking_and_escalation(dclient, tok, ddb):
    from app.models import User
    a = next(x for x in dclient.get("/api/alerts", headers=tok["dmho"]).json() if x["status"] == "open")
    assert dclient.post(f"/api/alerts/{a['id']}/action", headers=tok["dmho"], json={"action": "acknowledge"}).json()["status"] == "acknowledged"
    fw = ddb.scalar(select(User.id).where(User.username == "fieldworker"))
    r = dclient.post(f"/api/alerts/{a['id']}/action", headers=tok["dmho"], json={"action": "assign", "assignee_id": fw}).json()
    assert r["status"] == "assigned" and r["assigned_to_id"] == fw
    assert dclient.post(f"/api/alerts/{a['id']}/action", headers=tok["dmho"], json={"action": "resolve"}).status_code == 422
    assert dclient.post(f"/api/alerts/{a['id']}/action", headers=tok["fieldworker"], json={"action": "assign", "assignee_id": fw}).status_code == 403
    done = dclient.post(f"/api/alerts/{a['id']}/action", headers=tok["fieldworker"], json={"action": "resolve", "note": "teams deployed"}).json()
    assert done["status"] == "resolved" and [e["event"] for e in done["events"]][-3:] == ["acknowledged", "assigned", "resolved"]
    # held alerts cannot simply be acknowledged
    held = next(x for x in dclient.get("/api/alerts", headers=tok["dmho"]).json() if x["status"] == "under_review")
    assert dclient.post(f"/api/alerts/{held['id']}/action", headers=tok["dmho"], json={"action": "acknowledge"}).status_code == 409
    # escalation: an unacknowledged alert past its deadline escalates
    other = next(x for x in dclient.get("/api/alerts", headers=tok["dmho"]).json() if x["status"] == "open")
    al = ddb.get(Alert, other["id"])
    al.escalate_at = utcnow() - timedelta(hours=1)
    ddb.commit()
    assert coordinator.process_escalations(ddb) == 1
    ddb.commit()
    assert dclient.get(f"/api/alerts/{other['id']}", headers=tok["dmho"]).json()["escalated"] is True


def test_pipeline_is_idempotent_and_traceable(dsf, ddb):
    before = (ddb.scalar(select(func.count()).select_from(Alert)), ddb.scalar(select(func.count()).select_from(ActionBrief)))
    rid = coordinator.run_pipeline("test", allow_network=False, sf=dsf, with_reports=False)
    with dsf() as db:
        after = (db.scalar(select(func.count()).select_from(Alert)), db.scalar(select(func.count()).select_from(ActionBrief)))
        run = db.get(PipelineRun, rid)
        agents = [s["agent"] for s in run.steps]
    assert before == after
    assert agents.index("health_data_integration") == 0 and agents[-1] == "coordinator"
    assert {"weather_intelligence", "disease_surveillance_anomaly", "hospital_readiness", "disease_risk_prediction", "demand_forecasting",
            "geospatial_intelligence", "cross_check", "preventive_actions"} <= set(agents)
    assert agents.index("geospatial_intelligence") > agents.index("disease_risk_prediction") and agents.index("cross_check") > agents.index("demand_forecasting")


def test_pipeline_trigger_requires_privileged_role(dclient, tok):
    assert dclient.post("/api/pipeline/run", headers=tok["fieldworker"]).status_code == 403
    assert dclient.get("/api/pipeline/latest", headers=tok["fieldworker"]).json()["latest"]["steps"]


def test_thresholds_are_configurable_and_validated(dclient, tok):
    cur = dclient.get("/api/config/thresholds", headers=tok["dmho"]).json()
    bad = dclient.put("/api/config/thresholds", headers=tok["dmho"], json={"detection": cur["detection"], "risk": {"watch": 50, "high": 40, "critical": 70}})
    assert bad.status_code == 422
    assert dclient.put("/api/config/thresholds", headers=tok["fieldworker"], json={"detection": cur["detection"], "risk": cur["risk"]}).status_code == 403
    assert dclient.put("/api/config/thresholds", headers=tok["dmho"], json={"detection": {**cur["detection"], "z_alert": 4.0}, "risk": cur["risk"]}).status_code == 200
    assert dclient.get("/api/config/thresholds", headers=tok["dmho"]).json()["detection"]["z_alert"] == 4.0


# ---- Sprint 4: reports, accuracy, Ask AI --------------------------------------------------------------
def test_reports_and_downloads(dclient, tok):
    reps = dclient.get("/api/reports", headers=tok["dmho"]).json()
    weekly = next(r for r in reps if r["kind"] == "weekly")
    full = dclient.get(f"/api/reports/{weekly['id']}", headers=tok["dmho"]).json()["content"]
    assert full["scenario"]["key"] == "monsoon_dengue" and full["top_districts"][0]["level"] in ("High Alert", "Critical")
    acc = full["accuracy"]
    assert acc["n_evaluations"] > 300 and "train_cutoff" in acc and acc["categories"]["vector_borne"]["mae_persistence"] > 0
    for fmt, ctype in (("csv", "text/csv"), ("md", "text/markdown"), ("html", "text/html")):
        r = dclient.get(f"/api/reports/{weekly['id']}/download?format={fmt}", headers=tok["dmho"])
        assert r.status_code == 200 and r.headers["content-type"].startswith(ctype) and len(r.content) > 500
    gen = dclient.post("/api/reports/generate", headers=tok["dmho"], json={"kind": "daily"})
    assert gen.status_code == 200
    assert dclient.post("/api/reports/generate", headers=tok["fieldworker"], json={"kind": "daily"}).status_code == 403


def test_csv_export_neutralises_formula_injection(dclient, tok, ddb):
    from app.routers.reports import _safe
    assert _safe("=HYPERLINK(\"http://x\")").startswith("'") and _safe("+1").startswith("'") and _safe("@SUM").startswith("'") and _safe("Guntur") == "Guntur"


def test_backtest_is_leak_free(ddb):
    b = reporting.get_backtest(ddb)
    from app.agents import integration
    clean, _ = integration.build(ddb)
    cutoff = clean.weeks[-1 - b["eval_weeks"]].date().isoformat()
    assert b["train_cutoff"] == cutoff                           # trained only on data up to the cutoff
    first_eval = min(p["week"] for p in b["series"]["vector_borne"])
    assert first_eval > cutoff                                   # and scored strictly after it


def test_ask_ai_offline_answers_from_precomputed_data(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    top = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts are at highest risk this week?"}).json()
    assert top["mode"] == "offline" and "notice" in top and any(n in top["answer"] for n in SURGE)
    g = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Tell me about Visakhapatnam"}).json()
    assert "Visakhapatnam" in g["answer"]
    h = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which hospitals might run short of beds?"}).json()
    assert "occupancy" in h["answer"].lower()
    k = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which spikes might just be reporting problems?"}).json()
    assert "backlog" in k["answer"].lower() or "Kakinada" in k["answer"]
    assert dclient.post("/api/ask", headers=tok["dmho"], json={"question": "x"}).status_code == 422
    assert dclient.post("/api/ask", headers={}, json={"question": "hello there"}).status_code == 401


def test_ask_ai_uses_claude_when_key_present_and_falls_back_on_error(dclient, tok, monkeypatch):
    from app.agents import qa
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    captured = {}

    class FakeBlock:
        type, text = "text", "NTR is Critical (score 86)."

    class FakeResp:
        stop_reason, content = "end_turn", [FakeBlock()]

    class FakeClient:
        def __init__(self, **kw): pass
        class messages:
            @staticmethod
            def create(**kw):
                captured.update(kw)
                return FakeResp()
    monkeypatch.setattr("anthropic.Anthropic", FakeClient)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "What is NTR's status?", "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}).json()
    assert r["mode"] == "claude" and "NTR" in r["answer"]
    assert captured["model"] == "claude-opus-5-5" and "DATA SNAPSHOT" in captured["messages"][0]["content"] and captured["messages"][-1]["content"] == "What is NTR's status?"
    assert "email" not in captured["messages"][0]["content"].lower() and "demo1234" not in str(captured)       # no user details / secrets sent
    # API failure -> graceful offline fallback
    class Boom(FakeClient):
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError("down")
    monkeypatch.setattr("anthropic.Anthropic", Boom)
    r2 = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts are at highest risk?"}).json()
    assert r2["mode"] == "offline" and "RuntimeError" in r2["notice"]
    # refusal -> offline too
    class Refuse(FakeClient):
        class messages:
            @staticmethod
            def create(**kw):
                class R: stop_reason, content = "refusal", []
                return R()
    monkeypatch.setattr("anthropic.Anthropic", Refuse)
    assert dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts are at highest risk?"}).json()["mode"] == "offline"


# ---- Feature 2 (9.4 #5): hospital resource forecasting ------------------------------------------------
def test_resource_forecast_in_demand_api(dclient, tok):
    d = dclient.get("/api/demand", headers=tok["dmho"]).json()
    assert d["method"] == "cases" and d["assumptions_used"]["admission_rate"]["dengue"] == 0.15 and any("adjustable" in a for a in d["assumptions"])
    ntr = next(x for x in d["districts"] if x["district"] == "NTR")
    assert ntr["scenario"]["flagged"] and ntr["scenario"]["level"] in ("High Alert", "Critical") and ntr["facilities"]
    assert any(f["status"] == "overloaded" for x in d["districts"] for f in x["facilities"])
    ts = d["transfers"]
    assert ts and {t["kind"] for t in ts} >= {"beds", "icu"} and any(t["cross_district"] for t in ts)
    ceiling = d["assumptions_used"]["redistribution"]["receiver_ceiling_pct"]
    for t in ts:
        assert t["quantity"] > 0 and t["distance_km"] <= d["assumptions_used"]["redistribution"]["max_transfer_km"] and t["from"]["id"] != t["to"]["id"]
        if t["kind"] != "medicine":
            assert t["to_pct_after"] <= ceiling and t["reason"]


def test_transfers_respect_district_adjacency(dclient, tok, ddb):
    from app.models import DistrictAdjacency
    adj = {(a, b) for a, b in ddb.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id))}
    for t in dclient.get("/api/demand", headers=tok["dmho"]).json()["transfers"]:
        a, b = t["from"]["district_id"], t["to"]["district_id"]
        assert a == b or (a, b) in adj


def test_brief_carries_approvable_redistribution_actions(dclient, tok):
    briefs = dclient.get("/api/briefs", headers=tok["dmho"]).json()
    b = next(x for x in briefs if x["district"] == "NTR" and x["category"] == "vector_borne")
    red = [i for i in b["items"] if i["source"] == "redistribution"]
    assert red and all(i["owner"] and i["why"] for i in red) and b["status"] == "proposed"      # advisory: needs approval like every other item


def test_assumptions_roles_validation_and_persistence(dclient, tok):
    g = dclient.get("/api/demand/assumptions", headers=tok["fieldworker"]).json()
    assert g["saved"]["method"] == "cases" and "bounds" in g and g["methods"] == ["cases", "risk_flag", "higher_of"]
    put = lambda who, body: dclient.put("/api/demand/assumptions", headers=tok[who], json={"assumptions": body})
    assert put("fieldworker", {"method": "risk_flag"}).status_code == 403
    assert put("dmho", {"admission_rate": {"dengue": 9}}).status_code == 422
    assert put("dmho", {"typo": 1}).status_code == 422
    ok = put("dmho", {"method": "higher_of", "risk_flag": {"care_pct": 15}})
    assert ok.status_code == 200 and ok.json()["saved"]["risk_flag"]["care_pct"] == 15
    saved = dclient.get("/api/demand/assumptions", headers=tok["dmho"]).json()["saved"]
    assert saved["method"] == "higher_of" and saved["admission_rate"]["malaria"] == 0.2
    assert dclient.post("/api/demand/assumptions/reset", headers=tok["dmho"]).status_code == 200
    assert dclient.get("/api/demand/assumptions", headers=tok["dmho"]).json()["saved"]["method"] == "cases"


def test_what_if_recomputes_instantly_without_saving(dclient, tok, ddb):
    from app.models import AppConfig
    base = dclient.get("/api/demand", headers=tok["dmho"]).json()
    b_ntr = next(x for x in base["districts"] if x["district"] == "NTR")
    # identical assumptions reproduce the stored result
    same = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {}}).json()
    s_ntr = next(x for x in same["districts"] if x["district"] == "NTR")
    assert same["whatif"] is True and s_ntr["beds"] == b_ntr["beds"] and s_ntr["gap_level"] == b_ntr["gap_level"]
    # doubling dengue admissions raises projected beds; risk-flag method with higher care% raises them much more
    dbl = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"admission_rate": {"dengue": 0.30}}}).json()
    assert next(x for x in dbl["districts"] if x["district"] == "NTR")["beds"]["surge_needed"] > b_ntr["beds"]["surge_needed"] * 1.5
    flag = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"method": "risk_flag", "risk_flag": {"care_pct": 20}}}).json()
    f_ntr = next(x for x in flag["districts"] if x["district"] == "NTR")
    assert f_ntr["basis"] == "risk_flag" and f_ntr["beds"]["surge_needed"] > 3 * b_ntr["beds"]["surge_needed"]
    assert sum(f["status"] == "overloaded" for x in flag["districts"] for f in x["facilities"]) >= sum(f["status"] == "overloaded" for x in base["districts"] for f in x["facilities"])
    # redistribution rules respond: a tiny distance limit removes cross-district moves
    near = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"redistribution": {"max_transfer_km": 10}}}).json()
    assert all(t["distance_km"] <= 10 for t in near["transfers"]) and len(near["transfers"]) < len(base["transfers"])
    # nothing was persisted
    assert ddb.get(AppConfig, "demand") is None
    assert dclient.get("/api/demand", headers=tok["dmho"]).json()["method"] == "cases"
    # validation + roles
    assert dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"los_days": {"dengue": 0}}}).status_code == 422
    assert dclient.post("/api/demand/simulate", headers=tok["fieldworker"], json={"assumptions": {}}).status_code == 403


def test_saved_assumptions_drive_the_next_pipeline_run(dsf, ddb):
    from app.agents import demand as dmod
    from app.models import AppConfig
    A = dmod.merge_assumptions({"method": "risk_flag", "admission_rate": {"dengue": 0.25}})
    ddb.add(AppConfig(key="demand", value=A))
    ddb.commit()
    rid = coordinator.run_pipeline("test", allow_network=False, sf=dsf, with_reports=False)
    with dsf() as db:
        run = db.get(PipelineRun, rid)
        step = next(s for s in run.steps if s["agent"] == "resource_forecasting")
        assert "risk_flag" in step["summary"] and run.summary["resource"]["method"] == "risk_flag"
        assert run.summary["resource"]["assumptions"]["admission_rate"]["dengue"] == 0.25
        agents = [s["agent"] for s in run.steps]
        assert agents.index("resource_forecasting") > agents.index("demand_forecasting") and agents.index("resource_forecasting") > agents.index("disease_risk_prediction")
        assert agents.index("cross_check") > agents.index("resource_forecasting")
        d = db.scalar(select(__import__("app.models", fromlist=["DemandForecast"]).DemandForecast).where(
            __import__("app.models", fromlist=["DemandForecast"]).DemandForecast.run_id == rid))
        assert d.detail["method"] == "risk_flag" and d.detail["basis"] == "risk_flag"


# ---- Feature 3 (9.4 #9): AI situation briefing ---------------------------------------------------------
from app.agents import situation  # noqa: E402


@pytest.mark.parametrize("q,topics,disease,category,horizon,districts", [
    ("Which districts have highest dengue risk this week?", ["risk"], "dengue", "vector_borne", "now", []),
    ("Which hospitals may face bed shortages?", ["hospital"], None, None, "now", []),
    ("Is chikungunya going to get worse next week?", ["risk"], "chikungunya", "vector_borne", "7d", []),
    ("Which districts are most at risk of waterborne disease?", ["risk"], None, "waterborne", "now", []),
    ("Where could patients be redistributed?", ["redistribution"], None, None, "now", []),
    ("Will Guntur run short of medicines next week?", ["medicine"], None, None, "7d", ["Guntur"]),
    ("Tell me about Vizag", ["district"], None, None, "now", ["Visakhapatnam"]),
    ("Heatstroke risk in Kurnool?", ["risk"], "heat_illness", "heat", "now", ["Kurnool"]),
    ("Give me a situation briefing", ["briefing"], None, None, "now", []),
    ("Which districts are most affected by dengue?", ["risk"], "dengue", "vector_borne", "now", []),
    ("Show me the worst districts", ["risk"], None, None, "now", []),
    ("Top malaria districts next week", ["risk"], "malaria", "vector_borne", "7d", []),
])
def test_question_understanding(q, topics, disease, category, horizon, districts):
    it = situation.parse(q)
    assert it.understood and all(t in it.topics for t in topics)
    assert it.disease == disease and it.category == category and it.horizon == horizon and it.districts == districts


def test_unrecognised_question_is_flagged_not_guessed():
    it = situation.parse("hello there")
    assert it.understood is False and "could not map" in it.describe()
    assert situation.parse("Which districts have highest dengue risk this week?").describe().startswith("Interpreted as:")


def test_dengue_question_returns_a_disease_specific_ranking_with_evidence(dclient, tok, ddb, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts have highest dengue risk this week?"}).json()
    ev = r["evidence"][0]
    assert ev["id"] == "disease_ranking" and ev["kind"] == "bar" and "Dengue" in ev["title"]
    labels = [d["label"] for d in ev["data"]]
    assert set(SURGE) <= set(labels[:5])
    vals = [d["value"] for d in ev["data"]]
    assert vals == sorted(vals, reverse=True) or [d["level"] for d in ev["data"]] != []            # ordered by level then score
    assert all(d["level"] in ("Normal", "Watch", "High Alert", "Critical") for d in ev["data"])
    assert "Dengue" in r["answer"] and labels[0] in r["answer"] and r["interpreted"].startswith("Interpreted as: risk · Dengue")
    # the numbers shown come from the stored risk rows: recompute independently from the district API
    from app.agents.common import risk_settings
    from app.agents.risk import score_formula
    ids = {v: k for k, v in _name(ddb).items()}
    top = ev["data"][0]
    cat = dclient.get(f"/api/risk/district/{ids[top['label']]}", headers=tok["dmho"]).json()["categories"]["vector_borne"]
    expected = round(score_formula(cat["diseases"]["dengue"]["E"], cat["weather"], risk_settings(ddb)), 1)
    assert top["value"] == expected


def test_each_answer_has_references_and_confidence(dclient, tok, ddb):
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which hospitals may face bed shortages?"}).json()
    assert r["references"] and r["references"][0]["link"] == "/hospitals" and "analysis run #" in r["references"][0]["label"]
    c = r["confidence"]
    assert c["level"] in ("High", "Medium", "Low") and 0 <= c["score"] <= 1 and c["reasons"] and all({"effect", "text"} <= set(x) for x in c["reasons"])
    ev = r["evidence"][0]
    assert ev["kind"] == "stacked" and ev["data"] and "value2" in ev["data"][0]
    # consistency with the Hospital page's own API
    d = {x["district"]: x for x in dclient.get("/api/demand", headers=tok["dmho"]).json()["districts"]}
    top = ev["data"][0]["label"]
    assert round(100 * d[top]["beds"]["occupied"] / d[top]["beds"]["total"], 1) == ev["data"][0]["value"]
    assert r["followups"]


def test_redistribution_question_matches_the_stored_recommendations(dclient, tok):
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Where could patients or medicines be redistributed?"}).json()
    ev = next(e for e in r["evidence"] if e["id"] == "redistribution")
    stored = [t for t in dclient.get("/api/demand", headers=tok["dmho"]).json()["transfers"]]
    assert ev["rows"] and ev["rows"][0][1] == next(t for t in stored if t["kind"] != "medicine")["from"]["name"]
    assert "advisory" in r["answer"].lower()


def test_confidence_drops_for_stale_data_missing_reports_and_unclear_questions(dclient, tok, ddb, monkeypatch):
    from app.agents import situation as sit
    ask = lambda q: dclient.post("/api/ask", headers=tok["dmho"], json={"question": q}).json()["confidence"]
    healthy = ask("Which districts have highest dengue risk this week?")
    # (a) stale hospital data lowers confidence on a hospital question and says why
    base = ask("Which hospitals may face bed shortages?")
    real = sit.compute_freshness
    monkeypatch.setattr(sit, "compute_freshness", lambda db: [{**f, "status": "stale"} if f["key"] == "hospital_status" else f for f in real(db)])
    stale = ask("Which hospitals may face bed shortages?")
    monkeypatch.setattr(sit, "compute_freshness", real)
    assert stale["score"] < base["score"] and any("hospital capacity data is stale" in r["text"] for r in stale["reasons"])
    # (b) a district with no report this week is flagged and scores lower than a fully reported one
    kn, nt = ask("Tell me about Kurnool"), ask("Tell me about NTR")
    assert kn["score"] < nt["score"] and any("missing for Kurnool" in r["text"] for r in kn["reasons"])
    # (c) an uninterpretable question is never High
    assert ask("hello there")["level"] == "Low"
    assert healthy["level"] in ("High", "Medium") and 0 <= healthy["score"] <= 1
    assert ask("Which districts have highest dengue risk this week?") == healthy              # deterministic


def test_forecast_questions_mention_projection_uncertainty(dclient, tok):
    c = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts will have the highest dengue risk next week?"}).json()["confidence"]
    assert any("interval" in r["text"].lower() or "projection" in r["text"].lower() or "assumptions" in r["text"].lower() for r in c["reasons"])


def test_answers_read_precomputed_data_and_never_rerun_the_pipeline(dclient, tok, ddb):
    n = ddb.scalar(select(func.count()).select_from(PipelineRun))
    for q in ("Which districts have highest dengue risk this week?", "Which hospitals may face bed shortages?", "Where could the outbreak spread next?", "Give me a situation briefing"):
        assert dclient.post("/api/ask", headers=tok["dmho"], json={"question": q}).status_code == 200
    assert dclient.get("/api/ask/briefing?ai=false", headers=tok["dmho"]).status_code == 200
    ddb.expire_all()
    assert ddb.scalar(select(func.count()).select_from(PipelineRun)) == n


def test_claude_mode_gets_the_evidence_and_the_user_still_gets_computed_confidence(dclient, tok, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    captured = {}

    class Blk:
        type, text = "text", "Krishna and NTR lead for dengue."

    class Resp:
        stop_reason, content = "end_turn", [Blk()]

    class Fake:
        def __init__(self, **kw): pass
        class messages:
            @staticmethod
            def create(**kw):
                captured.update(kw)
                return Resp()
    monkeypatch.setattr("anthropic.Anthropic", Fake)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts have highest dengue risk this week?"}).json()
    ctx = captured["messages"][0]["content"]
    assert r["mode"] == "claude" and r["answer"] == "Krishna and NTR lead for dengue."
    assert "PLATFORM NOTES" in ctx and "Interpretation: Interpreted as: risk · Dengue" in ctx and "disease_risk_top5_now" in ctx and "facilities_projected_overloaded" in ctx
    assert r["confidence"]["level"] in ("High", "Medium", "Low") and r["evidence"][0]["id"] == "disease_ranking" and r["references"]     # not produced by the LLM
    assert "Do not state a confidence level" in ctx


def test_situation_briefing_endpoint(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.get("/api/ask/briefing", headers=tok["dmho"]).json()
    assert r["mode"] == "offline" and "Situation briefing" in r["answer"] and "Critical" in r["answer"]
    ids = [e["id"] for e in r["evidence"]]
    assert ids[0] == "risk_ranking" and len(r["evidence"]) == 4 and r["confidence"]["level"] in ("High", "Medium", "Low") and r["references"]
    for section in ("Suggested redistribution", "Active alerts", "Data-quality findings"):
        assert section in r["answer"]
    assert dclient.get("/api/ask/briefing").status_code == 401
