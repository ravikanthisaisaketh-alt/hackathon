"""9.4 #6: outbreak / heatwave scenario simulator — lever arithmetic, best/expected/worst ordering, strategy comparison."""
import copy

import pytest

from app.agents import demand as dm
from app.agents import scenarios as sc

DA = dm.merge_assumptions(None)
DIS = ["dengue", "malaria", "chikungunya", "diarrheal", "heat_illness"]


def dist(i, name, level="High Alert", pred=None, recent=None, base=None, lo=0.8, hi=1.3):
    pred = pred or {"dengue": 100.0, "malaria": 10.0, "chikungunya": 20.0, "diarrheal": 300.0, "heat_illness": 40.0}
    recent = recent or {k: v for k, v in pred.items()}                          # flat: week 1 == recent, so there is no momentum
    base = base or {k: v * 0.8 for k, v in pred.items()}
    return {"id": i, "name": name, "pop": 2_000_000, "eff_level": level, "score": 60.0, "recent": recent,
            "diseases": {d: {"predicted": pred[d], "baseline": base[d], "surge": max(0.0, pred[d] - base[d])} for d in DIS},
            "band": {c: {"lo": lo, "hi": hi} for c in ("vector_borne", "waterborne", "heat")}}


def ready_for(i):
    return {"beds_total": 1000, "beds_occupied": 400 if i == 3 else 700, "icu_total": 60, "icu_occupied": 40, "vacant_nurses": 5, "vacant_doctors": 1,
            "stock": {"ors": {"units": 5000.0, "daily_use": 200.0}, "iv_fluids": {"units": 3000.0, "daily_use": 100.0}, "paracetamol": {"units": 4000.0, "daily_use": 100.0},
                      "dengue_test_kits": {"units": 150.0, "daily_use": 20.0}}}


def world():
    ds = [dist(1, "Alpha"), dist(2, "Bravo"), dist(3, "Quiet", level="Normal")]
    return ds, {d["id"]: ready_for(d["id"]) for d in ds}


def S(**kw):
    base = {"name": "t", "horizon_weeks": 4, "rain_weeks": 0, "heat_weeks": 0, "shocks": []}
    base.update(kw)
    return sc.validate(base, [], {1, 2, 3})[0]


def series(d, dis, scenario, variant="expected", ints=None, in_scope=True):
    return sc.disease_series(d, dis, scenario, ints or [], variant, sc.DEFAULT_ASSUMPTIONS, in_scope)


# ------------------------------------------------------------------ baseline and ordering
def test_without_levers_week_one_is_the_forecast_and_flat_cases_stay_flat():
    d = dist(1, "Alpha")
    s = series(d, "dengue", S())
    assert s[0] == pytest.approx(100.0) and s == pytest.approx([100.0] * 4)           # recent == predicted -> no growth to fade


def test_growth_fades_geometrically():
    d = dist(1, "Alpha", recent={"dengue": 50.0, "malaria": 10.0, "chikungunya": 20.0, "diarrheal": 300.0, "heat_illness": 40.0})      # +100% into week 1
    s = series(d, "dengue", S())
    g1 = 1.0
    assert s[0] == 100.0 and s[1] == pytest.approx(100 * (1 + g1 * 0.6)) and s[2] == pytest.approx(s[1] * (1 + g1 * 0.36))


def test_best_le_expected_le_worst_on_every_total():
    ds, ready = world()
    out = sc.run(ds, ready, DA, S(rain_weeks=2, shocks=[{"district_id": 1, "category": "all", "multiplier": 1.5}]), [])
    v = out["results"]["no_action"]["variants"]
    for k in ("cases_total", "peak_cases", "beds_needed", "icu_needed", "medicine_surge_units", "admissions_total"):
        assert v["best"][k] <= v["expected"][k] <= v["worst"][k], k
    assert v["best"]["cases_total"] < v["worst"]["cases_total"]


def test_output_is_labelled_as_scenarios_not_predictions():
    ds, ready = world()
    out = sc.run(ds, ready, DA, S(), [])
    assert "not predictions" in out["disclaimer"] and any("not estimated from the data" in l for l in out["assumptions"])


# ------------------------------------------------------------------ levers
def test_cases_double_in_one_district_only():
    ds, ready = world()
    base = sc.run(ds, ready, DA, S(), [])["results"]["no_action"]["variants"]["expected"]["districts"]
    shock = sc.run(ds, ready, DA, S(shocks=[{"district_id": 1, "category": "all", "multiplier": 2.0}]), [])["results"]["no_action"]["variants"]["expected"]["districts"]
    b, s = {r["district_id"]: r for r in base}, {r["district_id"]: r for r in shock}
    assert s[1]["cases_total"] == pytest.approx(2 * b[1]["cases_total"], abs=2) and s[2]["cases_total"] == b[2]["cases_total"] and s[3]["cases_total"] == b[3]["cases_total"]
    assert s[1]["beds_needed"] > b[1]["beds_needed"]


def test_a_category_shock_leaves_other_categories_alone():
    d = dist(1, "Alpha")
    sh = S(shocks=[{"district_id": 1, "category": "vector_borne", "multiplier": 3.0}])
    assert series(d, "dengue", sh)[0] == pytest.approx(300.0) and series(d, "diarrheal", sh)[0] == pytest.approx(300.0) and series(d, "heat_illness", sh)[0] == pytest.approx(40.0)


def test_heavy_rain_acts_with_the_right_lag_per_category():
    d = dist(1, "Alpha")
    s0, s2 = S(), S(rain_weeks=2)
    v0, v2 = series(d, "dengue", s0), series(d, "dengue", s2)
    assert v2[0] == v0[0] and v2[1] == v0[1]                                              # vector-borne: 2-week breeding lag, nothing yet
    assert v2[2] == pytest.approx(v0[2] * 1.10) and v2[3] == pytest.approx(v0[3] * 1.10 ** 2)
    w0, w2 = series(d, "diarrheal", s0), series(d, "diarrheal", s2)
    assert w2[0] == w0[0] and w2[1] == pytest.approx(w0[1] * 1.14) and w2[2] == pytest.approx(w0[2] * 1.14 ** 2) and w2[3] == pytest.approx(w0[3] * 1.14 ** 2)   # stops after the 2 rain weeks
    assert series(d, "heat_illness", s2) == series(d, "heat_illness", s0)               # rain does not drive heat illness


def test_more_rain_weeks_never_means_fewer_cases():
    d = dist(1, "Alpha")
    prev = None
    for n in range(0, 5):
        tot = sum(sum(series(d, dis, S(rain_weeks=n))) for dis in DIS)
        assert prev is None or tot >= prev
        prev = tot


def test_heatwave_raises_heat_illness_immediately_and_nothing_else():
    d = dist(1, "Alpha")
    h = series(d, "heat_illness", S(heat_weeks=2))
    assert h[0] == pytest.approx(40 * 1.18) and h[1] == pytest.approx(40 * 1.18 ** 2) and h[2] == pytest.approx(40 * 1.18 ** 2)
    assert series(d, "dengue", S(heat_weeks=2)) == series(d, "dengue", S())


def test_weather_effect_is_stronger_in_the_worst_case_than_the_best():
    d = dist(1, "Alpha", lo=1.0, hi=1.0)                                                  # no forecast band: isolate the weather effect
    sc4 = S(rain_weeks=4)
    best, exp, worst = (series(d, "diarrheal", sc4, v)[3] for v in sc.VARIANTS)
    assert best < exp < worst


# ------------------------------------------------------------------ preventive strategies
def vc(cov=100.0, lvl="Watch"):
    return {"name": "VC", "interventions": [{"id": "vector_control", "coverage_pct": cov}], "scope": {"min_level": lvl}}


def test_vector_control_targets_vector_borne_only_with_lag_and_ramp():
    d = dist(1, "Alpha")
    ints = [{"id": "vector_control", "coverage_pct": 100.0}]
    base, cut = series(d, "dengue", S()), series(d, "dengue", S(), ints=ints)
    assert cut[0] == base[0] and cut[1] == pytest.approx(base[1] * (1 - 0.20 * 0.5)) and cut[2] == pytest.approx(base[2] * 0.80) and cut[3] == pytest.approx(base[3] * 0.80)
    assert series(d, "diarrheal", S(), ints=ints) == series(d, "diarrheal", S())


def test_coverage_scales_the_effect_linearly():
    d = dist(1, "Alpha")
    full = series(d, "dengue", S(), ints=[{"id": "vector_control", "coverage_pct": 100.0}])[3]
    half = series(d, "dengue", S(), ints=[{"id": "vector_control", "coverage_pct": 50.0}])[3]
    none = series(d, "dengue", S())[3]
    assert (none - half) == pytest.approx((none - full) / 2) and series(d, "dengue", S(), ints=[{"id": "vector_control", "coverage_pct": 0.0}])[3] == pytest.approx(none)


def test_a_strategy_only_reaches_districts_at_or_above_its_scope_level():
    ds, ready = world()
    out = sc.run(ds, ready, DA, S(), [vc(lvl="High Alert")])
    rows = {r["district_id"]: r for r in out["results"]["strategy_a"]["variants"]["expected"]["districts"]}
    base = {r["district_id"]: r for r in out["results"]["no_action"]["variants"]["expected"]["districts"]}
    assert rows[1]["in_scope"] and not rows[3]["in_scope"] and rows[3]["cases_total"] == base[3]["cases_total"] and rows[1]["cases_total"] < base[1]["cases_total"]


def test_strategy_is_more_effective_in_the_best_case_than_the_worst():
    iv = {"id": "water_safety", "coverage_pct": 100.0}
    f = {v: sc._intervention_factor(iv, "waterborne", 4, v, sc.DEFAULT_ASSUMPTIONS) for v in sc.VARIANTS}
    assert f["best"] < f["expected"] < f["worst"] < 1.0


def test_each_intervention_changes_only_what_it_claims_to():
    ds, ready = world()
    sc_ = S(rain_weeks=2, shocks=[{"district_id": 1, "category": "all", "multiplier": 1.8}])

    def go(iid):
        out = sc.run(ds, ready, DA, sc_, [{"name": iid, "interventions": [{"id": iid, "coverage_pct": 100}], "scope": {"min_level": "Watch"}}])
        return out["results"]["no_action"]["variants"]["expected"], out["results"]["strategy_a"]["variants"]["expected"]
    b, a = go("early_care")
    assert a["cases_total"] == b["cases_total"] and a["beds_needed"] < b["beds_needed"] and a["admissions_total"] < b["admissions_total"]
    b, a = go("stock_prepositioning")
    assert a["cases_total"] == b["cases_total"] and a["beds_needed"] == b["beds_needed"] and a["medicine_shortfall_units"] < b["medicine_shortfall_units"]
    b, a = go("surge_beds")
    assert a["cases_total"] == b["cases_total"] and a["beds_needed"] == b["beds_needed"] and a["max_occupancy_pct"] < b["max_occupancy_pct"]
    b, a = go("vector_control")
    assert a["cases_total"] < b["cases_total"]


def test_two_strategies_are_compared_against_each_other_and_against_doing_nothing():
    ds, ready = world()
    A = {"name": "Vector", "interventions": [{"id": "vector_control", "coverage_pct": 100}], "scope": {"min_level": "Watch"}}
    B = {"name": "Capacity", "interventions": [{"id": "surge_beds", "coverage_pct": 100}, {"id": "stock_prepositioning", "coverage_pct": 100}], "scope": {"min_level": "Watch"}}
    out = sc.run(ds, ready, DA, S(rain_weeks=2), [A, B])
    assert set(out["results"]) == {"no_action", "strategy_a", "strategy_b"}
    va, vb = out["results"]["strategy_a"]["vs_no_action"]["expected"], out["results"]["strategy_b"]["vs_no_action"]["expected"]
    assert va["cases_averted"] > 0 and vb["cases_averted"] == 0 and vb["occupancy_points_lowered"] > 0 and vb["medicine_shortfall_closed"] > 0
    assert out["results"]["no_action"]["variants"]["expected"]["cases_total"] - out["results"]["strategy_a"]["variants"]["expected"]["cases_total"] == va["cases_averted"]
    assert any("Strategy A averts more" in l for l in out["summary"])


def test_identical_strategies_are_reported_as_equal():
    ds, ready = world()
    out = sc.run(ds, ready, DA, S(), [vc(), vc()])
    assert any("same expected effect" in l for l in out["summary"])


def test_the_simulator_is_deterministic_and_does_not_mutate_its_inputs():
    ds, ready = world()
    before = copy.deepcopy((ds, ready))
    a = sc.run(ds, ready, DA, S(rain_weeks=2), [vc()])
    b = sc.run(ds, ready, DA, S(rain_weeks=2), [vc()])
    assert a == b and (ds, ready) == before


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize("bad,msg", [
    ({"horizon_weeks": 0}, "horizon_weeks must be"), ({"horizon_weeks": 99}, "horizon_weeks must be"), ({"rain_weeks": 5}, "between 0 and the horizon"), ({"heat_weeks": -1}, "between 0"),
    ({"rain_weeks": 1.5}, "whole number"), ({"shocks": [{"district_id": 99, "multiplier": 2}]}, "Unknown district"), ({"shocks": [{"district_id": 1, "multiplier": 50}]}, "multiplier"),
    ({"shocks": [{"district_id": 1, "multiplier": 2, "category": "plague"}]}, "category"), ({"shocks": [{"district_id": 1, "multiplier": True}]}, "multiplier")])
def test_scenario_validation(bad, msg):
    with pytest.raises(ValueError, match=msg):
        sc.validate({"name": "x", **bad}, [], {1, 2, 3})


def test_strategy_validation():
    ok = {"name": "x", "interventions": [{"id": "vector_control"}]}
    with pytest.raises(ValueError, match="at most two"):
        sc.validate({}, [ok, ok, ok], {1})
    with pytest.raises(ValueError, match="Unknown intervention"):
        sc.validate({}, [{"interventions": [{"id": "magic"}]}], {1})
    with pytest.raises(ValueError, match="coverage_pct"):
        sc.validate({}, [{"interventions": [{"id": "vector_control", "coverage_pct": 150}]}], {1})
    with pytest.raises(ValueError, match="min_level"):
        sc.validate({}, [{"interventions": [], "scope": {"min_level": "Severe"}}], {1})
    assert sc.validate({}, [ok], {1})[1][0]["interventions"][0]["coverage_pct"] == 100.0       # default coverage


def test_assumption_overrides_are_validated_and_applied():
    ds, ready = world()
    base = sc.run(ds, ready, DA, S(rain_weeks=2), [])["results"]["no_action"]["variants"]["expected"]["cases_total"]
    hot = sc.run(ds, ready, DA, S(rain_weeks=2), [], {"weather": {"rain": {"waterborne": {"per_week": {"mid": 0.5}}}}})["results"]["no_action"]["variants"]["expected"]["cases_total"]
    assert hot > base
    with pytest.raises(ValueError, match="Unknown scenario assumption"):
        sc.run(ds, ready, DA, S(), [], {"bogus": 1})
    with pytest.raises(ValueError, match="momentum_decay"):
        sc.run(ds, ready, DA, S(), [], {"momentum_decay": 2})
