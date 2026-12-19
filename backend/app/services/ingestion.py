"""CSV ingestion + validation for weekly cases, hospital status, hospital supplies (task 1).

Policy
- File-level problems (not UTF-8, missing required columns, too big/empty) reject the whole file.
- Row-level problems reject only that row (reported with row number + field); valid rows load.
  `strict=True` makes any row error abort the whole file instead.
- `dry_run=True` validates and reports exactly what *would* happen without touching the DB.
- Suspicious-but-possible values (big jumps, overwrites, gaps) are WARNINGS, not errors: deciding whether a
  spike is real or a data error is the anomaly agent's job (Sprint 2); here we just surface it.
- Every non-dry-run load is written to `ingestion_runs` (audit trail + freshness).
- Only aggregates are accepted: no patient-level columns exist in any template.
"""
from __future__ import annotations

import csv
import difflib
import io
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    District, Facility, HospitalStatus, HospitalSupply, IngestionRun, User, WeeklyCase, utcnow,
)
from ..reference import DISEASE_ALIASES, DISTRICTS, SUPPLY_ALIASES, SUPPLY_ITEMS
from ..timeutil import ist_today, week_start

MAX_ISSUES_RETURNED = 100


class IngestFileError(Exception):
    """Whole-file rejection."""

    def __init__(self, messages: list[str]):
        super().__init__("; ".join(messages))
        self.messages = messages


@dataclass
class Issue:
    row: int | None
    field: str | None
    message: str
    severity: str = "error"  # error | warning

    def asdict(self) -> dict:
        return {"row": self.row, "field": self.field, "message": self.message, "severity": self.severity}


@dataclass
class IngestResult:
    kind: str
    filename: str
    dry_run: bool
    status: str = "failed"
    rows_received: int = 0
    rows_accepted: int = 0
    rows_rejected: int = 0
    inserted: int = 0
    updated: int = 0
    issues: list[Issue] = field(default_factory=list)
    run_id: int | None = None
    message: str | None = None

    def asdict(self) -> dict:
        errs = [i for i in self.issues if i.severity == "error"]
        warns = [i for i in self.issues if i.severity == "warning"]
        return {
            "kind": self.kind, "filename": self.filename, "dry_run": self.dry_run, "status": self.status,
            "rows_received": self.rows_received, "rows_accepted": self.rows_accepted,
            "rows_rejected": self.rows_rejected, "inserted": self.inserted, "updated": self.updated,
            "error_count": len(errs), "warning_count": len(warns),
            "errors": [i.asdict() for i in errs[:MAX_ISSUES_RETURNED]],
            "warnings": [i.asdict() for i in warns[:MAX_ISSUES_RETURNED]],
            "run_id": self.run_id, "message": self.message,
        }


# --------------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", h.strip().lower()).strip("_")


def read_csv(content: bytes, required: list[str], optional: list[str]) -> tuple[list[tuple[int, dict]], list[Issue]]:
    """Parse into [(line_number, row_dict)]. Line numbers match what the user sees in a spreadsheet (header = 1)."""
    s = get_settings()
    if not content or not content.strip():
        raise IngestFileError(["File is empty."])
    if len(content) > s.max_upload_bytes:
        raise IngestFileError([f"File is larger than {s.max_upload_bytes // (1024 * 1024)} MB."])
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestFileError(["File is not valid UTF-8. In Excel use 'Save as CSV UTF-8'."])
    reader = csv.reader(io.StringIO(text))
    try:
        header_raw = next(reader)
    except StopIteration:
        raise IngestFileError(["File has no header row."])
    header = [_header(h) for h in header_raw]
    missing = [c for c in required if c not in header]
    if missing:
        raise IngestFileError([f"Missing required column(s): {', '.join(missing)}. "
                               f"Found: {', '.join(h for h in header if h) or '(none)'}. Expected: {', '.join(required + optional)}."])
    issues: list[Issue] = []
    unknown = [h for h in header if h and h not in required + optional]
    if unknown:
        issues.append(Issue(1, None, f"Ignoring unrecognised column(s): {', '.join(unknown)}", "warning"))
    dupes = {h for h in header if h and header.count(h) > 1}
    if dupes:
        raise IngestFileError([f"Duplicate column(s) in header: {', '.join(sorted(dupes))}"])
    rows: list[tuple[int, dict]] = []
    for lineno, rec in enumerate(reader, start=2):
        if not any(c.strip() for c in rec):
            continue
        if len(rows) >= s.max_upload_rows:
            raise IngestFileError([f"More than {s.max_upload_rows} rows; split the file."])
        rows.append((lineno, {h: (rec[i].strip() if i < len(rec) else "") for i, h in enumerate(header) if h}))
    if not rows:
        raise IngestFileError(["File has a header but no data rows."])
    return rows, issues


def parse_date(v: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def parse_int(v: str, lo: int = 0, hi: int | None = None) -> tuple[int | None, str | None]:
    """'' -> (None, None). Accepts '12' and '12.0'; rejects '12.5', 'abc', negatives."""
    if v == "":
        return None, None
    try:
        f = float(v.replace(",", ""))
    except ValueError:
        return None, f"'{v}' is not a number"
    if f != int(f):
        return None, f"'{v}' must be a whole number"
    n = int(f)
    if n < lo:
        return None, f"{n} is below the minimum ({lo})"
    if hi is not None and n > hi:
        return None, f"{n} is above the maximum ({hi})"
    return n, None


class _Lookups:
    def __init__(self, db: Session):
        self.districts = list(db.scalars(select(District)))
        by = {}
        ref = {r.code: r for r in DISTRICTS}
        for d in self.districts:
            for key in (d.name, d.code, d.hq_town, *ref[d.code].aliases):
                by[_norm(key)] = d
        self.district_by_key = by
        self.facilities = {f.code.upper(): f for f in db.scalars(select(Facility))}

    def district(self, raw: str) -> tuple[District | None, str | None]:
        d = self.district_by_key.get(_norm(raw))
        if d:
            return d, None
        near = difflib.get_close_matches(_norm(raw), list(self.district_by_key), n=1, cutoff=0.7)
        hint = f" Did you mean '{self.district_by_key[near[0]].name}'?" if near else ""
        return None, f"Unknown district '{raw}'.{hint}"

    def facility(self, raw: str) -> tuple[Facility | None, str | None]:
        f = self.facilities.get(raw.strip().upper())
        if f:
            return f, None
        near = difflib.get_close_matches(raw.strip().upper(), list(self.facilities), n=1, cutoff=0.8)
        hint = f" Did you mean '{near[0]}'?" if near else ""
        return None, f"Unknown facility_code '{raw}'.{hint}"


# --------------------------------------------------------------------------------------------------
# weekly cases
# --------------------------------------------------------------------------------------------------
CASES_REQUIRED = ["district", "disease", "week_start", "cases"]
CASES_OPTIONAL: list[str] = []


def _validate_cases(db: Session, rows, issues: list[Issue], restrict_district_id: int | None = None):
    lk = _Lookups(db)
    today = ist_today()
    this_week = week_start(today)
    valid: dict[tuple, dict] = {}
    seen_row: dict[tuple, int] = {}
    rejected = 0
    for ln, r in rows:
        before = len(issues)
        d, err = lk.district(r["district"])
        if err:
            issues.append(Issue(ln, "district", err))
        elif restrict_district_id is not None and d.id != restrict_district_id:
            issues.append(Issue(ln, "district", f"Your account may only submit data for its own district; '{d.name}' is not permitted."))
            d = None
        dis = DISEASE_ALIASES.get(_norm(r["disease"]).replace(" ", "_")) or DISEASE_ALIASES.get(_norm(r["disease"]))
        if not dis:
            issues.append(Issue(ln, "disease", f"Unknown disease '{r['disease']}'. Use: dengue, malaria, chikungunya, diarrheal, heat_illness."))
        wk = parse_date(r["week_start"])
        if wk is None:
            issues.append(Issue(ln, "week_start", f"'{r['week_start']}' is not a date (use YYYY-MM-DD)."))
        elif wk > today:
            issues.append(Issue(ln, "week_start", f"Week {wk} is in the future."))
        cases, cerr = parse_int(r["cases"])
        if cerr:
            issues.append(Issue(ln, "cases", cerr))
        if d and cases is not None and cases > d.population:
            issues.append(Issue(ln, "cases", f"{cases} cases exceeds the district population ({d.population})."))
        elif d and cases is not None and cases > 0.01 * d.population:
            issues.append(Issue(ln, "cases", f"{cases} cases in one week is >1% of {d.name}'s population — please verify.", "warning"))
        if len(issues) > before and any(i.severity == "error" for i in issues[before:]):
            rejected += 1
            continue
        if wk.weekday() != 0:
            issues.append(Issue(ln, "week_start", f"{wk} is not a Monday; counted in the week starting {week_start(wk)}.", "warning"))
            wk = week_start(wk)
        if wk == this_week:
            issues.append(Issue(ln, "week_start", f"Week {wk} is still in progress — figures will be incomplete.", "warning"))
        key = (d.id, dis, wk)
        if key in seen_row:
            issues.append(Issue(ln, None, f"Duplicate of row {seen_row[key]} (same district, disease, week).") )
            rejected += 1
            continue
        seen_row[key] = ln
        valid[key] = {"row": ln, "district": d, "disease": dis, "week": wk, "cases": cases}
    return valid, rejected


def _cases_checks(db: Session, valid: dict, issues: list[Issue]) -> tuple[int, int]:
    """Compare against the DB: count inserts vs updates and raise review warnings."""
    inserted = updated = 0
    if not valid:
        return 0, 0
    weeks = [k[2] for k in valid]
    lo, hi = min(weeks) - timedelta(weeks=8), max(weeks)
    ids = {k[0] for k in valid}
    existing: dict[tuple, int | None] = {}
    for wc in db.scalars(select(WeeklyCase).where(WeeklyCase.district_id.in_(ids), WeeklyCase.week_start.between(lo, hi))):
        existing[(wc.district_id, wc.disease_code, wc.week_start)] = wc.cases
    for key, v in list(valid.items()):
        d, dis, wk = key
        if key in existing and v["cases"] is None and existing[key] is not None:
            # A blank cell must never erase a real count. (To correct a value, upload the corrected number.)
            issues.append(Issue(v["row"], "cases", f"Blank value ignored: {v['district'].name} / {dis} / {wk} already has {existing[key]} cases.", "warning"))
            del valid[key]
            continue
        if key in existing:
            updated += 1
            old = existing[key]
            new = v["cases"]
            if old is not None and new is not None and abs(new - old) > 10 and abs(new - old) > 0.5 * max(old, 1):
                issues.append(Issue(v["row"], "cases", f"Overwrites existing value {old} with {new} for {v['district'].name} / {dis} / {wk}.", "warning"))
        else:
            inserted += 1
        # jump vs the previous 8 weeks (DB values, excluding this week)
        prev = [existing.get((d, dis, wk - timedelta(weeks=i))) for i in range(1, 9)]
        prev = [p for p in prev if p is not None]
        if v["cases"] is not None and len(prev) >= 4:
            med = statistics.median(prev)
            if v["cases"] >= 20 and v["cases"] > 5 * max(med, 1):
                issues.append(Issue(v["row"], "cases",
                                    f"{v['cases']} is {v['cases'] / max(med, 1):.1f}x the recent median ({med:g}) for {v['district'].name} / {dis}. "
                                    "Loaded as-is: could be a real spike or a data-entry error — review.", "warning"))
    # gaps inside the uploaded range
    by_pair: dict[tuple, set] = {}
    for d, dis, wk in valid:
        by_pair.setdefault((d, dis), set()).add(wk)
    names = {v["district"].id: v["district"].name for v in valid.values()}
    for (d, dis), wks in sorted(by_pair.items()):
        a, b = min(wks), max(wks)
        missing = [a + timedelta(weeks=i) for i in range(int((b - a).days // 7) + 1) if (a + timedelta(weeks=i)) not in wks]
        if missing and len(wks) > 1:
            shown = ", ".join(m.isoformat() for m in missing[:4]) + (" …" if len(missing) > 4 else "")
            issues.append(Issue(None, None, f"{names[d]} / {dis}: {len(missing)} week(s) missing within the uploaded range ({shown}).", "warning"))
    return inserted, updated


def _persist_cases(db: Session, valid: dict, run_id: int | None):
    keys_by_district: dict[int, list] = {}
    for k in valid:
        keys_by_district.setdefault(k[0], []).append(k)
    for did, keys in keys_by_district.items():
        weeks = [k[2] for k in keys]
        ex = {(w.disease_code, w.week_start): w for w in db.scalars(
            select(WeeklyCase).where(WeeklyCase.district_id == did, WeeklyCase.week_start.between(min(weeks), max(weeks))))}
        for key in keys:
            v = valid[key]
            row = ex.get((key[1], key[2]))
            status = "missing" if v["cases"] is None else "reported"
            if row is None:
                db.add(WeeklyCase(district_id=did, disease_code=key[1], week_start=key[2], cases=v["cases"],
                                  report_status=status, source="csv_upload", run_id=run_id))
            else:
                row.cases, row.report_status, row.source, row.run_id = v["cases"], status, "csv_upload", run_id


# --------------------------------------------------------------------------------------------------
# hospital status
# --------------------------------------------------------------------------------------------------
STATUS_REQUIRED = ["facility_code", "as_of", "general_beds_total", "general_beds_occupied"]
STATUS_OPTIONAL = [
    "icu_beds_total", "icu_beds_occupied", "isolation_beds_total", "isolation_beds_occupied",
    "ventilators_total", "ventilators_in_use", "oxygen_cylinders_available", "ambulances_available",
    "doctors_sanctioned", "doctors_present", "nurses_sanctioned", "nurses_present",
]
_PAIRS = [  # (occupied/used field, total field, label)
    ("general_beds_occupied", "general_beds_total", "general beds"), ("icu_beds_occupied", "icu_beds_total", "ICU beds"),
    ("isolation_beds_occupied", "isolation_beds_total", "isolation beds"), ("ventilators_in_use", "ventilators_total", "ventilators"),
]


def _validate_status(db: Session, rows, issues: list[Issue], restrict_district_id: int | None = None):
    lk = _Lookups(db)
    today = ist_today()
    valid: dict[tuple, dict] = {}
    seen: dict[tuple, int] = {}
    rejected = 0
    for ln, r in rows:
        before = len(issues)
        fac, err = lk.facility(r["facility_code"])
        if err:
            issues.append(Issue(ln, "facility_code", err))
        asof = parse_date(r["as_of"])
        if asof is None:
            issues.append(Issue(ln, "as_of", f"'{r['as_of']}' is not a date (use YYYY-MM-DD)."))
        elif asof > today:
            issues.append(Issue(ln, "as_of", f"as_of {asof} is in the future."))
        vals: dict[str, int | None] = {}
        for col in STATUS_REQUIRED[2:] + STATUS_OPTIONAL:
            n, e = parse_int(r.get(col, ""), hi=1_000_000)
            if e:
                issues.append(Issue(ln, col, e))
            elif n is None and col in STATUS_REQUIRED:
                issues.append(Issue(ln, col, "Required value is blank."))
            vals[col] = n
        for used, total, label in _PAIRS:
            u, t = vals.get(used), vals.get(total)
            if u is not None and t is not None and u > t:
                issues.append(Issue(ln, used, f"{u} {label} occupied exceeds the total ({t})."))
            elif u is not None and t is None:
                issues.append(Issue(ln, total, f"{used} given without {total}."))
        for present, sanc in (("doctors_present", "doctors_sanctioned"), ("nurses_present", "nurses_sanctioned")):
            p, s_ = vals.get(present), vals.get(sanc)
            if p is not None and s_ is not None and p > s_:
                issues.append(Issue(ln, present, f"{p} present exceeds {s_} sanctioned posts.", "warning"))
        if any(i.severity == "error" for i in issues[before:]):
            rejected += 1
            continue
        key = (fac.id, asof)
        if key in seen:
            issues.append(Issue(ln, None, f"Duplicate of row {seen[key]} (same facility and as_of)."))
            rejected += 1
            continue
        seen[key] = ln
        valid[key] = {"row": ln, "facility": fac, "vals": vals}
    return valid, rejected


def _status_checks(db: Session, valid: dict, issues: list[Issue]) -> tuple[int, int]:
    inserted = updated = 0
    for (fid, asof), v in valid.items():
        ex = db.scalar(select(HospitalStatus).where(HospitalStatus.facility_id == fid, HospitalStatus.as_of == asof))
        if ex:
            updated += 1
        else:
            inserted += 1
        last = db.scalar(select(HospitalStatus).where(HospitalStatus.facility_id == fid, HospitalStatus.as_of < asof)
                         .order_by(HospitalStatus.as_of.desc()).limit(1))
        t = v["vals"]["general_beds_total"]
        if last and last.general_beds_total and abs(t - last.general_beds_total) > 0.5 * last.general_beds_total:
            issues.append(Issue(v["row"], "general_beds_total", f"Bed total changed from {last.general_beds_total} to {t} since {last.as_of} — please verify.", "warning"))
    return inserted, updated


def _persist_status(db: Session, valid: dict, run_id: int | None):
    for (fid, asof), v in valid.items():
        row = db.scalar(select(HospitalStatus).where(HospitalStatus.facility_id == fid, HospitalStatus.as_of == asof))
        if row is None:
            row = HospitalStatus(facility_id=fid, as_of=asof, **v["vals"])
            db.add(row)
        else:
            for k, val in v["vals"].items():
                setattr(row, k, val)
        row.source, row.run_id = "csv_upload", run_id


# --------------------------------------------------------------------------------------------------
# hospital supplies
# --------------------------------------------------------------------------------------------------
SUPPLY_REQUIRED = ["facility_code", "as_of", "item", "stock_units", "avg_daily_use"]


def _validate_supplies(db: Session, rows, issues: list[Issue], restrict_district_id: int | None = None):
    lk = _Lookups(db)
    today = ist_today()
    valid: dict[tuple, dict] = {}
    seen: dict[tuple, int] = {}
    rejected = 0
    for ln, r in rows:
        before = len(issues)
        fac, err = lk.facility(r["facility_code"])
        if err:
            issues.append(Issue(ln, "facility_code", err))
        asof = parse_date(r["as_of"])
        if asof is None:
            issues.append(Issue(ln, "as_of", f"'{r['as_of']}' is not a date (use YYYY-MM-DD)."))
        elif asof > today:
            issues.append(Issue(ln, "as_of", f"as_of {asof} is in the future."))
        item = SUPPLY_ALIASES.get(_norm(r["item"])) or SUPPLY_ALIASES.get(r["item"].strip().lower())
        if not item:
            issues.append(Issue(ln, "item", f"Unknown item '{r['item']}'. Tracked: {', '.join(SUPPLY_ITEMS)}."))
        stock, e1 = parse_int(r["stock_units"], hi=100_000_000)
        if e1 or stock is None:
            issues.append(Issue(ln, "stock_units", e1 or "Required value is blank."))
        try:
            use = float(r["avg_daily_use"]) if r["avg_daily_use"] != "" else None
        except ValueError:
            use = None
            issues.append(Issue(ln, "avg_daily_use", f"'{r['avg_daily_use']}' is not a number"))
        else:
            if use is None:
                issues.append(Issue(ln, "avg_daily_use", "Required value is blank."))
            elif use < 0:
                issues.append(Issue(ln, "avg_daily_use", "Cannot be negative."))
        if any(i.severity == "error" for i in issues[before:]):
            rejected += 1
            continue
        key = (fac.id, asof, item)
        if key in seen:
            issues.append(Issue(ln, None, f"Duplicate of row {seen[key]} (same facility, as_of, item)."))
            rejected += 1
            continue
        seen[key] = ln
        if use == 0 and stock == 0:
            issues.append(Issue(ln, "stock_units", "Zero stock and zero use: out of stock or just not tracked? Treated as no-consumption.", "warning"))
        valid[key] = {"row": ln, "stock": stock, "use": use}
    return valid, rejected


def _supplies_checks(db: Session, valid: dict, issues: list[Issue]) -> tuple[int, int]:
    inserted = updated = 0
    for (fid, asof, item) in valid:
        ex = db.scalar(select(HospitalSupply.id).where(HospitalSupply.facility_id == fid, HospitalSupply.as_of == asof, HospitalSupply.item_code == item))
        updated, inserted = (updated + 1, inserted) if ex else (updated, inserted + 1)
    return inserted, updated


def _persist_supplies(db: Session, valid: dict, run_id: int | None):
    for (fid, asof, item), v in valid.items():
        row = db.scalar(select(HospitalSupply).where(HospitalSupply.facility_id == fid, HospitalSupply.as_of == asof, HospitalSupply.item_code == item))
        if row is None:
            db.add(HospitalSupply(facility_id=fid, as_of=asof, item_code=item, stock_units=v["stock"], avg_daily_use=v["use"],
                                  source="csv_upload", run_id=run_id))
        else:
            row.stock_units, row.avg_daily_use, row.source, row.run_id = v["stock"], v["use"], "csv_upload", run_id


KINDS = {
    "cases": (CASES_REQUIRED, CASES_OPTIONAL, _validate_cases, _cases_checks, _persist_cases),
    "hospital_status": (STATUS_REQUIRED, STATUS_OPTIONAL, _validate_status, _status_checks, _persist_status),
    "hospital_supplies": (SUPPLY_REQUIRED, [], _validate_supplies, _supplies_checks, _persist_supplies),
}


def ingest_csv(db: Session, kind: str, content: bytes, filename: str, user: User | None,
               dry_run: bool = False, strict: bool = False, restrict_district_id: int | None = None) -> IngestResult:
    if kind not in KINDS:
        raise ValueError(f"Unknown kind {kind}")
    required, optional, validate, checks, persist = KINDS[kind]
    res = IngestResult(kind=kind, filename=filename, dry_run=dry_run)
    run: IngestionRun | None = None
    if not dry_run:
        run = IngestionRun(kind=kind, source_name=filename[:200], status="failed", user_id=user.id if user else None)
        db.add(run)
        db.flush()
        res.run_id = run.id

    def finish():
        if run is not None:
            run.status, run.rows_received = res.status, res.rows_received
            run.rows_accepted, run.rows_rejected = res.rows_accepted, res.rows_rejected
            run.errors = [i.asdict() for i in res.issues if i.severity == "error"][:MAX_ISSUES_RETURNED]
            run.warnings = [i.asdict() for i in res.issues if i.severity == "warning"][:MAX_ISSUES_RETURNED]
            run.message, run.finished_at = res.message, utcnow()
            db.commit()
        else:
            db.rollback()

    try:
        rows, issues = read_csv(content, required, optional)
    except IngestFileError as e:
        res.message = "File rejected: " + "; ".join(e.messages)
        res.issues = [Issue(None, None, m) for m in e.messages]
        finish()
        raise IngestFileError(e.messages) from None
    res.issues = issues
    res.rows_received = len(rows)
    valid, rejected = validate(db, rows, res.issues, restrict_district_id)
    res.rows_rejected = rejected
    res.inserted, res.updated = checks(db, valid, res.issues)

    n_err = sum(1 for i in res.issues if i.severity == "error")
    if strict and n_err:
        res.rows_accepted, res.status = 0, "failed"
        res.message = f"Strict mode: {n_err} error(s); nothing was loaded."
        res.inserted = res.updated = 0
    elif not valid:
        res.rows_accepted, res.status, res.message = 0, "failed", "No valid rows to load."
        res.inserted = res.updated = 0
    else:
        res.rows_accepted = len(valid)
        res.status = "partial" if rejected else "success"
        verb = "Would load" if dry_run else "Loaded"
        res.message = f"{verb} {res.rows_accepted} of {res.rows_received} rows ({res.inserted} new, {res.updated} updated); {rejected} rejected."
        if not dry_run:
            persist(db, valid, res.run_id)
    finish()
    return res


# --------------------------------------------------------------------------------------------------
# templates
# --------------------------------------------------------------------------------------------------
def template_csv(kind: str, db: Session) -> str:
    required, optional, *_ = KINDS[kind]
    cols = required + optional
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(cols)
    monday = week_start(ist_today()) - timedelta(days=7)
    if kind == "cases":
        w.writerow(["Guntur", "dengue", monday.isoformat(), 42])
        w.writerow(["Guntur", "diarrheal", monday.isoformat(), ""])  # blank = report missing (not zero)
    elif kind == "hospital_status":
        # facility_code, as_of, beds total/occ, icu t/o, isolation t/o, vents t/in-use, oxygen, ambulances,
        # doctors sanctioned/present, nurses sanctioned/present
        w.writerow(["GNT-DH-1", week_start(ist_today()).isoformat(), 300, 210, 20, 12, 15, 6, 10, 4, 40, 3, 40, 36, 90, 80])
    else:
        w.writerow(["GNT-DH-1", week_start(ist_today()).isoformat(), "ors", 4000, 150])
    return out.getvalue()
