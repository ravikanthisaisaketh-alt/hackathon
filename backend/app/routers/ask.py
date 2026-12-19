import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agents import qa
from ..db import get_db
from ..deps import current_user
from ..models import User

router = APIRouter(prefix="/api", tags=["ask"])
_HITS: dict[int, deque] = defaultdict(deque)


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    history: list[Turn] = Field(default_factory=list, max_length=12)


@router.post("/ask")
def ask(body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    now, q = time.time(), _HITS[user.id]          # 15 questions / minute / user (protects LLM spend)
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 15:
        raise HTTPException(429, "Too many questions — please wait a moment.")
    q.append(now)
    return qa.answer(db, body.question, [t.model_dump() for t in body.history])


@router.get("/ask/briefing")
def briefing(ai: bool = True, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """One-click situation briefing, assembled from pre-computed results (optionally with a Claude executive summary)."""
    now, q = time.time(), _HITS[user.id]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 15:
        raise HTTPException(429, "Too many requests — please wait a moment.")
    q.append(now)
    return qa.briefing(db, use_ai=ai)


@router.get("/ask/suggestions")
def suggestions(_: User = Depends(current_user)):
    return ["Which districts have the highest dengue risk this week?", "Which hospitals may face bed shortages?", "Where could patients or medicines be redistributed?",
            "Which districts are most at risk of waterborne disease?", "Which spikes might just be reporting problems?", "Where could the outbreak spread next?",
            "What actions are waiting for my approval?", "How accurate have the predictions been?"]
