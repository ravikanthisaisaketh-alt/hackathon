"""9.4 #12: offline-first field surveillance — sync, duplicate/conflict detection, coverage."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import District, FieldArea, FieldSurvey, User, utcnow
from app.services import field as fs
from app.timeutil import ist_today

DEV = "device-aaaa-1111"


def user(db, name):
    return db.scalar(select(User).where(User.username == name))


def area(db, district="Guntur", i=0):
    return list(db.scalars(select(FieldArea).join(District, District.id == FieldArea.district_id).where(District.name == district).order_by(FieldArea.id)))[i]


def rec(a, cid="rec-00000001", kind="larval", days_ago=0, checked=40, flagged=5, **kw):
    r = {"client_id": cid, "area_id": a.id, "kind": kind, "visit_date": (ist_today() - timedelta(days=days_ago)).isoformat(), "checked": checked, "flagged": flagged, "households": 60,
         "notes": None, "revision": 1, "client_created_at": (utcnow() - timedelta(hours=5)).isoformat() + "Z"}
    r.update(kw)
    return r


def sync(client, tokens, who, *records, device=DEV):
    r = client.post("/api/field/sync", json={"device_id": device, "records": list(records)}, headers=tokens[who])
    assert r.status_code == 200, r.text
    return r.json()["results"]


def count(db):
    return db.scalar(select(func.count()).select_from(FieldSurvey))


# ------------------------------------------------------------------ areas and access
def test_areas_are_scoped_by_role(client, db, tokens):
    mine = user(db, "fieldworker").district_id
    fw = client.get("/api/field/areas", headers=tokens["fieldworker"]).json()
    assert len(fw["areas"]) == 3 and {a["district_id"] for a in fw["areas"]} == {mine} and set(fw["kinds"]) == {"larval", "water", "heat"}
    assert len(client.get("/api/field/areas", headers=tokens["dmho"]).json()["areas"]) == 84
    assert client.get("/api/field/areas").status_code == 401
    assert client.post("/api/field/sync", json={"device_id": DEV, "records": []}).status_code == 401


# ------------------------------------------------------------------ sync outcomes
def test_a_new_record_is_accepted_and_stored(client, db, tokens):
    a = area(db)
    (r,) = sync(client, tokens, "fieldworker", rec(a))
    assert r["status"] == "accepted" and r["server_id"]
    s = db.get(FieldSurvey, r["server_id"])
    assert (s.area_id, s.kind, s.checked, s.flagged, s.status, s.source, s.device_id) == (a.id, "larval", 40, 5, "accepted", "field_app", DEV)
    assert s.user_id == user(db, "fieldworker").id and s.district_id == a.district_id


def test_resending_a_record_is_idempotent(client, db, tokens):
    a = area(db)
    first = sync(client, tokens, "fieldworker", rec(a))
    again = sync(client, tokens, "fieldworker", rec(a))                         # the device never saw the first response
    assert first[0]["status"] == "accepted" and again[0]["status"] == "duplicate" and again[0]["server_id"] == first[0]["server_id"] and count(db) == 1


def test_a_newer_revision_updates_and_an_older_one_conflicts(client, db, tokens):
    a = area(db)
    sync(client, tokens, "fieldworker", rec(a))
    (up,) = sync(client, tokens, "fieldworker", rec(a, revision=2, checked=50, flagged=9))
    assert up["status"] == "updated"
    s = db.scalar(select(FieldSurvey))
    db.refresh(s)
    assert (s.checked, s.flagged, s.revision) == (50, 9, 2) and count(db) == 1
    (stale,) = sync(client, tokens, "fieldworker", rec(a, revision=1, checked=41, flagged=2))          # an old copy of the record arrives late
    assert stale["status"] == "conflict" and stale["server"]["checked"] == 50
    db.refresh(s)
    assert (s.checked, s.flagged) == (50, 9)                                      # the stored record was not overwritten


def test_the_same_inspection_entered_twice_is_a_duplicate_not_a_second_row(client, db, tokens):
    a = area(db)
    sync(client, tokens, "fieldworker", rec(a, cid="phone-A-0001"))
    (r,) = sync(client, tokens, "fieldworker", rec(a, cid="phone-B-0002"), device="device-bbbb-2222")
    assert r["status"] == "duplicate" and "already received" in r["reason"] and count(db) == 1


def test_different_counts_for_the_same_area_kind_day_are_a_flagged_conflict_and_both_are_kept(client, db, tokens):
    a = area(db)
    sync(client, tokens, "fieldworker", rec(a, cid="phone-A-0001", checked=40, flagged=5))
    (r,) = sync(client, tokens, "dmho", rec(a, cid="phone-B-0002", checked=44, flagged=11), device="device-bbbb-2222")
    assert r["status"] == "conflict" and r["server"]["checked"] == 40 and r["server"]["by"]
    rows = db.scalars(select(FieldSurvey).order_by(FieldSurvey.id)).all()
    assert [x.status for x in rows] == ["conflict", "conflict"] and rows[0].conflict_with == [rows[1].id] and rows[1].conflict_with == [rows[0].id]
    assert fs.coverage(db)["open_conflicts"] == 2


def test_a_supervisor_resolves_a_conflict_and_the_loser_is_set_aside(client, db, tokens):
    a = area(db)
    sync(client, tokens, "fieldworker", rec(a, cid="phone-A-0001", checked=40, flagged=5))
    sync(client, tokens, "dmho", rec(a, cid="phone-B-0002", checked=44, flagged=11), device="device-bbbb-2222")
    keep, other = db.scalars(select(FieldSurvey).order_by(FieldSurvey.id.desc())).all()
    assert client.post(f"/api/field/surveys/{keep.id}/resolve", headers=tokens["fieldworker"]).status_code == 403
    assert client.post(f"/api/field/surveys/{keep.id}/resolve", headers=tokens["dmho"]).status_code == 200
    db.refresh(keep), db.refresh(other)
    assert (keep.status, other.status) == ("accepted", "superseded") and count(db) == 2           # nothing is deleted
    assert client.post(f"/api/field/surveys/{keep.id}/resolve", headers=tokens["dmho"]).status_code == 409
    assert fs.coverage(db)["open_conflicts"] == 0
    (again,) = sync(client, tokens, "dmho", rec(a, cid="phone-C-0003", checked=44, flagged=11), device="device-bbbb-2222")
    assert again["status"] == "duplicate"                                                           # matches the surviving record


def test_a_batch_reports_each_record_separately(client, db, tokens):
    a, other_district = area(db), area(db, "Kurnool")
    res = sync(client, tokens, "fieldworker", rec(a, cid="rec-ok-000001"), rec(a, cid="rec-bad-00002", flagged=99), rec(other_district, cid="rec-out-00003"), rec(a, cid="rec-ok-000004", kind="water"))
    assert [r["status"] for r in res] == ["accepted", "rejected", "rejected", "accepted"]
    assert "cannot be more than" in res[1]["reason"] and "outside your district" in res[2]["reason"] and count(db) == 2


@pytest.mark.parametrize("patch,msg", [
    ({"visit_date": (ist_today() + timedelta(days=1)).isoformat()}, "future"), ({"days_ago": 61}, "more than 60 days"), ({"area_id": 999999}, "Unknown reporting area"), ({"kind": "plague"}, "Unknown inspection type"),
    ({"checked": -1}, "whole number"), ({"checked": 10001, "flagged": 0}, "whole number"), ({"checked": 2.5}, "whole number"), ({"checked": True}, "whole number"), ({"client_id": "x"}, "client_id"),
    ({"client_id": "bad id with spaces!"}, "client_id"), ({"notes": "call 98765 43210"}, "phone"), ({"notes": "mail a@b.co"}, "e-mail"), ({"revision": 0}, "revision"), ({"visit_date": "yesterday"}, "malformed")])
def test_invalid_records_are_rejected_with_a_reason_and_not_stored(client, db, tokens, patch, msg):
    a = area(db)
    (r,) = sync(client, tokens, "fieldworker", rec(a, **patch))
    assert r["status"] == "rejected" and msg in r["reason"], r
    assert count(db) == 0


def test_missing_fields_are_rejected_not_a_server_error(client, db, tokens):
    (r,) = sync(client, tokens, "fieldworker", {"client_id": "rec-00000009"})
    assert r["status"] == "rejected"


def test_another_users_record_id_cannot_be_hijacked(client, db, tokens):
    a = area(db)
    sync(client, tokens, "fieldworker", rec(a, cid="rec-owner-0001"))
    (r,) = sync(client, tokens, "dmho", rec(a, cid="rec-owner-0001", revision=2, checked=1, flagged=0))
    assert r["status"] == "rejected" and "belongs to someone else" in r["reason"]
    assert db.scalar(select(FieldSurvey)).checked == 40


def test_batch_size_and_device_id_are_validated(client, tokens, db):
    a = area(db)
    assert client.post("/api/field/sync", json={"device_id": DEV, "records": [rec(a, cid=f"rec-{i:08d}") for i in range(101)]}, headers=tokens["fieldworker"]).status_code == 422
    assert client.post("/api/field/sync", json={"device_id": "short", "records": []}, headers=tokens["fieldworker"]).status_code == 422
    assert client.post("/api/field/sync", json={"device_id": "bad id!bad id!", "records": []}, headers=tokens["fieldworker"]).status_code == 422


def test_a_phone_clock_in_the_future_never_shows_negative_time_on_device(client, db, tokens):
    a = area(db)
    (r,) = sync(client, tokens, "fieldworker", rec(a, client_created_at=(utcnow() + timedelta(days=3)).isoformat() + "Z"))
    assert r["status"] == "accepted"
    assert db.get(FieldSurvey, r["server_id"]).client_created_at <= utcnow()


def test_records_hold_no_personal_or_health_fields():
    cols = {c.name for c in FieldSurvey.__table__.columns}
    assert not cols & {"name", "phone", "email", "address", "patient", "age", "symptoms", "diagnosis", "household_head"}


# ------------------------------------------------------------------ coverage: who has not reported
def _visit(db, a, kind, days_ago, status="accepted", delay_days=0, source="field_app", user_id=1):
    today = ist_today()
    vd = today - timedelta(days=days_ago)
    db.add(FieldSurvey(client_id=f"cov-{a.id}-{kind}-{days_ago}-{status}", device_id="d" * 8, area_id=a.id, district_id=a.district_id, kind=kind, visit_date=vd, checked=50, flagged=5, user_id=user_id, status=status,
                       source=source, client_created_at=datetime.combine(vd, datetime.min.time()), received_at=datetime.combine(vd + timedelta(days=delay_days), datetime.min.time()) + timedelta(hours=12)))
    db.flush()


def test_coverage_classifies_areas_by_recency_and_completeness(db):
    a0, a1, a2, a3, a4 = (area(db, "Guntur", 0), area(db, "Guntur", 1), area(db, "Guntur", 2), area(db, "Kurnool", 0), area(db, "Kurnool", 1))
    for k in ("larval", "water"):
        _visit(db, a0, k, 2)                               # complete and current
    _visit(db, a1, "larval", 3)                            # water missing this cycle
    _visit(db, a2, "larval", 10)                           # overdue (cadence 7)
    _visit(db, a3, "larval", 20)                           # very overdue
    cov = fs.coverage(db)
    st = {r["area_id"]: r for r in cov["areas"]}
    assert (st[a0.id]["status"], st[a1.id]["status"], st[a2.id]["status"], st[a3.id]["status"], st[a4.id]["status"]) == ("on_time", "incomplete", "overdue", "very_overdue", "never")
    assert st[a1.id]["missing_kinds"] == ["water"] and st[a2.id]["days_since_visit"] == 10 and st[a4.id]["last_visit"] is None and st[a4.id]["missing_kinds"] == ["larval", "water"]
    g = next(d for d in cov["districts"] if d["district"] == "Guntur")
    assert (g["areas"], g["on_time"], g["incomplete"], g["overdue"], g["pct_current"]) == (3, 1, 1, 1, 33) and g["behind"] == [st[a2.id]["name"]]
    assert cov["totals"]["never"] >= 1 and "may simply be offline" in cov["note"]


def test_reporting_delay_and_time_on_device_are_measured(db):
    a = area(db)
    for k in ("larval", "water"):
        _visit(db, a, k, 4, delay_days=3)                  # collected offline, synced 3 days later
    r = next(x for x in fs.coverage(db)["areas"] if x["area_id"] == a.id)
    assert r["avg_report_delay_days"] == 3.0 and r["avg_hours_on_device"] == 3 * 24 + 12 and r["last_sync"]


def test_superseded_records_do_not_count_as_reports(db):
    a = area(db)
    _visit(db, a, "larval", 1, status="superseded")
    assert next(x for x in fs.coverage(db)["areas"] if x["area_id"] == a.id)["status"] == "never"


def test_old_visits_outside_the_window_do_not_make_an_area_current(db):
    a = area(db)
    for k in ("larval", "water"):
        _visit(db, a, k, 30)
    r = next(x for x in fs.coverage(db)["areas"] if x["area_id"] == a.id)
    assert r["status"] == "very_overdue" and r["days_since_visit"] == 30


def test_coverage_endpoint_is_scoped_to_the_field_workers_district(client, db, tokens):
    mine = user(db, "fieldworker").district_id
    fw = client.get("/api/field/coverage", headers=tokens["fieldworker"]).json()
    assert {a["district_id"] for a in fw["areas"]} == {mine} and len(fw["districts"]) == 1
    allc = client.get("/api/field/coverage", headers=tokens["dmho"]).json()
    assert len(allc["districts"]) == 28 and len(allc["areas"]) == 84
    one = client.get(f"/api/field/coverage?district_id={mine}", headers=tokens["dmho"]).json()
    assert len(one["areas"]) == 3
    assert client.get("/api/field/coverage").status_code == 401


def test_synced_records_show_up_in_coverage_immediately(client, db, tokens):
    a = area(db)
    before = next(x for x in client.get("/api/field/coverage", headers=tokens["dmho"]).json()["areas"] if x["area_id"] == a.id)
    sync(client, tokens, "fieldworker", rec(a, cid="rec-lar-00001", kind="larval"), rec(a, cid="rec-wat-00002", kind="water"))
    after = next(x for x in client.get("/api/field/coverage", headers=tokens["dmho"]).json()["areas"] if x["area_id"] == a.id)
    assert before["status"] == "never" and after["status"] == "on_time" and after["flagged_share_pct"] == 12.5


def test_simulated_history_is_labelled_and_varied(db):
    import numpy as np
    n = fs.simulate(db, np.random.default_rng(1))
    assert n > 100 and db.scalar(select(func.count()).select_from(FieldSurvey).where(FieldSurvey.source != "simulated")) == 0
    st = {r["status"] for r in fs.coverage(db)["areas"]}
    assert {"on_time", "overdue", "never"} <= st and all(r["simulated"] for r in fs.coverage(db)["areas"])
