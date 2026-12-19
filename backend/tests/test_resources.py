"""Feature 2 (9.4 #5): hospital resource forecasting — adjustable assumptions, risk-flag scenario, redistribution."""
import copy

import pytest

from app.agents import demand as dm
from app.agents import resources as rs

A0 = dm.merge_assumptions(None)


# ------------------------------------------------------------------ assumptions
def test_defaults_are_unchanged_and_documented():
    assert A0["admission_rate"]["dengue"] == 0.15 and A0["los_days"]["dengue"] == 4.0 and A0["method"] == "cases"
    lines = dm.assumption_lines(A0)
    assert any("adjustable" in l for l in lines) and any("not hard predictions" in l for l in lines) and any("Risk-flag" in l for l in lines)


@pytest.mark.parametrize("bad,msg", [
    ({"nonsense": 1}, "Unknown assumption"), ({"admission_rate": {"dengue": 1.5}}, "outside the allowed range"), ({"admission_rate": {"ebola": 0.1}}, "Unknown assumption"),
    ({"los_days": {"dengue": -1}}, "outside"), ({"method": "magic"}, "method must be"), ({"risk_flag": {"care_pct": 101}}, "outside"),
    ({"risk_flag": {"incidence_pct": {"Watch": "a lot"}}}, "must be a number"), ({"redistribution": {"overload_pct": 80, "target_pct": 95}}, "target_pct"),
    ({"redistribution": {"max_transfer_km": 5000}}, "outside"), ({"admission_rate": 0.2}, "must be an object"), ({"icu_los_days": True}, "must be a number")])
def test_assumption_validation(bad, msg):
    with pytest.raises(ValueError, match=msg):
        dm.merge_assumptions(bad)


def test_partial_override_keeps_other_defaults():
    A = dm.merge_assumptions({"admission_rate": {"dengue": 0.3}, "risk_flag": {"care_pct": 25}})
    assert A["admission_rate"]["dengue"] == 0.3 and A["admission_rate"]["malaria"] == 0.20 and A["risk_flag"]["care_pct"] == 25 and A["risk_flag"]["incidence_pct"]["Critical"] == 0.06
    assert A0["admission_rate"]["dengue"] == 0.15          # defaults never mutated


READY = {"beds_total": 1000, "beds_occupied": 600, "icu_total": 50, "icu_occupied": 30, "vacant_nurses": 10, "vacant_doctors": 2,
         "stock": {"dengue_test_kits": {"units": 100.0, "daily_use": 10.0}, "iv_fluids": {"units": 5000.0, "daily_use": 50.0}}}
PER_DIS = {"dengue": {"predicted": 200.0, "baseline": 100.0, "surge": 100.0}}


def test_demand_maths_matches_hand_calculation():
    d = dm.district_demand(PER_DIS, READY, A0, "2026-12-14")
    assert d["beds"]["surge_needed"] == pytest.approx(100 * 0.15 * 4 / 7, abs=0.06)           # 8.57 beds
    assert d["icu"]["surge_needed"] == pytest.approx(100 * 0.05 * 3 / 7, abs=0.06)
    assert d["beds"]["free"] == 400 and d["beds"]["projected_occupancy_pct"] == pytest.approx(60.9, abs=0.1)
    assert d["staff"]["extra_nurses_needed"] == 5 and d["staff"]["extra_doctors_needed"] == 2
    kits = next(m for m in d["medicines"] if m["item"] == "dengue_test_kits")
    assert kits["surge_units_7d"] == 200 and kits["status"] == "shortfall" and kits["shortfall_units"] == 70 + 200 - 100 + 30 - 30   # 7*10 + 200 - 100


def test_changing_assumptions_changes_projections_proportionally():
    base = dm.district_demand(PER_DIS, READY, A0, "w")["beds"]["surge_needed"]
    double = dm.district_demand(PER_DIS, READY, dm.merge_assumptions({"admission_rate": {"dengue": 0.30}}), "w")["beds"]["surge_needed"]
    longer = dm.district_demand(PER_DIS, READY, dm.merge_assumptions({"los_days": {"dengue": 8}}), "w")["beds"]["surge_needed"]
    assert double == pytest.approx(2 * base, abs=0.1) and longer == pytest.approx(2 * base, abs=0.1)
    kits = lambda a: next(m for m in dm.district_demand(PER_DIS, READY, dm.merge_assumptions(a), "w")["medicines"] if m["item"] == "dengue_test_kits")["surge_units_7d"]
    assert kits({"medicine_use_multiplier": 2.0}) == 2 * kits({})
    assert dm.district_demand(PER_DIS, READY, A0, "w")["assumptions"] != dm.district_demand(PER_DIS, READY, dm.merge_assumptions({"admission_rate": {"dengue": 0.3}}), "w")["assumptions"]


# ------------------------------------------------------------------ risk-flag planning scenario
def test_risk_flag_scenario_x_percent_of_flagged_population():
    s = rs.risk_flag_scenario("Critical", 1_000_000, A0, PER_DIS)
    assert s["flagged"] and s["flagged_cases"] == 600 and s["admissions"] == 60.0 and s["beds_needed"] == pytest.approx(60 * 3.5 / 7, abs=0.1)
    assert rs.risk_flag_scenario("Normal", 1_000_000, A0, PER_DIS)["flagged"] is False
    assert rs.risk_flag_scenario("Normal", 1_000_000, A0, PER_DIS)["beds_needed"] == 0
    A = dm.merge_assumptions({"risk_flag": {"care_pct": 20}})
    assert rs.risk_flag_scenario("Critical", 1_000_000, A, PER_DIS)["admissions"] == 120.0             # X% is adjustable
    watch = rs.risk_flag_scenario("Watch", 1_000_000, A0, PER_DIS)
    assert watch["flagged_cases"] == 100 and watch["beds_needed"] < s["beds_needed"]                   # scales with the level


def _extend(method, level="Critical", pop=1_000_000):
    A = dm.merge_assumptions({"method": method})
    demand = {1: dm.district_demand(PER_DIS, READY, A0, "w")}
    out, tr = rs.extend(demand, {1: level}, {1: READY}, {1: []}, {1: "D"}, {1: pop}, A, "w")
    return out[1]


def test_method_switch_cases_risk_flag_higher_of():
    cases, flag, higher = _extend("cases"), _extend("risk_flag"), _extend("higher_of")
    assert cases["beds"]["surge_needed"] == pytest.approx(8.6, abs=0.1) and cases["basis"] == "cases"
    assert flag["beds"]["surge_needed"] == pytest.approx(30.0, abs=0.1) and flag["basis"] == "risk_flag"
    assert higher["beds"]["surge_needed"] == max(cases["beds"]["surge_needed"], flag["beds"]["surge_needed"])
    assert _extend("risk_flag", level="Normal")["beds"]["surge_needed"] == 0                           # nobody flagged -> nothing planned
    assert cases["scenario"]["beds_needed"] == flag["scenario"]["beds_needed"] and cases["method"] == "cases"


# ------------------------------------------------------------------ redistribution algorithm
def fac(i, did, name, typ, lat, lon, beds, proj, icu=0, proj_icu=0, supplies=None):
    return {"id": i, "did": did, "name": name, "type": typ, "lat": lat, "lon": lon, "beds_total": beds, "proj_beds": float(proj),
            "icu_total": icu, "proj_icu": float(proj_icu), "supplies": supplies or {}}


NAMES = {1: "Home", 2: "Adjacent", 3: "NotAdjacent"}
ADJ = {1: [2], 2: [1], 3: []}
NODEMAND = {d: {"medicines": []} for d in NAMES}


def plan(fstate, A=None, demand=None):
    return rs.plan_transfers(fstate, demand or NODEMAND, ADJ, NAMES, A or A0)


def test_overloaded_hospital_sends_patients_to_nearby_spare_capacity():
    over = fac(1, 1, "Over DH", "DH", 16.5, 80.6, 300, 297)                 # 99%
    spare = fac(2, 1, "Spare AH", "AH", 16.6, 80.7, 200, 80)                # 40%, ~15 km
    t = plan({1: [over, spare]})
    assert len(t) == 1 and t[0]["from"]["id"] == 1 and t[0]["to"]["id"] == 2 and t[0]["kind"] == "beds"
    assert t[0]["quantity"] == pytest.approx(297 - 0.9 * 300, abs=1) and t[0]["distance_km"] < 20 and not t[0]["cross_district"]
    assert t[0]["to_pct_after"] <= A0["redistribution"]["receiver_ceiling_pct"] and "Over DH" in t[0]["reason"]


def test_no_transfers_when_nobody_is_overloaded():
    assert plan({1: [fac(1, 1, "A", "DH", 16.5, 80.6, 300, 200), fac(2, 1, "B", "AH", 16.6, 80.7, 200, 80)]}) == []


def test_far_facilities_are_excluded_until_the_distance_limit_is_raised():
    over = fac(1, 1, "Over", "DH", 16.5, 80.6, 300, 297)
    far = fac(2, 1, "Far", "AH", 18.5, 82.8, 200, 60)                       # ~300 km away
    assert plan({1: [over, far]}) == []
    assert len(plan({1: [over, far]}, dm.merge_assumptions({"redistribution": {"max_transfer_km": 400}}))) == 1


def test_only_same_or_adjacent_districts_are_eligible():
    over = fac(1, 1, "Over", "DH", 16.5, 80.6, 300, 297)
    adj = fac(2, 2, "AdjacentDistrictHosp", "AH", 16.7, 80.9, 200, 70)
    nonadj = fac(3, 3, "NonAdjacentNearby", "AH", 16.52, 80.62, 400, 100)    # closest, but district 3 does not border district 1
    t = plan({1: [over], 2: [adj], 3: [nonadj]})
    assert [x["to"]["id"] for x in t] == [2] and t[0]["cross_district"] is True


def test_receiver_never_exceeds_ceiling_and_sender_is_relieved_no_more_than_needed():
    over = fac(1, 1, "Over", "DH", 16.5, 80.6, 300, 300)
    small = fac(2, 1, "Small", "AH", 16.6, 80.7, 50, 38)                     # only ~2 beds of room under the 80% ceiling
    big = fac(3, 1, "Big", "AH", 16.7, 80.8, 400, 200)
    t = plan({1: [over, small, big]})
    moved = sum(x["quantity"] for x in t)
    assert moved <= 300 - 0.9 * 300 + 1e-9 and all(x["to_pct_after"] <= 80 for x in t)


def test_prefers_one_big_receiver_over_many_tiny_ones():
    over = fac(1, 1, "Over", "DH", 16.5, 80.6, 300, 300)                     # needs to shed 30
    tiny = [fac(10 + i, 1, f"Tiny{i}", "CHC", 16.5 + 0.01 * i, 80.6, 40, 29) for i in range(1, 5)]       # each is nearer and can take 3 beds
    big = fac(2, 1, "Big", "DH", 16.9, 81.0, 400, 150)                       # farther, but can absorb everything
    t = plan({1: [over, big] + tiny})
    assert len(t) == 1 and t[0]["to"]["id"] == 2 and t[0]["quantity"] >= 25        # not sprayed across four CHCs


def test_icu_goes_only_to_hospitals_that_can_run_an_icu():
    over = fac(1, 1, "Over", "DH", 16.5, 80.6, 300, 200, icu=20, proj_icu=20)          # ICU full
    chc = fac(2, 1, "CHC with 4 ICU beds", "CHC", 16.51, 80.61, 50, 10, icu=4, proj_icu=0)
    ah = fac(3, 1, "AH", "AH", 16.7, 80.8, 150, 50, icu=10, proj_icu=2)
    t = [x for x in plan({1: [over, chc, ah]}) if x["kind"] == "icu"]
    assert t and all(x["to"]["id"] == 3 for x in t)


def demand_with(item, ratio_units, daily):
    return {d: {"medicines": [{"item": item, "surge_units_7d": ratio_units if d == 1 else 0, "current_daily_use": daily if d == 1 else 0}]} for d in NAMES}


def test_medicine_moves_from_surplus_to_projected_stockout():
    short = fac(1, 1, "Short", "AH", 16.5, 80.6, 100, 40, supplies={"ors": {"units": 100.0, "daily_use": 20.0}})            # 5 days now, less under surge
    rich = fac(2, 1, "Rich", "AH", 16.6, 80.7, 100, 40, supplies={"ors": {"units": 2000.0, "daily_use": 20.0}})             # 100 days
    t = [x for x in plan({1: [short, rich]}, demand=demand_with("ors", 140, 20.0)) if x["kind"] == "medicine"]
    assert len(t) == 1 and t[0]["from"]["id"] == 2 and t[0]["to"]["id"] == 1 and t[0]["item"] == "ors"
    use = 20.0 * (1 + 140 / (7 * 20.0))                                      # projected daily use under surge = 40
    assert t[0]["quantity"] == pytest.approx(use * 14 - 100, abs=1)
    assert 2000 - t[0]["quantity"] >= use * 14 - 1                            # donor keeps the target days of cover


def test_no_medicine_move_without_a_projected_shortage_or_a_nearby_donor():
    ok = fac(1, 1, "Fine", "AH", 16.5, 80.6, 100, 40, supplies={"ors": {"units": 2000.0, "daily_use": 20.0}})
    other = fac(2, 1, "Also fine", "AH", 16.6, 80.7, 100, 40, supplies={"ors": {"units": 2000.0, "daily_use": 20.0}})
    assert [x for x in plan({1: [ok, other]}, demand=demand_with("ors", 140, 20.0)) if x["kind"] == "medicine"] == []
    short = fac(1, 1, "Short", "AH", 16.5, 80.6, 100, 40, supplies={"ors": {"units": 50.0, "daily_use": 20.0}})
    isolated = fac(3, 3, "Far/other district", "AH", 16.51, 80.61, 100, 40, supplies={"ors": {"units": 9000.0, "daily_use": 20.0}})
    assert [x for x in plan({1: [short], 3: [isolated]}, demand=demand_with("ors", 140, 20.0)) if x["kind"] == "medicine"] == []


def test_transfer_ids_and_ordering():
    fs = [fac(1, 1, "O1", "DH", 16.5, 80.6, 300, 303), fac(2, 1, "O2", "DH", 16.5, 80.6, 300, 288), fac(3, 1, "Big", "AH", 16.7, 80.8, 900, 200)]
    t = plan({1: fs})
    assert [x["id"] for x in t] == [f"T{i}" for i in range(1, len(t) + 1)] and t[0]["from"]["id"] == 1       # most overloaded first
