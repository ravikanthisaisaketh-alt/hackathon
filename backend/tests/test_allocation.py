"""9.4 #8: predictive resource allocation across many districts — pure-engine properties."""
import itertools

import pytest

from app.agents import allocation as al


def D(i, name, level, score, pop=2_000_000, lat=16.0, lon=80.0, gap="none", density=300.0, level7=None, score7=None, flagged=500, meds=None, neighbors=...):
    return {"id": i, "code": name[:3].upper(), "name": name, "lat": lat, "lon": lon, "pop": pop, "density": density, "neighbors": list(range(1, 10)) if neighbors is ... else neighbors, "level": level, "score": score,
            "level_7d": level7 or level, "score_7d": score7 if score7 is not None else score, "gap_level": gap, "flagged_cases": flagged, "medicines": meds or []}


def state(extra=None):
    base = [D(1, "Alpha", "Critical", 85, gap="shortfall", lat=16.5, lon=80.6), D(2, "Bravo", "Critical", 75, gap="watch", lat=16.3, lon=80.4),
            D(3, "Charlie", "High Alert", 55, gap="none", lat=16.0, lon=80.0), D(4, "Delta", "Watch", 30, lat=15.5, lon=79.5),
            D(5, "Echo", "Normal", 5, pop=4_000_000, lat=15.0, lon=79.0), D(6, "Foxtrot", "High Alert", 50, gap="shortfall", lat=14.0, lon=78.0)]
    return base + (extra or [])


def P(**kw):
    return al.merge_params(kw or None)


def rows_for(ds, **kw):
    return al.prepare(ds, P(**kw))[0]


# ------------------------------------------------------------------ settings
def test_defaults_validate_and_document_themselves():
    p = al.merge_params(None)
    assert p["teams"] == 12 and p["weights"]["exposure"] == 0.30
    lines = al.param_lines(p)
    assert any("Population density is not used" in l for l in lines) and any("not predictions" in l for l in lines)


@pytest.mark.parametrize("bad,msg", [
    ({"nope": 1}, "Unknown"), ({"teams": -1}, "outside"), ({"teams": "ten"}, "must be a number"), ({"decay": 0}, "outside"), ({"min_level": "Severe"}, "one of"),
    ({"weights": {"exposure": 0.7, "gap": 0.6}}, "must not exceed 1"), ({"network": {"low_days": 20, "target_days": 10}}, "greater than"), ({"weights": 0.3}, "must be an object"),
    ({"network": {"max_km": 99999}}, "outside"), ({"teams": True}, "must be a number")])
def test_settings_validation(bad, msg):
    with pytest.raises(ValueError, match=msg):
        al.merge_params(bad)


def test_overrides_are_partial_and_never_mutate_defaults():
    p = al.merge_params({"teams": 5, "weights": {"gap": 0.1}})
    assert p["teams"] == 5 and p["weights"] == {"exposure": 0.30, "gap": 0.1} and al.DEFAULT_PARAMS["teams"] == 12


# ------------------------------------------------------------------ priority: the four factors, and what must NOT matter
def _pri(rows, i):
    return next(r for r in rows if r["id"] == i)["priority"]


def test_higher_severity_means_higher_priority():
    a = rows_for([D(1, "A", "High Alert", 60), D(2, "B", "High Alert", 50), D(9, "Hub", "Normal", 0, lat=16.5, lon=80.6)])
    assert _pri(a, 1) > _pri(a, 2) > 0


def test_larger_population_and_bigger_gap_raise_priority_all_else_equal():
    rows = rows_for([D(1, "Small", "High Alert", 60, pop=500_000, gap="none"), D(2, "Large", "High Alert", 60, pop=2_500_000, gap="none"),
                     D(3, "Gap", "High Alert", 60, pop=500_000, gap="shortfall")])
    assert _pri(rows, 2) > _pri(rows, 1) and _pri(rows, 3) > _pri(rows, 1)


def test_distance_from_the_hub_lowers_priority_all_else_equal():
    ds = [D(1, "Near", "High Alert", 60, lat=16.5, lon=80.6), D(2, "Far", "High Alert", 60, lat=13.0, lon=79.0)]
    rows = al.prepare(ds, P(hub_district_id=1))[0]
    near, far = next(r for r in rows if r["id"] == 1), next(r for r in rows if r["id"] == 2)
    assert near["distance_km"] == 0 and far["distance_km"] > 300 and far["priority"] < near["priority"]
    flat = al.prepare(ds, P(hub_district_id=1, distance_weight=0.0))[0]
    assert _pri(flat, 1) == _pri(flat, 2)             # with the distance weight at zero the two are equal again


def test_population_density_never_changes_priority_or_allocation():
    lo = state(); hi = state()
    for d in hi:
        d["density"] = d["density"] * 50 if d["id"] in (3, 4, 5) else d["density"]
    r1, r2 = rows_for(lo), rows_for(hi)
    assert [r["priority"] for r in r1] == [r["priority"] for r in r2]
    for s in al.STRATEGIES:
        assert al.allocate(r1, P(), "teams", s) == al.allocate(r2, P(), "teams", s)


def test_density_only_breaks_an_exact_tie():
    ds = [D(1, "Sparse", "High Alert", 60, density=50.0), D(2, "Dense", "High Alert", 60, density=900.0), D(3, "Hub", "Normal", 0)]
    p = P(teams=1, hub_district_id=3)
    rows = al.prepare(ds, p)[0]
    assert _pri(rows, 1) == _pri(rows, 2)
    assert al.allocate(rows, p, "teams", "risk_weighted")[2] == 1       # the denser district wins the single team, and only because of the tie


def test_weather_only_or_normal_districts_get_nothing_however_large():
    rows = rows_for(state())
    echo = next(r for r in rows if r["name"] == "Echo")
    assert echo["priority"] == 0 and echo["need_teams"] == 0 and echo["need_units"] == 0
    for s in ("risk_weighted", "worst_first", "equal_spread"):
        for kind in ("teams", "supply"):
            assert al.allocate(rows, P(), kind, s)[echo["id"]] == 0


# ------------------------------------------------------------------ the allocations
@pytest.mark.parametrize("strategy", al.STRATEGIES)
@pytest.mark.parametrize("teams", [0, 1, 5, 12, 40])
def test_budget_and_caps_are_respected(strategy, teams):
    p = P(teams=teams, supply_units=1234, max_teams_per_district=3)
    rows = al.prepare(state(), p)[0]
    for kind, budget in (("teams", teams), ("supply", 1234)):
        a = al.allocate(rows, p, kind, strategy)
        assert sum(a.values()) <= budget and all(v >= 0 for v in a.values())
    t = al.allocate(rows, p, "teams", strategy)
    assert max(t.values()) <= 3


def test_risk_weighted_is_the_exact_optimum_of_its_objective():
    """Brute-force every split of 6 teams over the eligible districts: no allocation beats the greedy one on protection."""
    p = P(teams=6, max_teams_per_district=3, min_level="Watch")
    rows = al.prepare(state(), p)[0]
    elig = [r for r in rows if r["eligible"] and r["need_teams"] > 0]
    best = -1.0
    for combo in itertools.product(range(4), repeat=len(elig)):
        if sum(combo) > p["teams"] or any(c > r["need_teams"] for c, r in zip(combo, elig)):
            continue
        a = {r["id"]: 0 for r in rows}
        a.update({r["id"]: c for r, c in zip(elig, combo)})
        best = max(best, al.metrics(rows, a, "teams", p)["protection_pct"])
    got = al.metrics(rows, al.allocate(rows, p, "teams", "risk_weighted"), "teams", p)["protection_pct"]
    assert got == pytest.approx(best, abs=0.11)           # (metric is rounded to 0.1)
    for s in al.STRATEGIES:
        assert al.metrics(rows, al.allocate(rows, p, "teams", s), "teams", p)["protection_pct"] <= got + 0.11


def test_strategies_really_differ_and_the_tradeoff_is_visible():
    p = P(teams=6)
    rows = al.prepare(state(), p)[0]
    rw, wf = al.allocate(rows, p, "risk_weighted", "teams") if False else (al.allocate(rows, p, "teams", "risk_weighted"), al.allocate(rows, p, "teams", "worst_first"))
    eq, pop = al.allocate(rows, p, "teams", "equal_spread"), al.allocate(rows, p, "teams", "population")
    assert len({tuple(sorted(a.items())) for a in (rw, wf, eq, pop)}) >= 3
    assert pop[5] >= 1                                       # population-proportional ignores risk: the big Normal district gets a team
    assert max(eq.values()) - min(v for v in eq.values() if v) <= 1       # equal spread is level
    top = max(rows, key=lambda r: r["priority"])["id"]
    assert wf[top] == max(wf.values())                       # worst-first concentrates on the top-priority district
    m = {s: al.metrics(rows, a, "teams", p) for s, a in (("rw", rw), ("wf", wf), ("eq", eq), ("pop", pop))}
    assert m["rw"]["protection_pct"] > m["pop"]["protection_pct"] and m["pop"]["to_low_risk_pct"] > 0
    assert m["wf"]["high_plus_reached"] <= m["rw"]["high_plus_reached"]


def test_more_budget_never_reduces_protection_and_marginal_gain_diminishes():
    rows = al.prepare(state(), P())[0]
    prev, gains = 0.0, []
    for b in range(0, 14):
        p = P(teams=b)
        v = al.metrics(rows, al.allocate(rows, p, "teams", "risk_weighted"), "teams", p)["protection_pct"]
        assert v >= prev - 1e-9
        gains.append(v - prev)
        prev = v
    assert gains[1] >= gains[5] >= gains[10] - 0.2        # the first teams buy the most


def test_falls_back_to_watch_when_nobody_reaches_the_eligibility_level():
    ds = [D(1, "A", "Watch", 30), D(2, "B", "Normal", 4), D(3, "C", "Watch", 25)]
    rows, meta = al.prepare(ds, P(min_level="Critical"))
    assert meta["eligible_from"] == "Watch" and sum(r["eligible"] for r in rows) == 2


def test_no_risk_means_nothing_to_allocate_and_no_crash():
    out = al.run([D(1, "A", "Normal", 3), D(2, "B", "Normal", 4)])
    for kind in ("teams", "supply"):
        assert all(sum(v["allocation"].values()) == 0 for v in out[kind]["strategies"].values())
        assert out[kind]["comparison"] and "No " in out[kind]["comparison"][0]


def test_seven_day_outlook_counts_not_just_today():
    rows = rows_for([D(1, "Rising", "Normal", 10, level7="High Alert", score7=55), D(2, "Quiet", "Normal", 5), D(3, "Hub", "Normal", 0)])
    r = next(x for x in rows if x["id"] == 1)
    assert r["eff_level"] == "High Alert" and r["priority"] > 0 and r["eligible"]


def test_curve_has_every_strategy_and_includes_the_chosen_budget():
    out = al.run(state(), {"teams": 7})
    c = out["teams"]["curve"]
    assert any(p["budget"] == 7 for p in c) and set(al.STRATEGIES) <= set(c[0])
    assert c[0]["risk_weighted"] == 0 and c[-1]["risk_weighted"] >= c[len(c) // 2]["risk_weighted"]


# ------------------------------------------------------------------ medicine network
def med(stock, daily, surge=0.0, item="ors"):
    return {"item": item, "name": "ORS", "unit": "sachets", "stock": stock, "current_daily_use": daily, "surge_units_7d": surge}


def test_network_serves_the_threatened_district_first_when_stock_is_scarce():
    """Two short districts compete for one donor's small surplus. Nearest-first serves the closer, low-risk one; risk-weighted the Critical one."""
    ds = [D(1, "Donor", "Normal", 2, lat=16.0, lon=80.0, meds=[med(2000, 10)]),
          D(2, "NearWatch", "Watch", 25, lat=16.1, lon=80.1, meds=[med(20, 10, surge=70)]),
          D(3, "FarCritical", "Critical", 85, lat=17.0, lon=81.0, meds=[med(20, 10, surge=70)])]
    p = P(network={"release_pct": 100.0, "max_km": 400.0})
    # donor surplus = 2000 - 14*10 = 1860 -> restrict it so it can cover only one of the two
    ds[0]["medicines"] = [med(500, 10)]            # 500 - 140 = 360 spare; each short district needs 14*20 - 20 = 260
    rows = al.prepare(ds, p)[0]
    rw = al.network_rebalance(rows, p, "risk_weighted")
    nf = al.network_rebalance(rows, p, "nearest_first")
    to = lambda res: {m["to"]["name"]: m["quantity"] for m in res["moves"]}
    assert to(rw)["FarCritical"] == 260 and to(rw).get("NearWatch", 0) < 260
    assert to(nf)["NearWatch"] == 260 and to(nf).get("FarCritical", 0) < 260
    assert rw["metrics"]["need_covered_pct"] > nf["metrics"]["need_covered_pct"]
    assert rw["metrics"]["high_plus_fully_covered"] == 1 and nf["metrics"]["high_plus_fully_covered"] == 0


def test_network_respects_distance_limit_donor_risk_and_surplus():
    ds = [D(1, "Donor", "Normal", 2, lat=16.0, lon=80.0, meds=[med(500, 10)]),
          D(2, "TooFar", "Critical", 85, lat=10.0, lon=76.0, meds=[med(20, 10, surge=70)]),
          D(3, "RiskyDonor", "High Alert", 60, lat=16.05, lon=80.05, meds=[med(5000, 10)]),
          D(4, "Short", "High Alert", 60, lat=16.2, lon=80.2, meds=[med(20, 10, surge=70)])]
    p = P(network={"release_pct": 100.0, "max_km": 100.0})
    res = al.network_rebalance(al.prepare(ds, p)[0], p, "risk_weighted")
    assert {m["to"]["name"] for m in res["moves"]} == {"Short"}                      # TooFar is beyond the limit
    assert {m["from"]["name"] for m in res["moves"]} == {"Donor"}                    # a High Alert district never donates
    assert sum(m["quantity"] for m in res["moves"]) <= 360 and all(m["distance_km"] <= 100 for m in res["moves"])


def test_network_never_moves_stock_between_districts_that_are_not_adjacent():
    ds = [D(1, "Donor", "Normal", 2, lat=16.0, lon=80.0, meds=[med(500, 10)], neighbors=[3]), D(2, "Short", "High Alert", 60, lat=16.2, lon=80.2, meds=[med(20, 10, surge=70)], neighbors=[3]),
          D(3, "Between", "Normal", 1, lat=16.1, lon=80.1, meds=[med(10, 10)], neighbors=[1, 2])]
    p = P(network={"release_pct": 100.0, "max_km": 400.0})
    res = al.network_rebalance(al.prepare(ds, p)[0], p, "risk_weighted")
    assert res["moves"] == []                                                   # Donor and Short are close, but not adjacent: no move is suggested
    ds[0]["neighbors"], ds[1]["neighbors"] = [2, 3], [1, 3]
    assert al.network_rebalance(al.prepare(ds, p)[0], p, "risk_weighted")["moves"]


def test_unknown_adjacency_means_no_move_rather_than_a_guess():
    ds = [D(1, "Donor", "Normal", 2, meds=[med(500, 10)], neighbors=None), D(2, "Short", "High Alert", 60, lat=16.1, lon=80.1, meds=[med(20, 10, surge=70)], neighbors=None)]
    ds[0].pop("neighbors"); ds[1].pop("neighbors")
    p = P(network={"release_pct": 100.0})
    assert al.network_rebalance(al.prepare(ds, p)[0], p, "risk_weighted")["moves"] == []


def test_network_with_nothing_short_is_empty_and_says_so():
    ds = [D(1, "A", "Watch", 30, meds=[med(5000, 10)]), D(2, "B", "Normal", 3, meds=[med(5000, 10)])]
    out = al.run(ds)
    assert out["network"]["strategies"]["risk_weighted"]["moves"] == [] and "No district" in out["network"]["comparison"][0]
