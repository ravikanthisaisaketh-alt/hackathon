import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import District, User
from ..security import create_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Tiny in-memory login throttle: 8 failures / 5 min per (ip, username). Single-process MVP only;
# use Redis or a gateway rate limiter if this is ever scaled out.
_FAILS: dict[tuple, deque] = defaultdict(deque)
_WINDOW_S, _MAX_FAILS = 300, 8
_DUMMY_HASH = hash_password("not-a-real-password")  # equalise timing for unknown usernames


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def user_out(u: User, db: Session) -> dict:
    d = db.get(District, u.district_id) if u.district_id else None
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role,
            "district_id": u.district_id, "district": d.name if d else None}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    key = (request.client.host if request.client else "?", body.username.lower())
    q, now = _FAILS[key], time.time()
    while q and now - q[0] > _WINDOW_S:
        q.popleft()
    if len(q) >= _MAX_FAILS:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again in a few minutes.")
    user = db.scalar(select(User).where(User.username == body.username))
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not (user and user.is_active and ok):
        q.append(now)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    _FAILS.pop(key, None)
    token, ttl = create_token(user.id, user.role)
    return {"access_token": token, "token_type": "bearer", "expires_in": ttl, "user": user_out(user, db)}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return user_out(user, db)
