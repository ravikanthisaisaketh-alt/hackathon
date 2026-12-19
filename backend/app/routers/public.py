"""PUBLIC endpoints (no sign-in) for the citizen / community reporting form. Accepts only environmental hazard reports — no personal or
health data — and is throttled per client address. Staff who are signed in may use the same endpoint; their reports are auto-validated."""
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import CommunityReport, District, User
from ..security import decode_token
from ..services import community as cm

router = APIRouter(prefix="/api/public", tags=["public"])
_HITS: dict[str, deque] = defaultdict(deque)
_LOOKUPS: dict[str, deque] = defaultdict(deque)
_bearer = HTTPBearer(auto_error=False)


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _throttle(store: dict, key: str, limit: int, window: int) -> None:
    now, q = time.time(), store[key]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many reports from this device just now. Please try again in a few minutes.")
    q.append(now)


def _staff(creds: HTTPAuthorizationCredentials | None, db: Session) -> User | None:
    """A valid staff token upgrades the report; an invalid or missing one simply means 'citizen' (never an error)."""
    if creds is None:
        return None
    payload = decode_token(creds.credentials)
    u = db.get(User, int(payload["sub"])) if payload else None
    return u if u and u.is_active else None


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    s = get_settings()
    return {"types": [{"id": k, "label": v["label"], "hint": v["hint"]} for k, v in cm.TYPES.items()],
            "districts": [{"id": d.id, "name": d.name} for d in db.scalars(select(District).order_by(District.name))],
            "limits": {"description": 300, "area": 120, "photo_mb": s.community_photo_max_bytes // (1024 * 1024)},
            "privacy": "This form collects only the hazard, its place and an optional photo. Do not enter names, phone numbers or health details, and do not photograph people. "
                       "Photos are stripped of hidden location data and are seen only by health staff."}


@router.post("/reports")
async def create_report(request: Request, type: str = Form(...), district_id: int | None = Form(None), area: str | None = Form(None), lat: float | None = Form(None), lon: float | None = Form(None),
                        accuracy_m: float | None = Form(None), description: str | None = Form(None), website: str | None = Form(None), photo: UploadFile | None = File(None),
                        creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)):
    s = get_settings()
    ip = _client(request)
    _throttle(_HITS, ip, s.community_rate_limit, s.community_rate_window_s)
    if website:                                    # honeypot: a human never sees this field. Pretend success, store nothing.
        return {"ok": True, "reference": "EWS-" + "X" * 6, "duplicate": False, "status": "pending", "message": "Thank you. Your report has been received."}
    if type not in cm.TYPES:
        raise HTTPException(422, "Choose what you are reporting.")
    area_c, desc_c = cm.clean_text(area, 120), cm.clean_text(description, 300)
    for text in (area_c, desc_c):
        if (msg := cm.pii_problem(text)):
            raise HTTPException(422, msg)
    lat_ok = lat is not None and lon is not None
    if (lat is None) != (lon is None):
        raise HTTPException(422, "Location needs both latitude and longitude.")
    if lat_ok:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(422, "That location is not valid.")
        did = cm.district_at(db, lat, lon)
        if did is None:
            raise HTTPException(422, "That location is outside Andhra Pradesh. Choose the district manually instead.")
        lat, lon = round(lat, 4), round(lon, 4)         # ~11 m: enough to find a puddle, not a doorstep
    else:
        if district_id is None or not db.get(District, district_id):
            raise HTTPException(422, "Share your location or choose a district.")
        if not area_c:
            raise HTTPException(422, "Add the village, ward or landmark so staff can find the place.")
        did = district_id
    if accuracy_m is not None and not 0 <= accuracy_m <= 100_000:
        accuracy_m = None
    ref = cm.new_ref(db)
    photo_name = None
    if photo is not None and photo.filename:
        data = await photo.read(s.community_photo_max_bytes + 1)
        if len(data) > s.community_photo_max_bytes:
            raise HTTPException(413, f"Photo is too large (limit {s.community_photo_max_bytes // (1024 * 1024)} MB).")
        try:
            photo_name = cm.save_photo(data, ref)
        except cm.PhotoError as e:
            raise HTTPException(422, str(e))
    staff = _staff(creds, db)
    if staff is not None and staff.role not in ("field_worker", "dmho", "admin"):
        staff = None
    rep, info = cm.submit(db, type=type, district_id=did, area=area_c, lat=lat, lon=lon, accuracy_m=accuracy_m, description=desc_c, photo_name=photo_name, ref=ref,
                          rhash=cm.reporter_hash(ip if staff is None else f"staff:{staff.id}"), staff=staff)
    canon = info.get("canonical")
    if rep.status == "validated" or (canon is not None and canon.status == "validated"):
        cm.note_reinforcement(db, did)
    db.commit()
    msg = ("You already reported this place — thank you, nothing more is needed." if info["already_reported_by_you"] else
           "This place was already reported. Your report was added as a confirmation, which helps health staff act sooner." if info["duplicate"] else
           "Thank you. Your report was sent to the district health team." if rep.status == "validated" else
           "Thank you. Your report has been received; staff will review it, and a second report from the same place helps it move faster.")
    return {"ok": True, "reference": rep.ref, "duplicate": info["duplicate"], "status": rep.status, "message": msg}


@router.get("/reports/{ref}")
def report_status(ref: str, request: Request, db: Session = Depends(get_db)):
    """The reporter's only view: a status line. No location, no photo, no other reports."""
    _throttle(_LOOKUPS, _client(request), 30, 600)
    rep = db.scalar(select(CommunityReport).where(CommunityReport.ref == ref.strip().upper()))
    if not rep:
        raise HTTPException(404, "No report with that reference.")
    return {"reference": rep.ref, "status": rep.status, "status_label": cm.STATUS_LABEL[rep.status], "received": rep.created_at.date().isoformat()}
