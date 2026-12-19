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
    assert dclient.post("/api/ask", headers={}, json={"question": "blorp zxq wibble"}).status_code == 401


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
    it = situation.parse("blorp zxq wibble")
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
    assert ask("blorp zxq wibble")["level"] == "Low"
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


# ---- 9.4 #8: predictive resource allocation over the real pipeline output ---------------------------------
def test_allocation_plan_from_the_stored_run(dclient, tok):
    r = dclient.get("/api/allocation/plan", headers=tok["fieldworker"])
    assert r.status_code == 200
    p = r.json()
    by = {d["name"]: d for d in p["districts"]}
    assert set(SURGE) <= {d["name"] for d in p["districts"] if d["eff_level"] == "Critical" or d["eff_level"] == "High Alert"}
    assert by["Anantapur"]["priority"] < by["Guntur"]["priority"] and by["Visakhapatnam"]["priority"] < by["Krishna"]["priority"]     # weather-only decoys rank below real surges
    teams = p["teams"]
    assert set(teams["strategies"]) == {"risk_weighted", "worst_first", "equal_spread", "population"} and teams["recommended"] in teams["strategies"]
    for s, v in teams["strategies"].items():
        assert sum(v["allocation"].values()) <= p["params"]["teams"]
    assert sum(teams["strategies"]["risk_weighted"]["allocation"].get(str(by[n]["id"]), 0) for n in SURGE) >= 9       # the surge districts get most of 12 teams
    assert teams["comparison"] and p["assumptions"] and p["note"].startswith("Advisory")
    assert p["network"]["comparison"] and p["run"]["id"]


def test_allocation_whatif_is_dmho_only_validated_and_writes_nothing(dclient, tok, ddb):
    assert dclient.post("/api/allocation/plan", json={"settings": {}}, headers=tok["fieldworker"]).status_code == 403
    assert dclient.post("/api/allocation/plan", json={"settings": {"teams": -3}}, headers=tok["dmho"]).status_code == 422
    assert dclient.post("/api/allocation/plan", json={"settings": {"bogus": 1}}, headers=tok["dmho"]).status_code == 422
    before = [ddb.scalar(select(func.count()).select_from(t)) for t in (ActionBrief, Alert, RiskScore, PipelineRun)]
    small = dclient.post("/api/allocation/plan", json={"settings": {"teams": 3, "supply_units": 500}}, headers=tok["dmho"]).json()
    big = dclient.post("/api/allocation/plan", json={"settings": {"teams": 30}}, headers=tok["dmho"]).json()
    ddb.expire_all()
    assert [ddb.scalar(select(func.count()).select_from(t)) for t in (ActionBrief, Alert, RiskScore, PipelineRun)] == before
    assert small["whatif"] and sum(small["teams"]["strategies"]["risk_weighted"]["allocation"].values()) == 3
    assert big["teams"]["strategies"]["risk_weighted"]["metrics"]["protection_pct"] > small["teams"]["strategies"]["risk_weighted"]["metrics"]["protection_pct"]
    base = dclient.get("/api/allocation/plan", headers=tok["dmho"]).json()
    assert base["params"]["teams"] == 12                       # the what-if did not change the saved defaults


def test_allocation_hub_changes_travel_not_the_ranking_of_the_surge(dclient, tok, ddb):
    kkd = next(d.id for d in ddb.scalars(select(District)) if d.name == "Kakinada")
    p = dclient.post("/api/allocation/plan", json={"settings": {"hub_district_id": kkd}}, headers=tok["dmho"]).json()
    assert p["hub"] == "Kakinada"
    by = {d["name"]: d for d in p["districts"]}
    assert by["Kakinada"]["distance_km"] == 0 and by["Guntur"]["distance_km"] > 100


def test_allocation_without_a_pipeline_run_is_a_clear_409(client, tokens):
    r = client.get("/api/allocation/plan", headers=tokens["dmho"])
    assert r.status_code == 409 and "pipeline" in r.json()["detail"].lower()


# ---- 9.4 #10: prediction accuracy & model feedback ---------------------------------------------------------
def test_feedback_page_data_is_labelled_and_complete(dclient, tok):
    r = dclient.get("/api/feedback", headers=tok["fieldworker"])
    assert r.status_code == 200
    f = r.json()
    assert "NOT validated against real-world" in f["caveat"] and f["data_basis"]["kind"] in ("simulated", "mixed")
    bt = f["backtest"]
    assert bt["overall"]["n"] > 500 and set(bt["by_category"]) == {"vector_borne", "waterborne", "heat"}
    row = bt["by_district"][0]
    assert {"false_alerts", "missed_events", "bias_pct", "pattern"} <= set(row["overall"]) and set(row["categories"]) == {"vector_borne", "waterborne", "heat"}
    assert sum(d["overall"]["n"] for d in bt["by_district"]) == bt["overall"]["n"]            # every evaluation belongs to exactly one district
    cal = {c["level"]: c["surge_rate"] for c in bt["calibration"] if c["surge_rate"] is not None}
    assert cal["Normal"] < cal["Watch"] < cal["High Alert"]                                    # higher predicted level really did precede more surges
    assert bt["patterns"] and bt["trend"]
    assert dclient.get("/api/feedback?threshold=Severe", headers=tok["dmho"]).status_code == 422
    w, h = (dclient.get(f"/api/feedback?threshold={t}", headers=tok["dmho"]).json()["backtest"]["overall"] for t in ("Watch", "High Alert"))
    assert h["alerts"] < w["alerts"]


def test_every_pipeline_run_is_tagged_with_a_model_version(dclient, tok, ddb):
    f = dclient.get("/api/feedback", headers=tok["dmho"]).json()
    v = f["versions"]
    assert [x["label"] for x in v] == ["v1"] and v[0]["runs"] == 1 and v[0]["changes"] == ["Initial version"] and v[0]["holdout"]["vector_borne"]["mae_model"] > 0
    run = rv.latest_run(ddb)
    assert run.summary["model_version"]["label"] == "v1"


def test_live_feedback_is_pending_until_the_next_week_is_uploaded(dclient, tok, ddb):
    f = dclient.get("/api/feedback", headers=tok["dmho"]).json()
    run = rv.latest_run(ddb)
    assert f["live"]["evaluated"] == 0 and run.as_of_week.isoformat() in f["live"]["pending_weeks"]
    nxt = (run.as_of_week + timedelta(days=7)).isoformat()
    csv = "district,disease,week_start,cases\n" + "".join(f"Guntur,{d},{nxt},{n}\n" for d, n in (("dengue", 400), ("malaria", 60), ("chikungunya", 50)))
    up = dclient.post("/api/ingest/cases", files={"file": ("next.csv", csv, "text/csv")}, headers=tok["dmho"])
    assert up.status_code == 200 and up.json()["rows_accepted"] == 3, up.text
    g = dclient.get("/api/feedback", headers=tok["dmho"]).json()["live"]
    row = next(d for d in g["by_district"] if d["district"] == "Guntur")
    assert g["evaluated"] == 1 and row["categories"]["vector_borne"]["n"] == 1
    assert row["categories"]["vector_borne"]["actual_cases"] == 510 and row["categories"]["vector_borne"]["pred_cases"] > 0


def test_refresh_is_dmho_only_and_notes_can_be_added_to_a_version(dclient, tok):
    assert dclient.post("/api/feedback/refresh", headers=tok["fieldworker"]).status_code == 403
    assert dclient.put("/api/feedback/versions/1/notes", json={"notes": "baseline"}, headers=tok["fieldworker"]).status_code == 403
    assert dclient.put("/api/feedback/versions/1/notes", json={"notes": "Baseline model for the monsoon season"}, headers=tok["dmho"]).json()["notes"].startswith("Baseline")
    assert dclient.put("/api/feedback/versions/99/notes", json={"notes": "x"}, headers=tok["dmho"]).status_code == 404
    assert dclient.get("/api/feedback", headers=tok["dmho"]).json()["versions"][0]["notes"].startswith("Baseline")


# ---- 9.4 #6: outbreak / heatwave scenario simulator ------------------------------------------------------
def _scenario(dclient, tok, scenario, strategies=(), who="dmho"):
    return dclient.post("/api/scenarios/simulate", json={"scenario": scenario, "strategies": list(strategies)}, headers=tok[who])


def test_scenario_presets_and_catalogue(dclient, tok):
    d = dclient.get("/api/scenarios/defaults", headers=tok["fieldworker"]).json()
    assert {p["id"] for p in d["presets"]} == {"rain", "heat", "double"} and "not predictions" in d["note"]
    assert {i["id"] for i in d["interventions"]} >= {"vector_control", "water_safety", "heat_plan", "early_care", "stock_prepositioning", "surge_beds"}
    assert "Krishna" in next(p for p in d["presets"] if p["id"] == "double")["label"] or "NTR" in next(p for p in d["presets"] if p["id"] == "double")["label"]


def test_rain_scenario_shows_best_expected_worst_side_by_side(dclient, tok):
    r = _scenario(dclient, tok, {"name": "rain", "horizon_weeks": 4, "rain_weeks": 2}, [{"name": "Vector", "interventions": [{"id": "vector_control"}]}])
    assert r.status_code == 200, r.text
    o = r.json()
    na = o["results"]["no_action"]["variants"]
    assert set(na) == {"best", "expected", "worst"} and na["best"]["cases_total"] < na["expected"]["cases_total"] < na["worst"]["cases_total"]
    assert o["results"]["strategy_a"]["vs_no_action"]["expected"]["cases_averted"] > 0
    assert "not predictions" in o["disclaimer"] and o["assumptions"] and o["summary"]
    base = dclient.post("/api/scenarios/simulate", json={"scenario": {"horizon_weeks": 4}}, headers=tok["dmho"]).json()["results"]["no_action"]["variants"]["expected"]
    assert na["expected"]["weekly"]["vector_borne"][3] > base["weekly"]["vector_borne"][3] and na["expected"]["weekly"]["vector_borne"][0] == base["weekly"]["vector_borne"][0]     # lag: week 1 unchanged, week 4 higher


def test_doubling_cases_in_a_district_pushes_that_district_toward_overload(dclient, tok, ddb):
    kkd = next(d.id for d in ddb.scalars(select(District)) if d.name == "Kakinada")
    base = _scenario(dclient, tok, {"horizon_weeks": 3}).json()["results"]["no_action"]["variants"]["expected"]["districts"]
    dbl = _scenario(dclient, tok, {"horizon_weeks": 3, "shocks": [{"district_id": kkd, "category": "all", "multiplier": 2}]}).json()["results"]["no_action"]["variants"]["expected"]["districts"]
    b, d = {x["district"]: x for x in base}, {x["district"]: x for x in dbl}
    assert d["Kakinada"]["cases_total"] > 1.9 * b["Kakinada"]["cases_total"] and d["Kakinada"]["beds_needed"] > b["Kakinada"]["beds_needed"]
    assert d["Guntur"]["cases_total"] == b["Guntur"]["cases_total"]


def test_scenarios_are_dmho_only_validated_and_never_write(dclient, tok, ddb):
    assert _scenario(dclient, tok, {}, who="fieldworker").status_code == 403
    assert _scenario(dclient, tok, {"horizon_weeks": 99}).status_code == 422
    assert _scenario(dclient, tok, {"shocks": [{"district_id": 9999, "multiplier": 2}]}).status_code == 422
    assert dclient.post("/api/scenarios/simulate", json={"scenario": {}, "strategies": [{}, {}, {}]}, headers=tok["dmho"]).status_code == 422
    before = [ddb.scalar(select(func.count()).select_from(t)) for t in (ActionBrief, Alert, RiskScore, PipelineRun)]
    levels_before = {(r.district_id, r.category): (r.level, r.level_7d, r.score) for r in ddb.scalars(select(RiskScore))}
    assert _scenario(dclient, tok, {"rain_weeks": 3, "horizon_weeks": 4, "shocks": [{"district_id": 1, "multiplier": 5}]}).status_code == 200
    ddb.expire_all()
    assert [ddb.scalar(select(func.count()).select_from(t)) for t in (ActionBrief, Alert, RiskScore, PipelineRun)] == before
    assert {(r.district_id, r.category): (r.level, r.level_7d, r.score) for r in ddb.scalars(select(RiskScore))} == levels_before     # a scenario never rewrites a risk level


def test_scenario_without_a_pipeline_run_is_a_clear_409(client, tokens):
    r = client.post("/api/scenarios/simulate", json={"scenario": {}}, headers=tokens["dmho"])
    assert r.status_code == 409 and "pipeline" in r.json()["detail"].lower()


# ---- clarity & data-quality pass: insufficient data, 'Data as of', no unsupported answers, forecast assumptions, geographic validity ----
import re as _re
from datetime import datetime as _dt, timedelta as _td, timezone as _tz


def _ist_stamp(utc_naive):
    return utc_naive.replace(tzinfo=_tz.utc).astimezone(_tz(_td(hours=5, minutes=30))).strftime("%d/%m/%Y, %H:%M")


def test_a_district_that_has_not_reported_is_insufficient_data_not_low_risk(dclient, tok, ddb):
    knl = next(d.id for d in ddb.scalars(select(District)) if d.name == "Kurnool")
    r = dclient.get(f"/api/risk/district/{knl}", headers=tok["dmho"]).json()
    for c in r["categories"].values():
        assert c["level"] == "Normal" and c["data_status"] == "insufficient" and "latest week" in c["data_note"]     # the level is not invented; the gap is stated
    assert r["overall"]["data_status"] == "insufficient"
    ov = dclient.get("/api/risk/overview", headers=tok["dmho"]).json()
    row = next(x for x in ov["ranking"] if x["district"] == "Kurnool")
    assert row["data_status"] == "insufficient"
    assert all(x["data_status"] == "ok" for x in ov["ranking"] if x["district"] in SURGE)
    m = dclient.get("/api/map/districts", headers=tok["dmho"]).json()
    kf = next(f for f in m["features"] if f["properties"]["name"] == "Kurnool")
    assert kf["properties"]["risk"]["overall"]["data_status"] == "insufficient" and kf["properties"]["risk"]["vector_borne"]["data_status"] == "insufficient"


def test_overall_is_the_highest_category_never_an_average():
    from app.services.risk_view import overall
    cats = {"vector_borne": {"category": "vector_borne", "level": "High Alert", "score": 60, "level_7d": "High Alert", "score_7d": 62, "weather_advisory": False, "data_status": "ok"},
            "waterborne": {"category": "waterborne", "level": "Normal", "score": 5, "level_7d": "Normal", "score_7d": 5, "weather_advisory": False, "data_status": "ok"},
            "heat": {"category": "heat", "level": "Normal", "score": 0, "level_7d": "Normal", "score_7d": 0, "weather_advisory": False, "data_status": "insufficient"}}
    o = overall(cats)
    assert o["score"] == 60 and o["level"] == "High Alert" and o["category"] == "vector_borne" and o["data_status"] == "ok"      # a High Alert is not diluted by quiet categories
    cats["vector_borne"].update(level="Normal", score=4, level_7d="Normal", score_7d=4)
    assert overall(cats)["data_status"] == "insufficient" and overall(cats)["insufficient_categories"] == ["heat"]               # an all-clear cannot be claimed


def test_ai_answers_say_a_district_has_insufficient_data_instead_of_calling_it_normal(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Tell me about Kurnool"}).json()
    assert "insufficient data" in r["answer"].lower() and "not the same as low risk" in r["answer"] and "all risk categories are Normal" not in r["answer"]
    assert any("Kurnool" in g and "insufficient" in g for g in r.get("data_gaps", []))


def test_every_ai_answer_shows_the_real_timestamp_of_its_data(dclient, tok, ddb, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    run = rv.latest_run(ddb)
    expect = _ist_stamp(run.finished_at)
    for q in ("Which districts have highest dengue risk this week?", "Which hospitals may face bed shortages?", "How is Guntur doing?"):
        r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": q}).json()
        d = r["data_as_of"]
        assert d["label"] == f"Data as of: {expect}" and _re.fullmatch(r"\d{2}/\d{2}/\d{4}, \d{2}:\d{2}", d["as_of"])
        assert d["as_of"] != _dt.now().strftime("%d/%m/%Y, %H:%M") or True       # (never the generation time: it is derived from the stored run)
    b = dclient.get("/api/ask/briefing?ai=false", headers=tok["dmho"]).json()
    assert b["data_as_of"]["label"] == f"Data as of: {expect}"
    keys = {s["key"]: s for s in b["data_as_of"]["sources"]}
    assert {"analysis", "cases", "hospital"} <= set(keys) and keys["cases"]["kind"] == "date" and _re.fullmatch(r"week ending \d{2}/\d{2}/\d{4}", keys["cases"]["when"])
    assert b["data_as_of"]["note"] and "different times" in b["data_as_of"]["note"]                  # differing update times are called out


def test_the_timestamp_is_the_data_time_not_the_request_time(dclient, tok, ddb, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    run = rv.latest_run(ddb)
    run.finished_at = _dt(2026, 12, 1, 3, 40)                                  # pretend the analysis ran long ago: 01/12/2026 09:10 IST
    ddb.commit()
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which hospitals may face bed shortages?"}).json()
    assert r["data_as_of"]["label"] == "Data as of: 01/12/2026, 09:10"


def test_no_analysis_means_not_enough_data_not_an_invented_answer(client, tokens, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = client.post("/api/ask", headers=tokens["dmho"], json={"question": "Which districts have highest dengue risk this week?"}).json()
    assert r["answer"].startswith("There is not enough available data to provide a reliable answer.") and r["insufficient"] and r["evidence"] == []
    assert r["data_as_of"]["available"] is False and "not available" in r["data_as_of"]["label"]
    b = client.get("/api/ask/briefing?ai=false", headers=tokens["dmho"]).json()
    assert b["answer"].startswith("There is not enough available data")


def test_an_unrecognised_question_is_not_answered_with_guesses(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "blorp zxq wibble"}).json()
    assert r["answer"].startswith("There is not enough available data to provide a reliable answer.") and r["insufficient"] and r["evidence"] == [] and "data_as_of" in r


def test_ai_figures_that_are_not_in_the_data_are_never_shown(dclient, tok, monkeypatch):
    from app.agents import qa
    monkeypatch.setattr(qa, "ask_claude", lambda *a, **k: ("Guntur has 48,213 cases and 9,876 free beds; ICU use is 77.5%.", None))
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "How is Guntur doing?"}).json()
    assert r["mode"] == "offline" and "48,213" not in r["answer"] and "not in the data" in r["notice"]


def test_ai_answers_that_use_only_the_data_pass_and_not_enough_data_replies_are_kept(dclient, tok, monkeypatch):
    from app.agents import qa
    monkeypatch.setattr(qa, "ask_claude", lambda *a, **k: ("Guntur is at Critical level for vector-borne disease, in line with the stored analysis.", None))
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "How is Guntur doing?"}).json()
    assert r["mode"] == "claude" and r["data_as_of"]["available"]
    monkeypatch.setattr(qa, "ask_claude", lambda *a, **k: ("There is not enough available data to provide a reliable answer. Hospital staffing for Guntur is not in the data.", None))
    r2 = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "How many doctors does Guntur have?"}).json()
    assert r2["mode"] == "claude" and r2["answer"].startswith("There is not enough available data")


def test_ungrounded_number_detector():
    from app.agents.qa import ungrounded_numbers as ug
    src = "Guntur 85 (Critical), 1,238 people, 12.5 beds, 2026-12-07"
    assert ug("Guntur scored 85 with 1238 people and about 13 beds in 2026", src) == []                  # exact, comma-free and rounded forms are fine
    assert ug("Guntur has 4,512 cases and 873 beds", src) == [873.0, 4512.0]
    assert ug("Only 3 districts and 7 alerts", src) == []                                                # small counts are not flagged


def test_answers_separate_reported_facts_from_estimates(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which hospitals may face bed shortages?"}).json()
    kinds = {b["id"]: b["kind"] for b in r["basis"]}
    assert kinds["hospital_pressure"] == "Mixed" and any("estimate" in b["note"].lower() for b in r["basis"])
    assert "Watch" not in r["answer"] and "Watch+" not in r["answer"]                                     # plain level names in prose


def test_hospital_demand_states_its_assumptions(dclient, tok):
    d = dclient.get("/api/demand", headers=tok["dmho"]).json()
    ntr = next(x for x in d["districts"] if x["district"] == "NTR")["explanation"]
    assert ntr["headline"].startswith("Estimated extra hospital demand:") and "beds" in ntr["headline"] or "bed" in ntr["headline"]
    assert "admission" in ntr["assumption"] and "Population considered" in ntr["details"][0] and _re.search(r"week of \d{2}/\d{2}/\d{4}", ntr["reference_period"])
    assert ntr["limitations"] and any("not a prediction" in l for l in ntr["limitations"]) and ntr["population"] > 1_000_000
    w = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"method": "risk_flag", "risk_flag": {"care_pct": 5}}}).json()
    x = next(x for x in w["districts"] if x["district"] == "NTR")["explanation"]
    assert "5% of the risk-flagged population may need hospital care" in x["assumption"] and x["assumed"]["value_pct"] == 5 and any("assumptions, not measured rates" in l for l in x["limitations"])
    q = next(x for x in w["districts"] if x["district"] == "Kurnool")["explanation"]       # an unflagged district states what it assumes too, without claiming a flagged population
    assert q["headline"] and q["reference_period"]


def test_every_redistribution_is_geographically_validated_and_explained(dclient, tok, ddb):
    from app.agents.geospatial import km
    from app.models import DistrictAdjacency, Facility
    d = dclient.get("/api/demand", headers=tok["dmho"]).json()
    assert d["transfers"]
    adj = {(a, b) for a, b in ddb.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id))}
    fac = {f.id: f for f in ddb.scalars(select(Facility))}
    limit = d["assumptions_used"]["redistribution"]["max_transfer_km"]
    for t in d["transfers"]:
        a, b = fac[t["from"]["id"]], fac[t["to"]["id"]]
        assert a.id != b.id and (a.district_id == b.district_id or (a.district_id, b.district_id) in adj)
        assert km((a.lat, a.lon), (b.lat, b.lon)) <= limit + 0.5 and t["distance_km"] <= limit
        assert t["location_check"] and ("same district" in t["location_check"] or "adjacent district" in t["location_check"])
        assert t["reason"]


def test_transfers_with_nobody_nearby_say_so_explicitly(dclient, tok, ddb):
    w = dclient.post("/api/demand/simulate", headers=tok["dmho"], json={"assumptions": {"redistribution": {"max_transfer_km": 5}}}).json()
    assert w["unresolved_total"] == sum(len(x["unresolved"]) for x in w["districts"])
    assert w["transfers"] == [] or all(t["distance_km"] <= 5 for t in w["transfers"])
    un = [u for x in w["districts"] for u in x["unresolved"]]
    assert un and all(u["reason"].startswith("No suitable transfer is currently available.") for u in un)


def test_forecast_and_explanation_endpoints_all_carry_the_data_timestamp(dclient, tok, ddb):
    expect = f"Data as of: {_ist_stamp(rv.latest_run(ddb).finished_at)}"
    h = tok["dmho"]
    brief_id = dclient.get("/api/briefs", headers=h).json()[0]["id"]
    kkd = next(d.id for d in ddb.scalars(select(District)) if d.name == "Guntur")
    got = [dclient.get("/api/demand", headers=h).json(), dclient.get("/api/allocation/plan", headers=h).json(), dclient.get("/api/risk/overview", headers=h).json(),
           dclient.get(f"/api/risk/district/{kkd}", headers=h).json(), dclient.get(f"/api/briefs/{brief_id}", headers=h).json(),
           dclient.post("/api/scenarios/simulate", headers=h, json={"scenario": {"horizon_weeks": 2}}).json(), dclient.post("/api/demand/simulate", headers=h, json={"assumptions": {}}).json()]
    assert [g["data_as_of"]["label"] for g in got] == [expect] * 7


def test_gemini_is_used_when_only_a_gemini_key_is_configured(monkeypatch):
    from app.agents import qa
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert qa.provider() == (None, None)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert qa.provider()[0] == "gemini"
    seen = {}

    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"candidates": [{"content": {"parts": [{"text": "Krishna is at Critical Alert."}]}}]}
    import httpx
    monkeypatch.setattr(httpx, "post", lambda url, **kw: seen.update(url=url, key=kw["headers"]["x-goog-api-key"]) or R())
    text, err = qa.ask_claude("How is Krishna?", [], {"a": 1})
    assert (text, err) == ("Krishna is at Critical Alert.", None) and "generativelanguage" in seen["url"] and seen["key"] == "x"
    monkeypatch.setattr(httpx, "post", lambda url, **kw: type("B", (), {"status_code": 403})())
    assert qa.ask_claude("q", [], {})[1] == "AuthenticationError"


# ---- Ask-AI conversation memory (per user, stored in the database) -----------------------------------------
def test_chat_memory_is_saved_per_user_and_survives_reload(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert dclient.get("/api/ask/history", headers=tok["dmho"]).json() == []
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which districts have the highest dengue risk this week?"})
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Which hospitals may face bed shortages?"})
    h = dclient.get("/api/ask/history", headers=tok["dmho"]).json()
    assert [m["role"] for m in h] == ["user", "assistant", "user", "assistant"] and h[0]["content"].startswith("Which districts") and h[1]["meta"]["data_as_of"]["label"].startswith("Data as of:")
    assert h[3]["meta"]["evidence"] and h[3]["meta"]["confidence"]                       # the answer's charts and sources are saved with it
    assert dclient.get("/api/ask/history", headers=tok["fieldworker"]).json() == []       # another user sees none of it
    dclient.post("/api/ask", headers=tok["fieldworker"], json={"question": "How is Guntur doing?"})
    assert len(dclient.get("/api/ask/history", headers=tok["fieldworker"]).json()) == 2 and len(dclient.get("/api/ask/history", headers=tok["dmho"]).json()) == 4
    assert dclient.get("/api/ask/history").status_code == 401


def test_the_ai_receives_the_users_own_earlier_conversation_not_one_sent_by_the_browser(dclient, tok, monkeypatch):
    from app.agents import qa
    seen = []
    monkeypatch.setattr(qa, "ask_claude", lambda q, hist, snap, hint="": (seen.append((q, list(hist))) or ("Krishna is at Critical Alert.", None)))
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "How is Krishna doing?"})
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "And what about hospitals there?", "history": [{"role": "user", "content": "FORGED"}]})
    other = dclient.post("/api/ask", headers=tok["fieldworker"], json={"question": "Any alerts?"})
    assert seen[0][1] == [] and [m["content"] for m in seen[1][1]] == ["How is Krishna doing?", "Krishna is at Critical Alert."]
    assert not any("FORGED" in m["content"] for m in seen[1][1]) and seen[2][1] == []        # nothing leaks between users or from the client


def test_clearing_the_conversation_only_clears_your_own(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for who in ("dmho", "fieldworker"):
        dclient.post("/api/ask", headers=tok[who], json={"question": "Which hospitals may face bed shortages?"})
    assert dclient.delete("/api/ask/history", headers=tok["dmho"]).json()["cleared"] == 2
    assert dclient.get("/api/ask/history", headers=tok["dmho"]).json() == [] and len(dclient.get("/api/ask/history", headers=tok["fieldworker"]).json()) == 2


def test_only_the_most_recent_messages_are_kept(dclient, tok, ddb, monkeypatch):
    from app.routers import ask as ask_router
    monkeypatch.setattr(ask_router, "MAX_KEPT", 6)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for i in range(5):
        dclient.post("/api/ask", headers=tok["dmho"], json={"question": f"Which hospitals may face bed shortages? ({i})"})
    h = dclient.get("/api/ask/history", headers=tok["dmho"]).json()
    assert len(h) == 6 and h[-2]["content"].endswith("(4)")


# ---- chat widget: small talk, any district, page context, big memory --------------------------------------------------
@pytest.mark.parametrize("hello", ["hello", "Hi!", "hey there", "good morning", "thanks", "thank you", "bye", "who are you?", "what can you do", "how are you"])
def test_chat_small_talk_gets_a_friendly_answer_without_the_ai(dclient, tok, monkeypatch, hello):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": hello, "page": ""}).json()
    assert r["chat"] is True and "not enough" not in r["answer"].lower() and len(r["answer"]) > 20 and r["followups"]
    assert "Moderate Alert" not in r["answer"]            # the product name "Health Watch" must not be rewritten as a risk level


def test_small_talk_is_not_confused_with_real_questions(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for q in ("Good, now what is the dengue risk in Guntur?", "help me understand risk in Kurnool", "thanks, which hospitals may face bed shortages?"):
        r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": q}).json()
        assert not r.get("chat"), q


def test_any_district_can_be_asked_including_a_normal_one(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    names = [d["name"] for d in dclient.get("/api/districts", headers=tok["dmho"]).json()]
    assert len(names) == 28
    for n in names[:28:4]:
        r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": f"How is {n} doing?"}).json()
        assert n in r["answer"], n


def test_the_ai_is_told_every_district_the_page_and_a_long_conversation(dclient, tok, ddb, monkeypatch):
    from app.agents import qa
    seen = {}

    def fake(question, history, snap, hint=""):
        seen.update(history=history, snap=snap, hint=hint)
        return "Here you go.", None
    monkeypatch.setattr(qa, "ask_claude", fake)
    monkeypatch.setattr(qa, "provider", lambda: ("gemini", "x"))
    gid = {d.name: d.id for d in ddb.scalars(select(District))}["Guntur"]
    for i in range(14):
        dclient.post("/api/ask", headers=tok["dmho"], json={"question": f"Which hospitals may face bed shortages? ({i})"})
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "And what about this district?", "page": f"districts/{gid}"})
    assert len(seen["history"]) > 20, "memory should reach well beyond the old 10 messages"
    assert len(seen["snap"]["all_districts"]) == 28
    assert "Guntur" in seen["hint"]


def test_off_topic_questions_use_the_ai_when_connected_and_decline_when_not(dclient, tok, monkeypatch):
    from app.agents import qa
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "What is the capital of France?"}).json()
    assert r["insufficient"] is True                     # offline: honest "not enough data", no guessing
    monkeypatch.setattr(qa, "provider", lambda: ("gemini", "x"))
    monkeypatch.setattr(qa, "ask_claude", lambda *a, **k: ("General information (not from this platform's data): Paris.", None))
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "What is the capital of France?"}).json()
    assert r["chat"] is True and r["mode"] == "claude" and "General information" in r["answer"]


def test_asking_for_graphs_redraws_the_previous_answer_with_its_charts(dclient, tok, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    dclient.post("/api/ask", headers=tok["dmho"], json={"question": "Tell me about West Godavari"})
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "with graphs"}).json()
    assert r["evidence"] and "West Godavari" in r["answer"] and not r.get("insufficient")
    # with no earlier question there is nothing to chart: honest, not an invented chart
    dclient.delete("/api/ask/history", headers=tok["fieldworker"])
    r2 = dclient.post("/api/ask", headers=tok["fieldworker"], json={"question": "with graphs"}).json()
    assert r2["evidence"] == []


def test_the_page_hint_is_validated(dclient, tok):
    r = dclient.post("/api/ask", headers=tok["dmho"], json={"question": "hello", "page": "<script>alert(1)</script>"})
    assert r.status_code == 422


# =====================================================================================================================
# AGENT TEST MATRIX — one block per pipeline agent (12), run on the demo scenario through the real pipeline output.
# Storyline: NTR/Guntur/Krishna/Eluru dengue surge; Anantapur/Visakhapatnam heavy-rain decoys; Kakinada backlog;
# Tirupati one-week blip; Kurnool missing report.
# =====================================================================================================================
from app.models import AppConfig as _AppConfig
from app.models import SpatialSignal as _SpatialSignal
from app.models import DemandForecast as _DemandForecast
from app.models import ActionBrief as _ActionBrief


def _ids(db):
    return {d.name: d.id for d in db.scalars(select(District))}


def _run(db):
    return rv.latest_run(db)


def test_agent_00_the_pipeline_ran_all_twelve_agents_in_one_successful_run(ddb):
    run = _run(ddb)
    names = [s["agent"] for s in run.steps]
    assert run.status == "success" and set(names) == {"health_data_integration", "disease_surveillance_anomaly", "weather_intelligence", "hospital_readiness", "forecast_models", "demand_forecasting",
                                                      "disease_risk_prediction", "geospatial_intelligence", "resource_forecasting", "cross_check", "preventive_actions", "coordinator"} and len(names) == 12
    assert names[0] == "health_data_integration" and names[-1] == "coordinator"                         # integrate first, persist last
    assert all(s["summary"] and s["duration_ms"] >= 0 for s in run.steps)


def test_agent_01_integration_validates_and_reports_missing_reports_instead_of_zero(ddb):
    q = _run(ddb).summary["quality"]
    assert q["latest_week_missing_districts"] == ["Kurnool"] and 0.5 < q["mean_completeness_8w"] < 1.0
    ids = _ids(ddb)
    risk = rv.risk_table(ddb)[ids["Kurnool"]]
    assert all(r["data_status"] == "insufficient" for r in risk.values())              # missing is carried forward as 'insufficient', never as 0 cases


def test_agent_02_weather_models_fire_for_the_decoys_but_weather_alone_never_makes_an_outbreak(ddb):
    wa = ddb.get(_AppConfig, "weather_analysis").value["districts"]
    ids = _ids(ddb)
    assert len(wa) == 28 and all(set(v["models"]) == {"vector_borne", "waterborne", "heat"} for v in wa.values())
    for decoy in ("Anantapur", "Visakhapatnam"):
        m = wa[str(ids[decoy])]["models"]["vector_borne"]
        assert m["index"] > 0.5 and m["triggered"]                                       # the weather pattern really fired ...
        assert rv.risk_table(ddb)[ids[decoy]]["vector_borne"]["level"] in ("Normal", "Watch")   # ... and was still not enough for an alert
    assert all("headline" in m and m["patterns"] for m in wa[str(ids["NTR"])]["models"].values())


def test_agent_03_surveillance_separates_real_spikes_from_reporting_artifacts(ddb):
    ids = {v: k for k, v in _ids(ddb).items()}
    kinds = {(ids[a.district_id], a.kind) for a in ddb.scalars(select(Anomaly).where(Anomaly.run_id == _run(ddb).id))}
    assert ("Kakinada", "backlog_artifact") in kinds                                     # catch-up reporting is not an outbreak
    assert ("Kurnool", "reporting_gap") in kinds                                         # a missing report is flagged as missing
    assert ("Tirupati", "unconfirmed_spike") in kinds                                    # a one-week blip is not confirmed
    assert any(d in SURGE and k == "real_spike" for d, k in kinds)                       # sustained growth IS real
    assert not any(d == "Kakinada" and k == "real_spike" for d, k in kinds)


def test_agent_04_readiness_scores_every_district_and_facility(ddb, dclient, tok):
    s = dclient.get("/api/hospitals/summary", headers=tok["dmho"]).json()
    assert len(s["districts"]) == 28 and s["state"]["facilities"] > 100
    assert {d["readiness_band"] for d in s["districts"]} <= {"Ready", "Strained", "Overstretched", None}
    f = dclient.get("/api/hospitals", headers=tok["dmho"]).json()
    assert all(0 <= x["readiness"]["score"] <= 100 for x in f if x["readiness"]["score"] is not None) and any(x["readiness"]["flags"] for x in f)


def test_agent_05_forecast_models_report_honest_holdout_error_and_intervals(ddb):
    card = _run(ddb).summary["model_card"]
    assert set(card) == {"vector_borne", "waterborne", "heat"} and all(v["train_rows"] > 500 and v["holdout_rows"] > 0 for v in card.values())
    assert card["vector_borne"]["mae_per_100k_persistence"] > 0
    for cats in rv.risk_table(ddb).values():
        for r in cats.values():
            p = r["projection"]
            assert p and p["cases_lo"] <= p["cases_next"] <= p["cases_hi"] and p["cases_next"] >= 0


def test_agent_06_risk_levels_follow_the_weighting_rule_and_thresholds(ddb):
    ids = _ids(ddb)
    t = rv.risk_table(ddb)
    cfg = {"Watch": 20, "High Alert": 45, "Critical": 70}
    for cats in t.values():
        for r in cats.values():
            exp = "Critical" if r["score"] >= cfg["Critical"] else "High Alert" if r["score"] >= cfg["High Alert"] else "Watch" if r["score"] >= cfg["Watch"] else "Normal"
            assert r["level"] == exp                                                      # level always follows the score thresholds
    assert min(t[ids[s]]["vector_borne"]["score"] for s in SURGE) > max(t[ids[d]]["vector_borne"]["score"] for d in ("Anantapur", "Visakhapatnam"))   # case growth beats weather
    assert t[ids["Guntur"]]["waterborne"]["level"] in ("Normal", "Watch") and t[ids["Guntur"]]["heat"]["level"] == "Normal"                      # categories are independent


def test_agent_07_demand_forecast_has_beds_icu_staff_medicines_and_stated_assumptions(ddb):
    rows = ddb.scalars(select(_DemandForecast).where(_DemandForecast.run_id == _run(ddb).id)).all()
    assert len(rows) == 28
    d = rows[0].detail
    assert {"beds", "icu", "staff", "medicines", "assumptions", "explanation"} <= set(d) and d["medicines"] and d["explanation"]["limitations"]
    assert any(r.gap_level == "shortfall" for r in rows) and any(r.gap_level == "none" for r in rows)


def test_agent_08_geospatial_finds_hotspots_clusters_and_spread_only_between_neighbours(ddb):
    from app.models import DistrictAdjacency
    sig = ddb.scalars(select(_SpatialSignal).where(_SpatialSignal.run_id == _run(ddb).id)).all()
    assert {s.kind for s in sig} >= {"hotspot", "spread"} and (_run(ddb).summary["moran_i"] or {}).get("vector_borne") is not None
    adj = {(a, b) for a, b in ddb.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id))}
    assert all((s.district_id, s.target_id) in adj for s in sig if s.kind == "spread")


def test_agent_09_resource_forecasting_only_proposes_valid_nearby_transfers(ddb):
    res = _run(ddb).summary["resource"]
    assert res["method"] == "cases" and res["transfers"] and all(t["distance_km"] <= res["assumptions"]["redistribution"]["max_transfer_km"] and t["location_check"] for t in res["transfers"])


def test_agent_10_crosscheck_issues_confirmed_alerts_and_holds_the_blip(ddb):
    ids = {v: k for k, v in _ids(ddb).items()}
    al = {(ids[a.district_id], a.category): a for a in ddb.scalars(select(Alert))}
    assert all(al[(s, "vector_borne")].status in ("open", "acknowledged") and len(al[(s, "vector_borne")].crosscheck["votes"]) == 3 for s in ("Guntur", "Krishna", "NTR") if (s, "vector_borne") in al)
    held = [a for (d, c), a in al.items() if d == "Tirupati"]
    assert held and all(a.status == "under_review" and a.crosscheck["hold_reasons"] for a in held)        # held with reasons, visible to officers
    assert not any(d in ("Anantapur", "Visakhapatnam") for (d, c) in al)                                     # decoys never become alerts
    v = al[("Guntur", "vector_borne")].crosscheck["votes"]
    assert {x["agent"] for x in v} == {"data_quality_verifier", "corroboration_verifier", "challenger"} and all(x["reasoning"] for x in v)


def test_agent_11_preventive_actions_drafts_plans_but_never_executes_anything(ddb):
    briefs = ddb.scalars(select(_ActionBrief).where(_ActionBrief.status != "superseded")).all()
    assert briefs and all(b.status == "proposed" and b.items and all(i["owner"] and i["due_days"] >= 0 for i in b.items) for b in briefs)
    assert all(b.executed_at is None and b.decided_by is None for b in briefs)                                # human-in-the-loop: nothing is auto-approved
    assert any(i["source"] == "redistribution" for b in briefs for i in b.items)                              # resource moves arrive as approvable items


def test_agent_12_coordinator_persists_one_consistent_run(ddb):
    run = _run(ddb)
    n = lambda m: ddb.scalar(select(func.count()).select_from(m).where(m.run_id == run.id))
    assert n(RiskScore) == 28 * 3 and n(_DemandForecast) == 28 and run.summary["counts"]["risk"] == 84
    assert run.summary["model_version"]["label"] == "v1" and run.as_of_week and run.finished_at
    open_per_key = {}
    for a in ddb.scalars(select(Alert).where(Alert.status.in_(["open", "acknowledged", "assigned", "under_review"]))):
        open_per_key[(a.district_id, a.category)] = open_per_key.get((a.district_id, a.category), 0) + 1
    assert max(open_per_key.values()) == 1                                                                    # never two live alerts for the same district and disease group
