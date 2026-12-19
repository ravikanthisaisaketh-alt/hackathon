from datetime import timedelta

from sqlalchemy import func, select

from app.models import Facility, HospitalStatus, IngestionRun, WeeklyCase
from app.timeutil import last_complete_week_start, week_start, ist_today

WEEK = last_complete_week_start()
HDR = "district,disease,week_start,cases\n"


def up(client, headers, kind, csv_text, **form):
    return client.post(f"/api/ingest/{kind}", headers=headers, files={"file": ("t.csv", csv_text.encode(), "text/csv")}, data=form)


def count(db):
    return db.scalar(select(func.count()).select_from(WeeklyCase))


def cell(db, district, disease, wk):
    from app.models import District
    return db.scalar(select(WeeklyCase.cases).join(District, District.id == WeeklyCase.district_id)
                     .where(District.name == district, WeeklyCase.disease_code == disease, WeeklyCase.week_start == wk))


def test_valid_upload_upserts_and_is_audited(client, tokens, db):
    before = count(db)
    r = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{WEEK},777\nGuntur,malaria,{WEEK},5\n")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["status"] == "success" and j["rows_accepted"] == 2 and j["updated"] == 2 and j["inserted"] == 0
    assert cell(db, "Guntur", "dengue", WEEK) == 777 and count(db) == before   # updated in place, no duplicates
    run = db.get(IngestionRun, j["run_id"])
    assert run.kind == "cases" and run.status == "success" and run.rows_accepted == 2


def test_new_week_inserts(client, tokens, db):
    wk = week_start(ist_today()) - timedelta(weeks=300)
    r = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{wk},3\n").json()
    assert r["inserted"] == 1 and cell(db, "Guntur", "dengue", wk) == 3


def test_dry_run_changes_nothing_and_logs_nothing(client, tokens, db):
    runs = db.scalar(select(func.count()).select_from(IngestionRun))
    r = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{WEEK},999\n", dry_run="true").json()
    assert r["dry_run"] and r["rows_accepted"] == 1 and r["run_id"] is None
    assert cell(db, "Guntur", "dengue", WEEK) != 999
    assert db.scalar(select(func.count()).select_from(IngestionRun)) == runs


def test_row_errors_reject_only_those_rows(client, tokens, db):
    csv_text = HDR + "\n".join([
        f"Guntur,dengue,{WEEK},11",            # ok
        f"Atlantis,dengue,{WEEK},11",          # unknown district
        f"Guntur,plague,{WEEK},11",            # unknown disease
        f"Guntur,malaria,{WEEK},-4",           # negative
        f"Guntur,malaria,{WEEK},3.5",          # fractional
        f"Guntur,chikungunya,{WEEK},abc",      # not a number
        f"Guntur,diarrheal,{week_start(ist_today()) + timedelta(weeks=3)},5",  # future
        f"Guntur,heat,{WEEK},99999999",        # exceeds population
    ]) + "\n"
    j = up(client, tokens["dmho"], "cases", csv_text).json()
    assert j["status"] == "partial" and j["rows_accepted"] == 1 and j["rows_rejected"] == 7
    assert {e["row"] for e in j["errors"]} == set(range(3, 10))
    assert cell(db, "Guntur", "dengue", WEEK) == 11


def test_strict_mode_is_all_or_nothing(client, tokens, db):
    before = cell(db, "Guntur", "dengue", WEEK)
    j = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{WEEK},5\nNowhere,dengue,{WEEK},5\n", strict="true").json()
    assert j["status"] == "failed" and j["rows_accepted"] == 0
    assert cell(db, "Guntur", "dengue", WEEK) == before


def test_blank_cell_never_erases_a_reported_value(client, tokens, db):
    before = cell(db, "Kurnool", "dengue", WEEK - timedelta(weeks=1))
    assert before is not None
    j = up(client, tokens["dmho"], "cases", HDR + f"Kurnool,dengue,{WEEK - timedelta(weeks=1)},\n").json()
    assert cell(db, "Kurnool", "dengue", WEEK - timedelta(weeks=1)) == before
    assert any("Blank value ignored" in w["message"] for w in j["warnings"])


def test_blank_cell_on_new_week_records_a_gap_not_a_zero(client, tokens, db):
    wk = week_start(ist_today()) - timedelta(weeks=400)
    up(client, tokens["dmho"], "cases", HDR + f"Kurnool,dengue,{wk},\n")
    row = db.scalar(select(WeeklyCase).where(WeeklyCase.week_start == wk))
    assert row.cases is None and row.report_status == "missing"


def test_duplicate_rows_in_file_rejected(client, tokens):
    j = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{WEEK},5\nGuntur,dengue,{WEEK},6\n").json()
    assert j["rows_accepted"] == 1 and "Duplicate" in j["errors"][0]["message"]


def test_non_monday_is_normalised_with_warning(client, tokens, db):
    wednesday = WEEK + timedelta(days=2)
    j = up(client, tokens["dmho"], "cases", HDR + f"Guntur,dengue,{wednesday},42\n").json()
    assert j["rows_accepted"] == 1 and any("not a Monday" in w["message"] for w in j["warnings"])
    assert cell(db, "Guntur", "dengue", WEEK) == 42


def test_spike_is_loaded_but_flagged(client, tokens, db):
    j = up(client, tokens["dmho"], "cases", HDR + f"Kurnool,dengue,{WEEK},9000\n").json()
    assert j["rows_accepted"] == 1 and any("recent median" in w["message"] for w in j["warnings"])


def test_district_aliases_and_typo_suggestion(client, tokens):
    ok = up(client, tokens["dmho"], "cases", HDR + f"Vizag,Dengue Fever,{WEEK},5\nNellore,chik,{WEEK},2\n").json()
    assert ok["rows_accepted"] == 2
    bad = up(client, tokens["dmho"], "cases", HDR + f"Guntoor,dengue,{WEEK},5\n").json()
    assert "Did you mean 'Guntur'" in bad["errors"][0]["message"]


def test_file_level_rejections(client, tokens):
    assert up(client, tokens["dmho"], "cases", "a,b\n1,2\n").status_code == 422
    assert up(client, tokens["dmho"], "cases", "").status_code == 422
    assert up(client, tokens["dmho"], "cases", HDR).status_code == 422                       # header only
    r = client.post("/api/ingest/cases", headers=tokens["dmho"], files={"file": ("t.csv", b"district,disease,week_start,cases\n\xff\xfe,x,y,1", "text/csv")})
    assert r.status_code == 422 and "UTF-8" in str(r.json())
    assert up(client, tokens["dmho"], "nonsense", HDR).status_code == 404


def test_utf8_bom_from_excel_is_accepted(client, tokens):
    raw = ("﻿" + HDR + f"Guntur,dengue,{WEEK},5\n").encode("utf-8")
    r = client.post("/api/ingest/cases", headers=tokens["dmho"], files={"file": ("t.csv", raw, "text/csv")})
    assert r.status_code == 200 and r.json()["rows_accepted"] == 1


# ---- role rules --------------------------------------------------------------------------------------
def test_field_worker_limited_to_own_district(client, tokens, db):
    j = up(client, tokens["fieldworker"], "cases", HDR + f"Guntur,dengue,{WEEK},20\nKurnool,dengue,{WEEK},20\n").json()
    assert j["rows_accepted"] == 1 and "own district" in j["errors"][0]["message"]


def test_field_worker_cannot_upload_hospital_data(client, tokens):
    assert up(client, tokens["fieldworker"], "hospital_status", "facility_code,as_of,general_beds_total,general_beds_occupied\n").status_code == 403


def test_templates_download_and_roundtrip(client, tokens):
    for kind in ("cases", "hospital_status", "hospital_supplies"):
        t = client.get(f"/api/ingest/templates/{kind}", headers=tokens["dmho"])
        assert t.status_code == 200 and t.headers["content-type"].startswith("text/csv")
        r = up(client, tokens["dmho"], kind, t.text, dry_run="true")
        assert r.status_code == 200, (kind, r.text)
        assert r.json()["rows_accepted"] >= 1, (kind, r.json())


# ---- hospital status / supplies ------------------------------------------------------------------------
S_HDR = "facility_code,as_of,general_beds_total,general_beds_occupied,icu_beds_total,icu_beds_occupied\n"


def test_hospital_status_validation(client, tokens, db):
    today = ist_today()
    csv_text = S_HDR + "\n".join([
        f"GNT-DH-1,{today},300,250,20,10",       # ok
        f"GNT-DH-1,{today - timedelta(days=1)},300,350,20,10",   # occupied > total
        f"GNT-DH-1,{today - timedelta(days=2)},300,100,20,25",   # icu occupied > total
        f"NOPE-1,{today},300,100,20,10",        # unknown facility
        f"GNT-DH-1,{today + timedelta(days=9)},300,100,20,10",   # future
    ]) + "\n"
    j = up(client, tokens["dmho"], "hospital_status", csv_text).json()
    assert j["rows_accepted"] == 1 and j["rows_rejected"] == 4
    fid = db.scalar(select(Facility.id).where(Facility.code == "GNT-DH-1"))
    row = db.scalar(select(HospitalStatus).where(HospitalStatus.facility_id == fid, HospitalStatus.as_of == today))
    assert row.general_beds_occupied == 250 and row.source == "csv_upload"


def test_supplies_validation_and_alias(client, tokens):
    today = ist_today()
    j = up(client, tokens["dmho"], "hospital_supplies",
           "facility_code,as_of,item,stock_units,avg_daily_use\n"
           f"GNT-DH-1,{today},ORS,500,50\nGNT-DH-1,{today},unobtainium,5,1\nGNT-DH-1,{today},zinc,-5,1\n").json()
    assert j["rows_accepted"] == 1 and j["rows_rejected"] == 2
