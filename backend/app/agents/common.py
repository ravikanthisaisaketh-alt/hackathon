"""Shared definitions for the agent pipeline: categories, levels, tunable settings."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AppConfig
from ..reference import DISEASES

CATEGORIES = ("vector_borne", "waterborne", "heat")
CATEGORY_LABEL = {"vector_borne": "Vector-borne", "waterborne": "Water-borne", "heat": "Heat"}
DISEASES_BY_CAT: dict[str, list[str]] = {c: [d for d, _, g in DISEASES if g == c] for c in CATEGORIES}
CATEGORY_OF: dict[str, str] = {d: g for d, _, g in DISEASES}
DISEASE_NAME = {d: n for d, n, _ in DISEASES}

LEVELS = ("Normal", "Watch", "High Alert", "Critical")
LEVEL_RANK = {l: i for i, l in enumerate(LEVELS)}


@dataclass
class RiskSettings:
    """Risk-score tunables. Score = 100 * (W_EVID*E + W_WX*W*(GATE + (1-GATE)*E)); see agents/risk.py."""
    watch: float = 20.0
    high: float = 45.0
    critical: float = 70.0
    w_evidence: float = 0.70
    w_weather: float = 0.30
    weather_gate: float = 0.5          # weather counts at most this fraction unless cases corroborate
    growth_full_at: float = 1.0        # +100% over a fortnight = full growth score
    level_full_at: float = 3.0         # 3x seasonal/local baseline = full level score
    min_cases_for_confidence: int = 25
    projection_cap: float = 0.20       # a projection may add at most this much evidence over today's


@dataclass
class DetectionSettings:
    window_weeks: int = 8
    z_watch: float = 2.0
    z_alert: float = 3.0
    min_cases: int = 10
    min_ratio: float = 1.5
    backlog_low_frac: float = 0.30
    gap_low_frac: float = 0.20
    recent_weeks: int = 6              # how many recent weeks get classified each run


def _load(db: Session, key: str, cls):
    row = db.get(AppConfig, key)
    base = cls()
    if row:
        for k, v in row.value.items():
            if hasattr(base, k):
                setattr(base, k, type(getattr(base, k))(v))
    return base


def risk_settings(db: Session) -> RiskSettings:
    return _load(db, "risk", RiskSettings)


def detection_settings(db: Session) -> DetectionSettings:
    return _load(db, "detection", DetectionSettings)


def level_for(score: float, s: RiskSettings) -> str:
    return "Critical" if score >= s.critical else "High Alert" if score >= s.high else "Watch" if score >= s.watch else "Normal"


def sat(x: float) -> float:
    return x / (1.0 + x) if x > 0 else 0.0


def clip01(x: float) -> float:
    return 0.0 if (x is None or (isinstance(x, float) and math.isnan(x))) else max(0.0, min(1.0, x))


def trace_step(agent: str, started: float, summary: str, **extra) -> dict:
    import time
    return {"agent": agent, "duration_ms": int((time.time() - started) * 1000), "summary": summary, "t": time.time(), **extra}
