"""The spec's CRITICAL weighting rule, tested directly on the scoring maths."""
import pandas as pd
import pytest

from app.agents.common import DetectionSettings, RiskSettings, level_for
from app.agents.risk import evidence, rank_key, score_formula

CFG, DET = RiskSettings(), DetectionSettings()


def weekly(vals):
    idx = pd.date_range("2026-01-05", periods=len(vals), freq="7D")
    return pd.Series([float(v) for v in vals], index=idx)


def test_weather_alone_can_never_reach_watch():
    # Perfect storm of weather, zero case evidence
    s = score_formula(E=0.0, W=1.0, cfg=CFG)
    assert s <= 15.01 and level_for(s, CFG) == "Normal"


def test_rising_cases_beat_bad_weather_regardless_of_weather_score():
    rising_good_weather = score_formula(E=0.6, W=0.0, cfg=CFG)
    flat_worst_weather = score_formula(E=0.0, W=1.0, cfg=CFG)
    assert rising_good_weather > flat_worst_weather * 2
    assert level_for(rising_good_weather, CFG) != "Normal" and level_for(flat_worst_weather, CFG) == "Normal"


def test_weather_counts_more_when_cases_corroborate():
    assert score_formula(0.8, 1.0, CFG) - score_formula(0.8, 0.0, CFG) > score_formula(0.0, 1.0, CFG) - score_formula(0.0, 0.0, CFG)


def test_case_growth_evidence_vs_flat():
    flat = evidence(weekly([100] * 12), CFG, DET)
    rising = evidence(weekly([100] * 8 + [110, 140, 190, 260]), CFG, DET)
    assert rising["E"] > 0.6 > flat["E"] and flat["E"] < 0.2
    assert rising["growth"] > 0.5


def test_tiny_counts_do_not_create_evidence():
    big = evidence(weekly([100] * 8 + [110, 140, 190, 260]), CFG, DET)
    tiny = evidence(weekly([2] * 8 + [2, 3, 4, 6]), CFG, DET)        # same relative growth, trivial numbers
    assert tiny["E"] < big["E"] * 0.5


def test_missing_latest_week_is_not_zero():
    s = weekly([100] * 10 + [120, 150])
    s.iloc[-1] = float("nan")
    e = evidence(s, CFG, DET)
    assert e["recent"] > 90 and e["confidence"] < evidence(weekly([100] * 10 + [120, 150]), CFG, DET)["confidence"]


def test_backlog_spike_is_smoothed():
    raw = weekly([100] * 10 + [8, 260])
    assert evidence(raw, CFG, DET, latest_flag="backlog_artifact")["E"] < evidence(raw, CFG, DET)["E"] * 0.7


def test_density_is_only_a_tiebreaker():
    dense_low = {"level_rank": 1, "score": 30.2}
    sparse_high = {"level_rank": 1, "score": 40.0}
    assert rank_key(sparse_high, density=10) < rank_key(dense_low, density=5000)          # higher score wins despite density
    a, b = {"level_rank": 1, "score": 40.2}, {"level_rank": 1, "score": 39.8}              # same rounded score -> density decides
    assert rank_key(a, density=100) > rank_key(b, density=900)
    assert rank_key({"level_rank": 2, "score": 46}, 1) < rank_key({"level_rank": 1, "score": 44.9}, 99999)   # level always dominates
