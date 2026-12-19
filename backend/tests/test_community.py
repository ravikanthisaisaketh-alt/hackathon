"""9.4 #11: citizen & community health reporting — public form, privacy, duplicates, routing, correlation with risk."""
import io
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.models import ActionEvent, Alert, CommunityReport, District, PipelineRun, RiskScore, utcnow
from app.services import community as cm


@pytest.fixture(autouse=True)
def _uploads(tmp_path, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "community_upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(get_settings(), "community_rate_limit", 1000)          # the throttle has its own test


def jpeg(w=64, h=48, exif=True):
    im = Image.new("RGB", (w, h), (30, 120, 60))
    buf = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "SecretCam"                      # camera make
        ex[0x8825] = {1: "N", 2: (16.0, 30.0, 0.0), 3: "E", 4: (80.0, 40.0, 0.0)}     # GPS IFD
        im.save(buf, "JPEG", exif=ex)
    else:
        im.save(buf, "JPEG")
    return buf.getvalue()


def post(client, headers=None, files=None, **f):
    data = {"type": "stagnant_water", **{k: v for k, v in f.items() if v is not None}}
    return client.post("/api/public/reports", data=data, files=files, headers=headers or {})


def district(db, name="Guntur"):
    return db.scalar(select(District).where(District.name == name))


def inside(d):
    """A point guaranteed inside the district (its anchor point)."""
    return {"lat": d.lat, "lon": d.lon}


def jitter(p, metres_north):
    return {"lat": p["lat"] + metres_north / 111_000.0, "lon": p["lon"]}


# ------------------------------------------------------------------ public form basics
def test_public_meta_needs_no_login_and_lists_the_three_hazards(client):
    m = client.get("/api/public/meta").json()
    assert {t["id"] for t in m["types"]} == {"stagnant_water", "mosquito_breeding", "heat_concern"} and len(m["districts"]) == 28 and "no names, phone" in m["privacy"].lower().replace("do not enter names, phone numbers", "no names, phone")


def test_manual_report_needs_district_and_area_and_is_pending_until_corroborated(client, db):
    g = district(db)
    assert post(client, type="stagnant_water").status_code == 422
    assert post(client, district_id=g.id).status_code == 422                       # area missing
    r = post(client, district_id=g.id, area="Ward 12 near the old bus stand")
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["reference"].startswith("EWS-")
    assert db.scalar(select(CommunityReport).where(CommunityReport.ref == r.json()["reference"])).location_basis == "manual"


def test_gps_inside_the_state_resolves_the_district_and_outside_is_refused(client, db):
    g = district(db)
    ok = post(client, **inside(g))
    assert ok.status_code == 200
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == ok.json()["reference"]))
    assert rep.district_id == g.id and rep.location_basis == "gps"
    assert post(client, lat=28.6, lon=77.2).status_code == 422                     # Delhi
    assert post(client, lat=95, lon=10).status_code == 422
    assert post(client, lat=16.3).status_code == 422                               # longitude missing


def test_gps_wins_over_a_wrong_manual_district(client, db):
    g, k = district(db, "Guntur"), district(db, "Kurnool")
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == post(client, district_id=k.id, **inside(g)).json()["reference"]))
    assert rep.district_id == g.id


def test_coordinates_are_stored_coarsely(client, db):
    g = district(db)
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == post(client, lat=g.lat + 0.0000123, lon=g.lon - 0.0000456).json()["reference"]))
    assert rep.lat == round(g.lat + 0.0000123, 4) and rep.lon == round(g.lon - 0.0000456, 4)


# ------------------------------------------------------------------ privacy: no personal or health data
@pytest.mark.parametrize("text", ["call me on 98765 43210", "mail ravi.k@example.com please", "my aadhaar 1234 5678 9012", "+91-9876543210", "UHID 4455"])
def test_personal_identifiers_are_rejected_not_stored(client, db, text):
    g = district(db)
    assert post(client, district_id=g.id, area="Ward 3", description=text).status_code == 422
    assert post(client, district_id=g.id, area=text).status_code == 422
    assert db.scalar(select(func.count()).select_from(CommunityReport)) == 0


def test_ordinary_descriptions_pass_and_are_cleaned(client, db):
    g = district(db)
    r = post(client, district_id=g.id, area="  Ward   12\n\t near\x00 temple ", description="Water has been standing in the drain for 5 days; lots of mosquitoes.")
    assert r.status_code == 200
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == r.json()["reference"]))
    assert rep.area == "Ward 12 near temple" and "5 days" in rep.description


def test_the_report_record_has_no_personal_or_health_fields():
    cols = {c.name for c in CommunityReport.__table__.columns}
    assert not cols & {"name", "phone", "email", "address", "patient", "age", "symptoms", "diagnosis", "aadhaar"}


def test_public_status_lookup_reveals_only_a_status_line(client, db):
    g = district(db)
    ref = post(client, district_id=g.id, area="Ward 1").json()["reference"]
    s = client.get(f"/api/public/reports/{ref}").json()
    assert set(s) == {"reference", "status", "status_label", "received"}
    assert client.get("/api/public/reports/EWS-NOPE00").status_code == 404


# ------------------------------------------------------------------ photos
def test_photo_is_re_encoded_without_exif_and_served_only_to_staff(client, db, tokens, tmp_path):
    g = district(db)
    raw = jpeg()
    assert b"SecretCam" in raw
    r = post(client, files={"photo": ("p.jpg", raw, "image/jpeg")}, **inside(g))
    assert r.status_code == 200 and r.json()["status"] == "validated"               # GPS + photo = 2 evidence points
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == r.json()["reference"]))
    stored = (tmp_path / "uploads" / rep.photo).read_bytes()
    assert b"SecretCam" not in stored and Image.open(io.BytesIO(stored)).getexif().get(0x8825) is None
    assert client.get(f"/api/community/reports/{rep.id}/photo").status_code == 401
    ok = client.get(f"/api/community/reports/{rep.id}/photo", headers=tokens["dmho"])
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg" and ok.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("name,blob,code", [("x.jpg", b"not an image at all", 422), ("x.svg", b"<svg onload=alert(1)/>", 422), ("x.jpg", b"GIF89a" + b"0" * 50, 422)])
def test_bad_photos_are_rejected(client, db, name, blob, code):
    g = district(db)
    assert post(client, district_id=g.id, area="Ward 1", files={"photo": (name, blob, "image/jpeg")}).status_code == code


def test_oversized_photo_is_rejected(client, db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "community_photo_max_bytes", 1000)
    g = district(db)
    assert post(client, district_id=g.id, area="Ward 1", files={"photo": ("big.jpg", jpeg(400, 400, exif=False), "image/jpeg")}).status_code == 413


def test_a_photo_cannot_escape_the_upload_directory(client, db, tokens):
    g = district(db)
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == post(client, files={"photo": ("../../etc/passwd", jpeg(), "image/jpeg")}, **inside(g)).json()["reference"]))
    assert "/" not in rep.photo and rep.photo == f"{rep.ref}.jpg"
    rep.photo = "../../../../etc/passwd"                                              # even a tampered row cannot read outside the folder
    db.commit()
    assert client.get(f"/api/community/reports/{rep.id}/photo", headers=tokens["dmho"]).status_code == 404


# ------------------------------------------------------------------ duplicates and corroboration
def test_a_second_independent_report_of_the_same_spot_is_a_confirmation_and_validates_it(client, db, monkeypatch):
    g = district(db)
    first = post(client, **inside(g)).json()
    assert first["status"] == "pending" and not first["duplicate"]
    monkeypatch.setattr(cm, "reporter_hash", lambda ip: "other-person")           # a different device
    second = post(client, **jitter(inside(g), 30)).json()                          # 30 m away: same puddle
    assert second["duplicate"] and "already reported" in second["message"]
    canon = db.scalar(select(CommunityReport).where(CommunityReport.ref == first["reference"]))
    db.refresh(canon)
    assert canon.confirmations == 1 and canon.status == "validated" and canon.score == 2
    dup = db.scalar(select(CommunityReport).where(CommunityReport.ref == second["reference"]))
    assert dup.status == "duplicate" and dup.duplicate_of == canon.id


def test_the_same_person_reporting_twice_is_not_a_second_witness(client, db):
    g = district(db)
    a = post(client, **inside(g)).json()
    b = post(client, **inside(g)).json()
    assert b["duplicate"] and "already reported this place" in b["message"]
    canon = db.scalar(select(CommunityReport).where(CommunityReport.ref == a["reference"]))
    db.refresh(canon)
    assert canon.confirmations == 0 and canon.status == "pending"


def test_far_apart_or_different_hazard_family_is_not_a_duplicate(client, db, monkeypatch):
    g = district(db)
    post(client, **inside(g))
    monkeypatch.setattr(cm, "reporter_hash", lambda ip: "p2")
    assert not post(client, **jitter(inside(g), 400)).json()["duplicate"]                          # 400 m away
    assert not post(client, type="heat_concern", **inside(g)).json()["duplicate"]                  # a different hazard
    assert post(client, type="mosquito_breeding", **inside(g)).json()["duplicate"]                 # same standing-water family at the same spot


def test_manual_reports_match_on_district_and_normalised_area(client, db, monkeypatch):
    g = district(db)
    post(client, district_id=g.id, area="Ward 12, Old Bus-Stand")
    monkeypatch.setattr(cm, "reporter_hash", lambda ip: "p2")
    assert post(client, district_id=g.id, area="ward 12 old bus stand").json()["duplicate"]
    assert not post(client, district_id=g.id, area="Ward 13").json()["duplicate"]
    assert not post(client, district_id=district(db, "Kurnool").id, area="Ward 12 old bus stand").json()["duplicate"]


def test_old_reports_do_not_absorb_new_ones(client, db, monkeypatch):
    g = district(db)
    ref = post(client, **inside(g)).json()["reference"]
    old = db.scalar(select(CommunityReport).where(CommunityReport.ref == ref))
    old.created_at = utcnow() - timedelta(days=cm.DUP_WINDOW_DAYS + 1)
    db.commit()
    monkeypatch.setattr(cm, "reporter_hash", lambda ip: "p2")
    assert not post(client, **inside(g)).json()["duplicate"]


# ------------------------------------------------------------------ abuse resistance
def test_honeypot_submissions_are_silently_dropped(client, db):
    g = district(db)
    r = post(client, district_id=g.id, area="Ward 1", website="http://spam.example")
    assert r.status_code == 200 and db.scalar(select(func.count()).select_from(CommunityReport)) == 0


def test_a_single_client_is_rate_limited(client, db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "community_rate_limit", 8)
    g = district(db)
    codes = [post(client, district_id=g.id, area=f"Ward {i}").status_code for i in range(10)]
    assert codes[:8] == [200] * 8 and codes[8:] == [429, 429]


def test_bad_type_is_rejected(client, db):
    assert post(client, type="patient_record", district_id=district(db).id, area="x").status_code == 422


# ------------------------------------------------------------------ staff queue and workflow
def test_staff_reports_are_validated_immediately(client, db, tokens):
    g = district(db)
    r = post(client, headers=tokens["fieldworker"], district_id=g.id, area="Hamlet near canal").json()
    assert r["status"] == "validated"
    assert db.scalar(select(CommunityReport).where(CommunityReport.ref == r["reference"])).source == "staff"
    junk = post(client, headers={"Authorization": "Bearer nonsense"}, district_id=g.id, area="Hamlet 2").json()      # a bad token is just a citizen
    assert junk["status"] == "pending"


def test_queue_access_rules(client, db, tokens):
    g, k = district(db, "Guntur"), district(db, "Kurnool")
    post(client, headers=tokens["dmho"], district_id=g.id, area="A")
    post(client, headers=tokens["dmho"], district_id=k.id, area="B")
    assert client.get("/api/community/reports").status_code == 401
    assert len(client.get("/api/community/reports", headers=tokens["dmho"]).json()) == 2
    fw = client.get("/api/community/reports", headers=tokens["fieldworker"]).json()
    from app.models import User
    mine = db.scalar(select(User).where(User.username == "fieldworker")).district_id
    assert all(r["district_id"] == mine for r in fw)


def test_review_workflow_and_role_limits(client, db, tokens):
    g = district(db)
    ref = post(client, district_id=g.id, area="Ward 9").json()["reference"]
    rid = db.scalar(select(CommunityReport.id).where(CommunityReport.ref == ref))
    act = lambda who, a, note=None: client.put(f"/api/community/reports/{rid}", json={"action": a, "note": note}, headers=tokens[who])
    assert act("fieldworker", "validate").status_code == 403                       # only DMHO/admin validate
    assert act("dmho", "resolve").status_code == 409                               # cannot resolve what is not validated
    assert act("dmho", "validate", "checked on the map").status_code == 200
    assert act("dmho", "assign").status_code == 200 and act("dmho", "resolve", "Drain cleared and larvicide applied").status_code == 200
    assert act("dmho", "dismiss").status_code == 409                               # already resolved
    assert act("dmho", "teleport").status_code == 422 and act("dmho", "validate", "call 9876543210").status_code == 422
    rep = db.get(CommunityReport, rid)
    db.refresh(rep)
    assert rep.status == "resolved" and [e["action"] for e in rep.events if e["by"] != "system"] == ["validate", "assign", "resolve"]


# ------------------------------------------------------------------ correlation with risk (the weighting rule)
def _flag(db, did, category, level):
    """Make the district's category risk `level` in a stored run, with an open alert."""
    run = PipelineRun(trigger="test", status="success", summary={})
    db.add(run)
    db.flush()
    db.add(RiskScore(run_id=run.id, district_id=did, category=category, score=60.0, level=level, score_7d=62.0, level_7d=level, evidence=0.6, weather=0.3, data_confidence=0.8, detail={}))
    a = Alert(district_id=did, category=category, level=level, status="open", headline="test", opened_run_id=run.id) if level in ("High Alert", "Critical") else None
    if a:
        db.add(a)
    db.flush()
    return a


def _sites(client, g, n, headers=None, start=0):
    for i in range(start, start + n):
        assert post(client, headers=headers, district_id=g.id, area=f"Colony {i}", type="stagnant_water").status_code == 200


def test_reports_reinforce_an_alert_that_case_evidence_already_raised(client, db, tokens):
    g = district(db)
    alert = _flag(db, g.id, "vector_borne", "High Alert")
    _sites(client, g, 2, tokens["fieldworker"])
    assert cm.reinforcement(db, g.id, "vector_borne")["reinforces"] is False and not db.scalar(select(ActionEvent.id).where(ActionEvent.event == "community_reinforced"))
    _sites(client, g, 1, tokens["dmho"], start=2)                                  # a third site crosses the threshold (distinct areas -> distinct sites)
    r = cm.reinforcement(db, g.id, "vector_borne")
    assert r["reinforces"] and r["sites"] == 3 and "not case evidence" in r["text"] and "unchanged" in r["text"]
    ev = db.scalars(select(ActionEvent).where(ActionEvent.alert_id == alert.id, ActionEvent.event == "community_reinforced")).all()
    assert len(ev) == 1 and ev[0].data["sites"] == 3
    d = client.get(f"/api/alerts/{alert.id}", headers=tokens["dmho"]).json()
    assert d["community"]["reinforces"] and any(e["event"] == "community_reinforced" for e in d["events"])


def test_reports_never_change_a_risk_score_or_level(client, db, tokens):
    g = district(db)
    _flag(db, g.id, "vector_borne", "High Alert")
    before = [(r.score, r.level, r.score_7d, r.level_7d, r.evidence) for r in db.scalars(select(RiskScore))]
    _sites(client, g, 6, tokens["dmho"])
    db.expire_all()
    assert [(r.score, r.level, r.score_7d, r.level_7d, r.evidence) for r in db.scalars(select(RiskScore))] == before


def test_many_reports_in_a_quiet_district_recommend_inspection_but_open_no_alert(client, db, tokens):
    g = district(db)
    _flag(db, g.id, "vector_borne", "Normal")
    _sites(client, g, 5, tokens["dmho"])
    r = cm.reinforcement(db, g.id, "vector_borne")
    assert not r["reinforces"] and r["inspection_recommended"] and "do not raise the risk level" in r["text"]
    assert db.scalar(select(func.count()).select_from(Alert)) == 0 and not db.scalar(select(ActionEvent.id).where(ActionEvent.event == "community_reinforced"))


def test_unvalidated_and_other_family_reports_do_not_count(client, db, tokens):
    g = district(db)
    _flag(db, g.id, "vector_borne", "Critical")
    _sites(client, g, 5, None)                                                      # citizens, manual, no photo: all pending
    assert cm.reinforcement(db, g.id, "vector_borne")["sites"] == 0
    for i in range(4):
        post(client, headers=tokens["dmho"], type="heat_concern", district_id=g.id, area=f"Market {i}")
    assert cm.reinforcement(db, g.id, "vector_borne")["sites"] == 0 and cm.reinforcement(db, g.id, "heat")["sites"] == 4


def test_reinforcement_is_per_district(client, db, tokens):
    g, k = district(db, "Guntur"), district(db, "Kurnool")
    _flag(db, g.id, "vector_borne", "High Alert")
    _sites(client, k, 4, tokens["dmho"])
    assert cm.reinforcement(db, g.id, "vector_borne")["sites"] == 0 and cm.reinforcement(db, k.id, "vector_borne")["sites"] == 4


def test_summary_and_priority_ordering(client, db, tokens):
    g = district(db)
    _flag(db, g.id, "vector_borne", "High Alert")
    _sites(client, g, 3, tokens["dmho"])
    post(client, district_id=g.id, area="Lonely pond")                              # pending citizen report
    s = client.get("/api/community/summary", headers=tokens["dmho"]).json()
    assert s["by_status"]["validated"] == 3 and s["needs_review"] == 1 and s["correlation"][0]["reinforces"] and s["rules"]["reinforce_sites"] == 3
    q = client.get("/api/community/reports", headers=tokens["dmho"]).json()
    assert q[0]["status"] == "validated" and q[0]["priority"] == "priority" and q[-1]["status"] == "pending"
