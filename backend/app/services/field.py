"""Offline-first field surveillance (9.4 #12): inspection records collected on a phone (possibly offline), synced when connectivity returns.

Sync rules (per record, safe to retry — the device keeps resending until it is told the record is known):
  unknown client_id, nothing else for that area/kind/day ........ accepted
  same client_id, same revision, same values ................... duplicate (idempotent replay; nothing stored)
  same client_id, newer revision ................................ accepted as an update (unless a supervisor already resolved it)
  same client_id, older revision / same revision different values  conflict (stale edit; stored record untouched)
  new client_id, same area+kind+day, same values ................ duplicate (the inspection was entered twice, e.g. on two phones)
  new client_id, same area+kind+day, DIFFERENT values ........... conflict: both are kept, flagged, and a supervisor picks the right one
  invalid / outside the user's district / future or too old ..... rejected with the reason (the device shows it and stops retrying)
Records hold aggregate counts only: no household names, no patient data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import District, FieldArea, FieldSurvey, User, utcnow
from ..timeutil import ist_today
from . import community as cm

KINDS = {
    "larval": {"label": "Mosquito larval survey", "checked": "Containers inspected", "flagged": "Containers with larvae"},
    "water": {"label": "Drinking-water check", "checked": "Water sources checked", "flagged": "Sources unsafe or contaminated"},
    "heat": {"label": "Heat-safety check", "checked": "Shelters / cooling points checked", "flagged": "Lacking water or shade"},
}
MAX_AGE_DAYS = 60
SYNC_BATCH = 100
AREA_TEMPLATES = (("U1", "Urban wards cluster"), ("R1", "Rural cluster A"), ("R2", "Rural cluster B"))


def ensure_areas(db: Session) -> int:
    """Create three simulated reporting areas per district if none exist (idempotent)."""
    if db.scalar(select(FieldArea.id).limit(1)) is not None:
        return 0
    n = 0
    for d in db.scalars(select(District).order_by(District.id)):
        for suffix, label in AREA_TEMPLATES:
            db.add(FieldArea(district_id=d.id, code=f"{d.code}-{suffix}", name=f"{label} ({d.name})", kinds=["larval", "water"], cadence_days=7, is_simulated=True))
            n += 1
    db.flush()
    return n


# ------------------------------------------------------------------ sync
def _vals(r) -> tuple:
    return (r["checked"], r["flagged"], r.get("households"))


def _stored_vals(s: FieldSurvey) -> tuple:
    return (s.checked, s.flagged, s.households)


def validate_record(rec: dict, areas: dict[int, FieldArea], user: User, today: date) -> tuple[str | None, dict | None]:
    """Returns (error, normalised record)."""
    try:
        cid = str(rec["client_id"])
        if not 8 <= len(cid) <= 64 or not all(ch.isalnum() or ch in "-_" for ch in cid):
            return "client_id must be 8–64 letters, digits, - or _", None
        area = areas.get(int(rec["area_id"]))
        if area is None:
            return "Unknown reporting area", None
        if user.role == "field_worker" and user.district_id != area.district_id:
            return "That area is outside your district", None
        kind = rec["kind"]
        if kind not in KINDS:
            return "Unknown inspection type", None
        visit = date.fromisoformat(str(rec["visit_date"])[:10])
        if visit > today:
            return "Visit date is in the future", None
        if (today - visit).days > MAX_AGE_DAYS:
            return f"Visit date is more than {MAX_AGE_DAYS} days old; enter it with the weekly data upload instead", None
        checked, flagged = rec["checked"], rec["flagged"]
        hh = rec.get("households")
        for name, v, hi in (("checked", checked, 10_000), ("flagged", flagged, 10_000), ("households", hh, 100_000)):
            if v is None and name == "households":
                continue
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= hi:
                return f"{name} must be a whole number from 0 to {hi}", None
        if flagged > checked:
            return f"“{KINDS[kind]['flagged']}” cannot be more than “{KINDS[kind]['checked']}”", None
        notes = cm.clean_text(rec.get("notes"), 200)
        if (msg := cm.pii_problem(notes)):
            return msg, None
        rev = rec.get("revision", 1)
        if not isinstance(rev, int) or isinstance(rev, bool) or not 1 <= rev <= 1000:
            return "revision must be a whole number from 1 to 1000", None
        created = None
        if rec.get("client_created_at"):
            created = datetime.fromisoformat(str(rec["client_created_at"]).replace("Z", "+00:00"))
            created = created.astimezone(timezone.utc).replace(tzinfo=None) if created.tzinfo else created
            created = min(created, utcnow())                     # a phone clock in the future must not look like negative delay
    except (KeyError, TypeError, ValueError):
        return "Record is incomplete or malformed", None
    return None, {"client_id": cid, "area": area, "kind": kind, "visit_date": visit, "checked": checked, "flagged": flagged, "households": hh, "notes": notes, "revision": rev, "client_created_at": created}


def _brief(s: FieldSurvey, names: dict) -> dict:
    return {"id": s.id, "by": names.get(s.user_id), "checked": s.checked, "flagged": s.flagged, "households": s.households, "revision": s.revision, "received_at": s.received_at.isoformat() + "Z", "status": s.status}


def sync(db: Session, user: User, device_id: str, records: list[dict]) -> list[dict]:
    today = ist_today()
    areas = {a.id: a for a in db.scalars(select(FieldArea))}
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    out = []
    for rec in records:
        cid = str(rec.get("client_id", ""))[:64]
        err, r = validate_record(rec, areas, user, today)
        if err:
            out.append({"client_id": cid, "status": "rejected", "reason": err})
            continue
        existing = db.scalar(select(FieldSurvey).where(FieldSurvey.client_id == r["client_id"]))
        if existing is not None:
            if existing.user_id != user.id:
                out.append({"client_id": cid, "status": "rejected", "reason": "That record id belongs to someone else"})
            elif r["revision"] == existing.revision and _vals(r) == _stored_vals(existing) and r["kind"] == existing.kind and r["visit_date"] == existing.visit_date and r["area"].id == existing.area_id:
                out.append({"client_id": cid, "status": "duplicate", "server_id": existing.id, "reason": "Already received"})
            elif r["revision"] > existing.revision and existing.status != "superseded":
                existing.checked, existing.flagged, existing.households, existing.notes = r["checked"], r["flagged"], r["households"], r["notes"]
                existing.area_id, existing.district_id, existing.kind, existing.visit_date = r["area"].id, r["area"].district_id, r["kind"], r["visit_date"]
                existing.revision, existing.received_at, existing.device_id = r["revision"], utcnow(), device_id
                out.append({"client_id": cid, "status": "updated", "server_id": existing.id})
            else:
                out.append({"client_id": cid, "status": "conflict", "server_id": existing.id, "reason": "A newer or different version of this record is already on the server", "server": _brief(existing, names)})
            continue
        rivals = db.scalars(select(FieldSurvey).where(FieldSurvey.area_id == r["area"].id, FieldSurvey.kind == r["kind"], FieldSurvey.visit_date == r["visit_date"], FieldSurvey.status != "superseded")).all()
        same = next((s for s in rivals if _stored_vals(s) == _vals(r)), None)
        if same is not None:
            out.append({"client_id": cid, "status": "duplicate", "server_id": same.id, "reason": "The same inspection of this area on this day was already received", "server": _brief(same, names)})
            continue
        s = FieldSurvey(client_id=r["client_id"], device_id=device_id[:64], area_id=r["area"].id, district_id=r["area"].district_id, kind=r["kind"], visit_date=r["visit_date"], checked=r["checked"], flagged=r["flagged"],
                        households=r["households"], notes=r["notes"], user_id=user.id, revision=r["revision"], client_created_at=r["client_created_at"], received_at=utcnow())
        db.add(s)
        db.flush()
        if rivals:
            s.status = "conflict"
            s.conflict_with = [x.id for x in rivals]
            for x in rivals:
                x.status = "conflict"
                x.conflict_with = sorted({*(x.conflict_with or []), s.id})
            out.append({"client_id": cid, "status": "conflict", "server_id": s.id, "reason": "A different count for this area, inspection type and day was already received. Both are kept and flagged for a supervisor.",
                        "server": _brief(rivals[0], names)})
        else:
            out.append({"client_id": cid, "status": "accepted", "server_id": s.id})
    return out


def resolve(db: Session, survey: FieldSurvey) -> FieldSurvey:
    """Keep `survey`; every record it conflicted with becomes superseded."""
    for x in db.scalars(select(FieldSurvey).where(FieldSurvey.id.in_(survey.conflict_with or []))):
        x.status, x.conflict_with = "superseded", []
    survey.status, survey.conflict_with = "accepted", []
    return survey


# ------------------------------------------------------------------ coverage: who has (not) reported
def coverage(db: Session, today: date | None = None, district_id: int | None = None) -> dict:
    today = today or ist_today()
    names = {d.id: d.name for d in db.scalars(select(District))}
    q = select(FieldArea).order_by(FieldArea.district_id, FieldArea.id)
    if district_id:
        q = q.where(FieldArea.district_id == district_id)
    areas = list(db.scalars(q))
    surveys: dict[int, list[FieldSurvey]] = defaultdict(list)
    for s in db.scalars(select(FieldSurvey).where(FieldSurvey.status != "superseded", FieldSurvey.visit_date >= today - timedelta(days=45))):
        surveys[s.area_id].append(s)
    rows = []
    for a in areas:
        ss = surveys.get(a.id, [])
        cad = a.cadence_days
        last = max((s.visit_date for s in ss), default=None)
        recent = [s for s in ss if (today - s.visit_date).days < cad]
        have = {s.kind for s in recent}
        missing = [k for k in a.kinds if k not in have]
        days = (today - last).days if last else None
        if last is None:
            status = "never"
        elif days >= 2 * cad:
            status = "very_overdue"
        elif days >= cad:
            status = "overdue"
        elif missing:
            status = "incomplete"
        else:
            status = "on_time"
        delays = [(s.received_at.date() - s.visit_date).days for s in ss if s.source == "field_app"]
        held = [(s.received_at - s.client_created_at).total_seconds() / 3600 for s in ss if s.client_created_at and s.source == "field_app"]
        rows.append({"area_id": a.id, "code": a.code, "name": a.name, "district_id": a.district_id, "district": names[a.district_id], "expected_kinds": a.kinds, "cadence_days": cad, "status": status,
                     "last_visit": last.isoformat() if last else None, "days_since_visit": days, "missing_kinds": missing if last else list(a.kinds),
                     "last_sync": max((s.received_at for s in ss), default=None).isoformat() + "Z" if ss else None, "avg_report_delay_days": round(float(np.mean(delays)), 1) if delays else None,
                     "avg_hours_on_device": round(float(np.mean(held)), 1) if held else None, "conflicts": sum(1 for s in ss if s.status == "conflict"),
                     "flagged_share_pct": round(100 * sum(s.flagged for s in recent) / max(sum(s.checked for s in recent), 1), 1) if recent else None, "simulated": a.is_simulated})
    by_d: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_d[r["district_id"]].append(r)
    dist = []
    for did, rs in by_d.items():
        cnt = {k: sum(1 for r in rs if r["status"] == k) for k in ("on_time", "incomplete", "overdue", "very_overdue", "never")}
        delays = [r["avg_report_delay_days"] for r in rs if r["avg_report_delay_days"] is not None]
        dist.append({"district_id": did, "district": names[did], "areas": len(rs), **cnt, "pct_current": round(100 * cnt["on_time"] / len(rs)), "avg_report_delay_days": round(float(np.mean(delays)), 1) if delays else None,
                     "conflicts": sum(r["conflicts"] for r in rs), "behind": [r["name"] for r in rs if r["status"] in ("overdue", "very_overdue", "never")]})
    dist.sort(key=lambda d: (d["pct_current"], d["district"]))
    open_conf = db.scalar(select(func.count()).select_from(FieldSurvey).where(FieldSurvey.status == "conflict")) or 0
    return {"as_of": today.isoformat(), "districts": dist, "areas": rows, "open_conflicts": open_conf,
            "totals": {k: sum(1 for r in rows if r["status"] == k) for k in ("on_time", "incomplete", "overdue", "very_overdue", "never")},
            "note": "Surveys still stored on a phone that has not yet synced are not visible here: an area marked overdue may simply be offline."}


# ------------------------------------------------------------------ simulated history for the demo (clearly labelled source='simulated')
def simulate(db: Session, rng: np.random.Generator, today: date | None = None) -> int:
    today = today or ist_today()
    ensure_areas(db)
    fw = {u.district_id: u for u in db.scalars(select(User).where(User.role == "field_worker"))}
    anyone = db.scalar(select(User).where(User.role == "dmho"))
    n = 0
    areas = list(db.scalars(select(FieldArea).order_by(FieldArea.id)))
    for i, a in enumerate(areas):
        profile = ("never" if i % 17 == 3 else "overdue" if i % 6 == 1 else "incomplete" if i % 7 == 2 else "on_time")
        if profile == "never":
            continue
        who = fw.get(a.district_id) or anyone
        for wk in range(0, 5):
            last_visit_age = 0 if profile in ("on_time", "incomplete") else 9 + int(rng.integers(0, 6))
            vd = today - timedelta(days=last_visit_age + 7 * wk + int(rng.integers(0, 3)))
            for kind in a.kinds:
                if profile == "incomplete" and wk == 0 and kind == "water":
                    continue
                checked = int(rng.integers(20, 80))
                flagged = int(min(checked, rng.binomial(checked, 0.12 if kind == "larval" else 0.06)))
                delay_days = int(rng.choice([0, 0, 1, 1, 2, 5])) if rng.random() < 0.8 else 0
                received = datetime.combine(vd + timedelta(days=delay_days), datetime.min.time()) + timedelta(hours=14)
                db.add(FieldSurvey(client_id=f"sim-{a.id}-{kind}-{wk}", device_id="sim-device", area_id=a.id, district_id=a.district_id, kind=kind, visit_date=vd, checked=checked, flagged=flagged,
                                   households=int(rng.integers(30, 120)), user_id=who.id, source="simulated", client_created_at=datetime.combine(vd, datetime.min.time()) + timedelta(hours=11), received_at=received))
                n += 1
    db.flush()
    return n
