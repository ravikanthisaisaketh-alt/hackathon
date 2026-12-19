"""Citizen & community health reporting (9.4 #11): environmental/location reports only — never health records.

Pipeline for one report: sanitise (reject personal data) -> locate (GPS inside a district polygon, or manual district + area) ->
de-duplicate against reports of the same site family nearby in the last 14 days -> score the evidence -> validated reports are routed to
the district's action queue and correlated with the risk indicators.

Correlation rule (kept consistent with the platform's weighting rule: environment is a factor, not proof): reports NEVER change a risk
score or level. When a district's category risk is already High Alert or above AND >= 3 distinct validated sites of a relevant type were
reported in the last 14 days, the alert is shown as "reinforced by community reports" and an audit event is written. Below High Alert, the
same reports only recommend a field inspection.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
import unicodedata
from datetime import timedelta
from pathlib import Path

from shapely.geometry import Point, shape
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents.common import CATEGORY_LABEL, LEVELS
from ..agents.geospatial import km
from ..config import get_settings
from ..models import ActionEvent, Alert, CommunityReport, District, User, utcnow
from . import risk_view as rv

TYPES = {
    "stagnant_water": {"label": "Stagnant water", "hint": "Puddles, blocked drains, containers or tyres holding water for days", "family": "standing_water", "categories": ["vector_borne", "waterborne"]},
    "mosquito_breeding": {"label": "Mosquito breeding spot", "hint": "Larvae in water, swarms of mosquitoes, uncovered tanks", "family": "standing_water", "categories": ["vector_borne"]},
    "heat_concern": {"label": "Heat concern", "hint": "No shade or drinking water for workers or crowds, hot shelters, schools or markets", "family": "heat", "categories": ["heat"]},
}
DUP_RADIUS_KM = 0.075
DUP_WINDOW_DAYS = 14
VALIDATE_AT = 2                  # evidence points needed to route a report to the district queue without an officer's review
REINFORCE_SITES = 3
REINFORCE_WINDOW_DAYS = 14
CLUSTER_KM = 2.0
STATUS_LABEL = {"pending": "Received — waiting for a second report or a health officer's review", "validated": "Sent to the district health team", "assigned": "Being inspected",
                "resolved": "Inspected and resolved", "dismissed": "Reviewed — no action needed", "duplicate": "Received — this site was already reported (thank you for confirming)"}


# ------------------------------------------------------------------ sanitising: no personal data in, none stored
_PII = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "an e-mail address"),
    (re.compile(r"(?:\+?\d[\s\-().]*){8,}"), "a phone or ID number"),
    (re.compile(r"\b(aadhaar|aadhar|uhid|mrn|ration card|pan card)\b", re.I), "an identity document"),
]


def clean_text(s: str | None, limit: int) -> str | None:
    if not s:
        return None
    s = unicodedata.normalize("NFKC", s)
    s = "".join(ch for ch in s if ch == "\n" or unicodedata.category(ch)[0] != "C")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] or None


def pii_problem(text: str | None) -> str | None:
    for rx, what in _PII:
        if text and rx.search(text):
            return f"Please remove {what}. This form takes only the place and the hazard — no names, contact details or health information."
    return None


def norm_area(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", (s or "")).lower())


def reporter_hash(ip: str) -> str:
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, f"community:{ip}".encode(), hashlib.sha256).hexdigest()[:20]


def new_ref(db: Session) -> str:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    while True:
        ref = "EWS-" + "".join(secrets.choice(alphabet) for _ in range(6))
        if not db.scalar(select(CommunityReport.id).where(CommunityReport.ref == ref)):
            return ref


# ------------------------------------------------------------------ photo: re-encode to strip metadata, never keep the upload as-is
class PhotoError(ValueError):
    pass


def save_photo(data: bytes, ref: str) -> str:
    from PIL import Image, UnidentifiedImageError
    Image.MAX_IMAGE_PIXELS = 25_000_000
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("JPEG", "PNG", "WEBP"):
            raise PhotoError("Photo must be a JPEG, PNG or WebP image.")
        img.load()
    except PhotoError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError, ValueError):
        raise PhotoError("That file is not a readable photo.")
    img = img.convert("RGB")
    img.thumbnail((1600, 1600))
    out = Path(get_settings().community_upload_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = f"{ref}.jpg"
    img.save(out / name, "JPEG", quality=82, optimize=True)           # a fresh JPEG: EXIF/GPS/camera metadata is not carried over
    return name


# ------------------------------------------------------------------ location
_POLY_CACHE: dict[tuple, list] = {}


def _polygons(db: Session) -> list[tuple[int, object]]:
    rows = db.execute(select(District.id, District.geometry)).all()
    key = tuple(sorted(r[0] for r in rows))
    if key not in _POLY_CACHE:
        _POLY_CACHE[key] = [(did, shape(g)) for did, g in rows]
    return _POLY_CACHE[key]


def district_at(db: Session, lat: float, lon: float) -> int | None:
    pt = Point(lon, lat)
    for did, poly in _polygons(db):
        if poly.contains(pt) or poly.touches(pt):
            return did
    return None


# ------------------------------------------------------------------ duplicates and validation
def find_duplicate(db: Session, rep: CommunityReport) -> CommunityReport | None:
    fam = TYPES[rep.type]["family"]
    since = utcnow() - timedelta(days=DUP_WINDOW_DAYS)
    cands = db.scalars(select(CommunityReport).where(CommunityReport.district_id == rep.district_id, CommunityReport.duplicate_of.is_(None), CommunityReport.created_at >= since,
                                                     CommunityReport.status != "dismissed", CommunityReport.id != rep.id)).all()
    best, best_d = None, None
    for c in cands:
        if TYPES[c.type]["family"] != fam:
            continue
        if rep.lat is not None and c.lat is not None:
            d = km((rep.lat, rep.lon), (c.lat, c.lon))
            if d <= DUP_RADIUS_KM and (best_d is None or d < best_d):
                best, best_d = c, d
        elif rep.lat is None and c.lat is None and rep.area and norm_area(rep.area) and norm_area(rep.area) == norm_area(c.area):
            best, best_d = c, 0.0
    return best


def evidence_score(rep: CommunityReport) -> tuple[int, list[str]]:
    pts, notes = 0, []
    if rep.location_basis == "gps":
        pts += 1
        notes.append("GPS location inside the district (+1)")
    if rep.photo:
        pts += 1
        notes.append("photo attached (+1)")
    others = len(rep.reporters or []) - 1
    if others > 0:
        pts += others
        notes.append(f"{others} other independent reporter(s) at the same site (+{others})")
    return pts, notes


def _log(rep: CommunityReport, by: str, action: str, note: str | None = None):
    rep.events = [*(rep.events or []), {"at": utcnow().isoformat() + "Z", "by": by, "action": action, "note": note}]


def _promote_if_ready(db: Session, rep: CommunityReport) -> bool:
    """Route to the district queue once enough evidence has accumulated. Returns True if it was just validated."""
    rep.score, notes = evidence_score(rep)
    if rep.status == "pending" and rep.score >= VALIDATE_AT:
        rep.status, rep.validated_at = "validated", utcnow()
        _log(rep, "system", "validated", "; ".join(notes))
        return True
    return False


def submit(db: Session, *, type: str, district_id: int, area: str | None, lat: float | None, lon: float | None, accuracy_m: float | None, description: str | None,
           photo_name: str | None, ref: str, rhash: str, staff: User | None) -> tuple[CommunityReport, dict]:
    rep = CommunityReport(ref=ref, type=type, district_id=district_id, area=area, lat=lat, lon=lon, location_basis="gps" if lat is not None else "manual", accuracy_m=accuracy_m,
                          description=description, photo=photo_name, source="staff" if staff else "citizen", reporter_hash=rhash, reporters=[rhash])
    db.add(rep)
    db.flush()
    info = {"duplicate": False, "already_reported_by_you": False}
    canon = find_duplicate(db, rep)
    if canon:
        info["duplicate"] = True
        rep.status, rep.duplicate_of = "duplicate", canon.id
        _log(rep, "system", "duplicate", f"same site as {canon.ref}")
        if rhash in (canon.reporters or []):
            info["already_reported_by_you"] = True
        else:
            canon.reporters = [*(canon.reporters or []), rhash]
            canon.confirmations = len(canon.reporters) - 1
            if photo_name and not canon.photo:
                canon.photo = photo_name
            _log(canon, "system", "confirmed", f"independent confirmation {rep.ref}")
            if _promote_if_ready(db, canon):
                rep = rep          # the canonical report was promoted; correlation below uses its district
        info["canonical"] = canon
        return rep, info
    if staff:
        rep.status, rep.validated_at = "validated", utcnow()
        rep.score = VALIDATE_AT
        _log(rep, staff.username, "validated", "reported by health staff")
    else:
        _promote_if_ready(db, rep)
        if rep.status == "pending":
            _log(rep, "system", "pending", "; ".join(evidence_score(rep)[1]) or "no corroborating evidence yet")
    return rep, info


# ------------------------------------------------------------------ correlation with risk indicators
def _sites(db: Session, district_id: int, types: list[str]) -> list[CommunityReport]:
    since = utcnow() - timedelta(days=REINFORCE_WINDOW_DAYS)
    return list(db.scalars(select(CommunityReport).where(CommunityReport.district_id == district_id, CommunityReport.duplicate_of.is_(None), CommunityReport.status.in_(["validated", "assigned"]),
                                                        CommunityReport.type.in_(types), CommunityReport.created_at >= since).order_by(CommunityReport.created_at.desc())))


def _largest_cluster(sites: list[CommunityReport]) -> int:
    pts = [s for s in sites if s.lat is not None]
    best = 1 if pts else 0
    for a in pts:
        best = max(best, sum(1 for b in pts if km((a.lat, a.lon), (b.lat, b.lon)) <= CLUSTER_KM))
    return best


def reinforcement(db: Session, district_id: int, category: str, table: dict | None = None) -> dict:
    """What the community reports say about one district x category, set against its current risk level."""
    types = [t for t, v in TYPES.items() if category in v["categories"]]
    sites = _sites(db, district_id, types)
    table = table if table is not None else rv.risk_table(db)
    r = (table.get(district_id) or {}).get(category)
    rank = max(LEVELS.index(r["level"]), LEVELS.index(r["level_7d"])) if r else 0
    flagged = rank >= LEVELS.index("High Alert")
    n = len(sites)
    confirmations = sum(1 + len(s.reporters or []) - 1 for s in sites)
    name = db.scalar(select(District.name).where(District.id == district_id))
    lab = " / ".join(TYPES[t]["label"].lower() for t in types)
    plain = {"Watch": "Moderate Alert", "High Alert": "High Alert", "Critical": "Critical Alert", "Normal": "Normal"}[LEVELS[rank]]
    out = {"district_id": district_id, "district": name, "category": category, "category_label": CATEGORY_LABEL[category], "sites": n, "reports": confirmations, "largest_cluster": _largest_cluster(sites),
           "level": LEVELS[rank], "flagged_high": flagged, "reinforces": bool(flagged and n >= REINFORCE_SITES), "inspection_recommended": bool(not flagged and n >= REINFORCE_SITES), "text": None}
    if out["reinforces"]:
        out["text"] = (f"{confirmations} validated community report(s) of {lab} at {n} separate site(s) in {name} in the last {REINFORCE_WINDOW_DAYS} days back up the "
                       f"{plain} for {CATEGORY_LABEL[category].lower()} risk. Environmental corroboration only — not case evidence; the risk level is unchanged.")
    elif out["inspection_recommended"]:
        out["text"] = (f"{n} validated community reports of {lab} in {name} in the last {REINFORCE_WINDOW_DAYS} days, but {CATEGORY_LABEL[category].lower()} risk is {plain}: "
                       "a field inspection is recommended. Reports alone do not raise the risk level.")
    return out


def note_reinforcement(db: Session, district_id: int) -> int:
    """Write one audit event per open alert that is (newly or more strongly) reinforced. Idempotent. Never touches scores or levels."""
    db.flush()                       # the queries below must see the report that was just validated
    table, n = rv.risk_table(db), 0
    for a in db.scalars(select(Alert).where(Alert.district_id == district_id, Alert.status.in_(["open", "acknowledged", "assigned"]))):
        r = reinforcement(db, district_id, a.category, table)
        if not r["reinforces"]:
            continue
        evs = db.scalars(select(ActionEvent).where(ActionEvent.alert_id == a.id, ActionEvent.event == "community_reinforced")).all()
        prev = max((e.data or {}).get("sites", 0) for e in evs) if evs else 0
        if r["sites"] > prev:
            db.add(ActionEvent(alert_id=a.id, event="community_reinforced", note=r["text"], data={"sites": r["sites"], "reports": r["reports"], "largest_cluster": r["largest_cluster"]}))
            n += 1
    return n


def queue_priority(level: str, reinforced: bool) -> str:
    return "priority" if reinforced else "elevated" if LEVELS.index(level) >= 1 else "routine"


def for_context(db: Session, district_id: int, category: str, table: dict | None = None) -> dict | None:
    """Compact community-evidence block to attach to alerts / briefs / district views (None when no validated report exists)."""
    r = reinforcement(db, district_id, category, table)
    return None if r["sites"] == 0 else {k: r[k] for k in ("sites", "reports", "largest_cluster", "reinforces", "inspection_recommended", "text")}


# ------------------------------------------------------------------ simulated demo reports (refs start with SIM-, so they can never be mistaken for real ones)
def simulate(db: Session, rng) -> int:
    """Demo data: validated environmental reports around the surge districts (to show alert reinforcement) and in a quiet district (to show
    'inspection recommended' without any alert), plus a few pending ones."""
    by_name = {d.name: d for d in db.scalars(select(District))}
    plan = [("NTR", 5, "stagnant_water"), ("Guntur", 4, "mosquito_breeding"), ("Krishna", 3, "stagnant_water"), ("Eluru", 1, "stagnant_water"), ("Anantapur", 4, "stagnant_water"), ("Visakhapatnam", 2, "heat_concern")]
    n = 0
    for name, sites, typ in plan:
        d = by_name.get(name)
        if not d:
            continue
        for i in range(sites):
            lat, lon = d.lat + float(rng.normal(0, 0.012)), d.lon + float(rng.normal(0, 0.012))
            age = timedelta(days=int(rng.integers(0, 9)), hours=int(rng.integers(0, 20)))
            rep = CommunityReport(ref=f"SIM-{n:05d}", type=typ, district_id=d.id, area=f"Ward {i + 3} (demo)", lat=round(lat, 4), lon=round(lon, 4), location_basis="gps", description="Demo data: simulated report",
                                  status="validated", source="citizen", score=2, reporter_hash=f"sim{n}", reporters=[f"sim{n}", f"sim{n}b"][: 1 + int(i % 2)], created_at=utcnow() - age, validated_at=utcnow() - age)
            rep.confirmations = len(rep.reporters) - 1
            rep.events = [{"at": (utcnow() - age).isoformat() + "Z", "by": "system", "action": "validated", "note": "demo data"}]
            db.add(rep)
            n += 1
    for name in ("Kurnool", "Tirupati"):
        d = by_name.get(name)
        if d:
            db.add(CommunityReport(ref=f"SIM-{n:05d}", type="stagnant_water", district_id=d.id, area="Near the canal (demo)", location_basis="manual", description="Demo data: simulated report", status="pending",
                                   source="citizen", score=0, reporter_hash=f"sim{n}", reporters=[f"sim{n}"], events=[{"at": utcnow().isoformat() + "Z", "by": "system", "action": "pending", "note": "demo data"}]))
            n += 1
    db.flush()
    for d in by_name.values():
        note_reinforcement(db, d.id)
    return n
