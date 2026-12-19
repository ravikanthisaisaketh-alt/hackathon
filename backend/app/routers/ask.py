import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..agents import qa
from ..db import get_db
from ..deps import current_user
from ..models import ChatMessage, User

router = APIRouter(prefix="/api", tags=["ask"])
_HITS: dict[int, deque] = defaultdict(deque)


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


MAX_KEPT = 500          # messages kept per user; older ones are dropped
CONTEXT_TURNS = 40      # most recent messages given to the AI as conversation context


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    page: str | None = Field(default=None, max_length=60, pattern=r"^[a-z0-9/]*$")   # which page the chat widget is on (context only)


def _throttle(user: User, msg: str):
    now, q = time.time(), _HITS[user.id]          # 15 requests / minute / user (protects AI spend)
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 15:
        raise HTTPException(429, msg)
    q.append(now)


def _context(db: Session, user: User) -> list[dict]:
    """The user's own recent conversation, read from the database (never from the browser)."""
    rows = db.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id.desc()).limit(CONTEXT_TURNS)).all()
    return [{"role": r.role, "content": r.content[:1500]} for r in reversed(rows)]


def _remember(db: Session, user: User, question: str | None, result: dict):
    if question is not None:
        db.add(ChatMessage(user_id=user.id, role="user", content=question))
    db.add(ChatMessage(user_id=user.id, role="assistant", content=result["answer"], meta={k: v for k, v in result.items() if k != "answer"}))
    db.flush()
    old = db.scalars(select(ChatMessage.id).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id.desc()).offset(MAX_KEPT)).all()
    if old:
        db.execute(delete(ChatMessage).where(ChatMessage.id.in_(old)))
    db.commit()


@router.post("/ask")
def ask(body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _throttle(user, "Too many questions — please wait a moment.")
    result = qa.answer(db, body.question, _context(db, user), body.page)
    _remember(db, user, body.question, result)
    return result


@router.get("/ask/briefing")
def briefing(ai: bool = True, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """One-click situation briefing, assembled from pre-computed results (optionally with an AI executive summary)."""
    _throttle(user, "Too many requests — please wait a moment.")
    result = qa.briefing(db, use_ai=ai)
    _remember(db, user, "Situation briefing", result)
    return result


@router.get("/ask/history")
def history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """This user's saved conversation, oldest first. Other users' conversations are never returned."""
    rows = db.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id)).all()
    return [{"id": r.id, "role": r.role, "content": r.content, "meta": r.meta, "at": r.created_at.isoformat() + "Z"} for r in rows]


@router.delete("/ask/history")
def clear_history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.execute(delete(ChatMessage).where(ChatMessage.user_id == user.id)).rowcount
    db.commit()
    return {"cleared": n}


@router.get("/ask/suggestions")
def suggestions(_: User = Depends(current_user)):
    return ["Which districts have the highest dengue risk this week?", "Which hospitals may face bed shortages?", "Where could patients or medicines be redistributed?",
            "Which districts are most at risk of waterborne disease?", "Which spikes might just be reporting problems?", "Where could the outbreak spread next?",
            "What actions are waiting for my approval?", "How accurate have the predictions been?"]
