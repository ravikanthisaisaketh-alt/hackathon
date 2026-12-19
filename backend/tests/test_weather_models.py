"""Feature 1 (9.4 #4): disease-specific environmental models."""
import pandas as pd
import pytest

from app.agents import weather_models as wm

REF = pd.Timestamp("2026-12-18")


def frames(rain=None, tmax=None, tmin=None, rh=None, atmax=None, fc_rain=None, fc_tmax=None, fc_tmin=None, days=40):
    """Observed (days ending REF) and 7-day forecast frames. Each arg is a constant or a callable(i) with i=days ago."""
    g = lambda v, d: (v if callable(v) else (lambda i: d if v is None else v))
    rain, tmax, tmin, rh, atmax = g(rain, 0.0), g(tmax, 31.0), g(tmin, 23.0), g(rh, 60.0), g(atmax, 35.0)
    idx = pd.date_range(end=REF, periods=days)
    o = pd.DataFrame({"tmax": [tmax(days - 1 - n) for n in range(days)], "tmin": [tmin(days - 1 - n) for n in range(days)],
                      "atmax": [atmax(days - 1 - n) for n in range(days)], "rain": [rain(days - 1 - n) for n in range(days)],
                      "rh": [rh(days - 1 - n) for n in range(days)]}, index=idx)
    fidx = pd.date_range(REF + pd.Timedelta(days=1), periods=7)
    fr = (lambda j: fc_rain) if not callable(fc_rain) else fc_rain
    ft = (lambda j: fc_tmax) if not callable(fc_tmax) else fc_tmax
    f = pd.DataFrame({"tmax": [(ft(j) if fc_tmax is not None else 31.0) for j in range(7)], "tmin": [fc_tmin if fc_tmin is not None else 23.0] * 7,
                      "atmax": [35.0] * 7, "rain": [(fr(j) if fc_rain is not None else 0.0) for j in range(7)], "rh": [60.0] * 7, "pprob": [0.0] * 7}, index=fidx)
    return o, f


def run(o, f, rel=0.3, err=1.0):
    models, feat = wm.evaluate(o, f, REF, rel, err)
    return models, feat


def fired(models, cat):
    return set(models[cat]["triggered"])


# ---------------------------------------------------------------- vector-borne
def test_vector_rain_and_standing_water_trigger_breeding_window():
    wet = lambda i: 45.0 if i in (3, 4, 5) else (8.0 if 14 <= i <= 34 else 1.0)        # 3-day downpour recently, steady rain 2-5 weeks ago
    o, f = frames(rain=wet, rh=80.0, tmax=31.0, tmin=24.0)
    m, _ = run(o, f)
    v = m["vector_borne"]
    assert {"v_standing", "v_breeding"} <= fired(m, "vector_borne") and v["index"] > 0.4
    assert "standing water" in v["headline"].lower()
    pat = {p["id"]: p for p in v["patterns"]}
    assert pat["v_standing"]["value"] >= 130 and pat["v_standing"]["rule"] and pat["v_standing"]["window"] == "last 14 days"


def test_dry_weather_triggers_nothing_and_dry_spell_inhibitor_shows():
    o, f = frames(rain=0.0, rh=75.0)
    m, _ = run(o, f)
    v = m["vector_borne"]
    assert v["triggered"] == [] and v["index"] < 0.1 and "no pattern triggered" in v["headline"]
    inh = {p["id"]: p for p in v["patterns"] if p["kind"] == "inhibitor"}
    assert inh["v_dry"]["strength"] > 0 and v["gates"]["dry"] == 0.4


def test_humidity_alone_does_not_create_vector_risk_without_rain():
    o, f = frames(rain=0.0, rh=90.0, tmax=31.0, tmin=24.0)
    assert run(o, f)[0]["vector_borne"]["index"] < 0.1


def test_forecast_rain_alone_fires_only_the_forecast_pattern():
    o, f = frames(rain=0.5, fc_rain=15.0)
    m, _ = run(o, f)
    assert fired(m, "vector_borne") == {"v_forecast"}


def test_cold_or_extreme_temperature_inhibits_breeding():
    rain = lambda i: 12.0
    warm = run(*frames(rain=rain, tmax=31, tmin=24, rh=80))[0]["vector_borne"]["index"]
    cold = run(*frames(rain=rain, tmax=22, tmin=12, rh=80))[0]["vector_borne"]["index"]
    assert cold < warm * 0.6


def test_each_vector_disease_has_its_own_weighting():
    sustained = lambda i: 14.0 if 14 <= i <= 34 else 0.5        # long steady rain 2-5 weeks ago, little recently  -> malaria-type
    pulse = lambda i: 55.0 if i in (2, 3, 4) else 0.5            # short heavy pulse recently                        -> dengue-type
    a = run(*frames(rain=sustained, rh=60.0))[0]["vector_borne"]["by_disease"]
    b = run(*frames(rain=pulse, rh=60.0))[0]["vector_borne"]["by_disease"]
    assert a["malaria"] > a["dengue"]
    assert b["dengue"] > b["malaria"]
    assert set(a) == {"dengue", "malaria", "chikungunya"}


# ---------------------------------------------------------------- waterborne
def test_prolonged_rain_and_flood_trigger_waterborne():
    rain = lambda i: 38.0 if i <= 4 else 0.0                      # 5 wet days running, ~114 mm per 3 days
    m, _ = run(*frames(rain=rain))
    assert {"w_prolonged", "w_flood"} <= fired(m, "waterborne") and m["waterborne"]["index"] > 0.4


def test_single_wet_day_is_not_prolonged_rain():
    m, _ = run(*frames(rain=lambda i: 25.0 if i == 2 else 0.0))
    assert "w_prolonged" not in fired(m, "waterborne")


def test_first_flush_after_dry_spell():
    rain = lambda i: 14.0 if i <= 4 else 0.0                       # dry for weeks, then ~70 mm in the last week
    m, _ = run(*frames(rain=rain))
    assert "w_flush" in fired(m, "waterborne")
    wet_before = run(*frames(rain=lambda i: 14.0 if i <= 4 else 3.0))[0]
    assert "w_flush" not in fired(wet_before, "waterborne")


def test_heat_and_dry_spell_concentrates_contamination():
    m, _ = run(*frames(rain=0.0, tmax=39.5, tmin=27))
    assert "w_heat_dry" in {p["id"] for p in m["waterborne"]["patterns"] if p["triggered"]} or m["waterborne"]["index"] > 0


def test_forecast_downpour_fires_forecast_pattern():
    m, _ = run(*frames(rain=0.0, fc_rain=lambda j: 45.0 if j in (2, 3, 4) else 0.0))
    assert "w_forecast" in fired(m, "waterborne")


# ---------------------------------------------------------------- heat
def test_consecutive_extreme_heat_days_trigger_heat_model():
    tmax = lambda i: 42.0 if i in (0, 1, 2) else 33.0               # last 3 observed days >= 40
    m, _ = run(*frames(tmax=tmax, tmin=29, atmax=lambda i: 46.0 if i <= 2 else 36.0))
    h = m["heat"]
    pat = {p["id"]: p for p in h["patterns"]}
    assert "h_streak" in fired(m, "heat") and pat["h_streak"]["value"] >= 3 and h["index"] > 0.4
    assert "consecutive extreme-heat" in h["headline"].lower()


def test_heat_streak_continues_into_the_forecast():
    m, feat = run(*frames(tmax=lambda i: 41.0 if i <= 1 else 33.0, fc_tmax=lambda j: 41.5 if j < 3 else 33.0))
    assert feat["hot_streak"] == 5          # 2 observed + 3 forecast days
    assert "h_streak" in fired(m, "heat")


def test_one_hot_day_is_not_a_streak_and_cool_weather_is_clear():
    m, _ = run(*frames(tmax=lambda i: 41.0 if i == 3 else 33.0))
    assert "h_streak" not in fired(m, "heat")
    assert run(*frames())[0]["heat"]["triggered"] == [] and run(*frames())[0]["heat"]["index"] == 0


def test_warm_nights_pattern():
    m, _ = run(*frames(tmin=lambda i: 30.5 if i <= 2 else 24.0, tmax=37))
    assert "h_nights" in fired(m, "heat")


# ---------------------------------------------------------------- cross-cutting
def test_categories_are_independent_not_one_combined_score():
    flood, _ = run(*frames(rain=lambda i: 40.0 if i <= 4 else 0.0, tmax=30))
    assert fired(flood, "waterborne") and not fired(flood, "heat")
    heat, _ = run(*frames(rain=0.0, tmax=lambda i: 43.0 if i <= 3 else 33.0))
    assert fired(heat, "heat") and not (fired(heat, "vector_borne") & {"v_standing", "v_breeding"}) and not fired(heat, "waterborne") - {"w_heat_dry"}


def test_every_pattern_explains_itself():
    m, _ = run(*frames(rain=lambda i: 20.0, tmax=41))
    for cat, model in m.items():
        assert model["patterns"] and model["headline"] and 0 <= model["index"] <= 1 and len(model["range"]) == 2
        for p in model["patterns"]:
            assert {"id", "label", "rule", "value", "unit", "threshold", "strength", "triggered", "window", "kind"} <= set(p)
            assert 0 <= p["strength"] <= 1 and p["rule"] and p["window"]


def test_forecast_uncertainty_widens_the_range():
    o, f = frames(rain=2.0, fc_rain=lambda j: 14.0)
    narrow = run(o, f, rel=0.1, err=0.3)[0]["vector_borne"]["range"]
    wide = run(o, f, rel=0.7, err=2.5)[0]["vector_borne"]["range"]
    assert (wide[1] - wide[0]) >= (narrow[1] - narrow[0]) and wide[0] <= narrow[0] + 1e-9 and wide[1] >= narrow[1] - 1e-9
