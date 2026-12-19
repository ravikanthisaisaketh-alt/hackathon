import pytest

from app.services.readiness import StatusIn, band, ramp, score_facility


def test_ramp_bounds():
    assert ramp(0.0, 0.05, 0.30) == 0 and ramp(1.0, 0.05, 0.30) == 100
    assert ramp(0.175, 0.05, 0.30) == pytest.approx(50)


def healthy(**kw):
    base = dict(general_beds_total=100, general_beds_occupied=50, icu_beds_total=10, icu_beds_occupied=4, ventilators_total=5,
                ventilators_in_use=1, oxygen_cylinders_available=30, doctors_sanctioned=10, doctors_present=10,
                nurses_sanctioned=30, nurses_present=30)
    return StatusIn(**{**base, **kw})


GOOD = [("ors", 1000, 50), ("iv_fluids", 1000, 50)]


def test_healthy_facility_is_ready():
    r = score_facility(healthy(), GOOD)
    assert r["band"] == "Ready" and r["score"] >= 90 and not r["flags"]


def test_full_hospital_is_overstretched():
    r = score_facility(healthy(general_beds_occupied=99, icu_beds_occupied=10, doctors_present=4, nurses_present=10),
                       [("ors", 20, 50)])
    assert r["band"] == "Overstretched" and r["score"] < 25
    assert any("Low stock" in f for f in r["flags"])


def test_single_stockout_caps_band_even_if_everything_else_is_perfect():
    r = score_facility(healthy(), GOOD + [("zinc", 50, 50)])  # 1 day of cover
    assert r["score"] > 75 and r["band"] == "Strained"
    assert any("stock-out" in f for f in r["flags"])


def test_missing_components_are_excluded_not_zeroed():
    s = StatusIn(general_beds_total=100, general_beds_occupied=50)  # nothing else reported
    r = score_facility(s, [])
    assert r["components"]["beds"] == 100 and r["components"]["icu"] is None and r["score"] == 100
    assert "No supply report on file" in r["flags"]


def test_no_status_means_no_score():
    r = score_facility(None, [])
    assert r["score"] is None and r["band"] is None


def test_zero_daily_use_is_not_a_division_error():
    assert score_facility(healthy(), [("ors", 0, 0)])["components"]["supplies"] == 100


def test_no_icu_is_flagged():
    r = score_facility(healthy(icu_beds_total=0, icu_beds_occupied=0), GOOD)
    assert "No ICU beds" in r["flags"] and r["components"]["icu"] is None


@pytest.mark.parametrize("score,expected", [(75, "Ready"), (74.9, "Strained"), (50, "Strained"), (49.9, "Overstretched"), (None, None)])
def test_band_edges(score, expected):
    assert band(score) == expected


def test_unreported_icu_staff_and_ventilators_are_unknown_not_empty_or_fully_staffed():
    full = score_facility(healthy(general_beds_occupied=95), GOOD)
    s = healthy(general_beds_occupied=95, icu_beds_occupied=None, doctors_present=None, nurses_present=None, ventilators_in_use=None)
    r = score_facility(s, GOOD)
    assert r["components"]["icu"] is None and r["components"]["staff"] is None                       # left out, not treated as 100% free / fully staffed
    assert "ICU occupancy not reported" in r["flags"] and "Staff attendance not fully reported" in r["flags"]
    assert r["score"] is not None and r["score"] <= full["score"] + 1                               # unknown must never make a hospital look better than known-good data
    wrongly_zero = score_facility(healthy(general_beds_occupied=95, icu_beds_occupied=0, doctors_present=10, nurses_present=30, ventilators_in_use=0), GOOD)
    assert wrongly_zero["components"]["icu"] == 100.0                                                 # ...which is what treating missing as zero used to give
