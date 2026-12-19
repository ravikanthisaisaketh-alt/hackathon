import itertools
from datetime import timedelta

import httpx
from sqlalchemy import func, select

from app.models import District, DistrictAdjacency, WeatherForecast, WeatherObservation
from app.services.weather import refresh_forecast
from app.timeutil import ist_today


def test_map_geojson_is_complete_and_valid(client, tokens):
    gj = client.get("/api/map/districts", headers=tokens["dmho"]).json()
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == 28
    for f in gj["features"]:
        assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        p = f["properties"]
        assert p["population"] > 0 and p["density_per_km2"] > 0 and "readiness_band" in p and "cases_last" in p


def test_population_sums_to_state_total(client, tokens):
    pop = sum(d["population"] for d in client.get("/api/districts", headers=tokens["dmho"]).json())
    assert abs(pop - 49_577_103) < 5_000   # per-district rounding only


def test_adjacency_symmetric_and_connected(db):
    pairs = {(a, b) for a, b in db.execute(select(DistrictAdjacency.district_id, DistrictAdjacency.neighbor_id))}
    assert all((b, a) in pairs for a, b in pairs)
    ids = {d for (d,) in db.execute(select(District.id))}
    seen, stack = set(), [min(ids)]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        stack += [b for a, b in pairs if a == n]
    assert seen == ids


def test_overview_shape(client, tokens):
    o = client.get("/api/overview", headers=tokens["dmho"]).json()
    assert o["state"]["districts"] == 28 and len(o["cases"]) == 5 and len(o["readiness_watchlist"]) == 5
    assert sum(o["readiness_bands"].values()) == 28
    assert {f["key"] for f in o["freshness"]} == {"weather", "cases", "hospital_status", "hospital_supplies"}
    scores = [w["score"] for w in o["readiness_watchlist"]]
    assert scores == sorted(scores)


def test_missing_reports_are_not_counted_as_zero(client, tokens, db):
    o = client.get("/api/overview", headers=tokens["dmho"]).json()
    assert o["districts_not_reporting"]    # simulated data includes latest-week gaps
    gj = client.get("/api/map/districts", headers=tokens["dmho"]).json()
    incomplete = [f for f in gj["features"] if not f["properties"]["report_complete"]]
    assert {f["properties"]["name"] for f in incomplete} >= set(o["districts_not_reporting"])
    for f in incomplete:
        assert None in f["properties"]["cases_last"].values()   # null, not 0


def test_hospital_endpoints(client, tokens):
    fl = client.get("/api/hospitals", headers=tokens["dmho"]).json()
    assert len(fl) > 100 and all(f["readiness"]["band"] in ("Ready", "Strained", "Overstretched") for f in fl)
    d = client.get(f"/api/hospitals/{fl[0]['id']}", headers=tokens["dmho"]).json()
    assert len(d["supplies"]) == 7 and len(d["history"]) == 8
    s = client.get("/api/hospitals/summary", headers=tokens["dmho"]).json()
    assert s["assumptions"] and len(s["districts"]) == 28 and s["state"]["beds_total"] > 0
    assert client.get("/api/hospitals/999999", headers=tokens["dmho"]).status_code == 404


def test_weather_refresh_requires_privileged_role(client, tokens):
    assert client.post("/api/weather/refresh", headers=tokens["fieldworker"]).status_code == 403


# ---- weather ingestion with a mocked Open-Meteo ---------------------------------------------------------
def _payload(n, bad=False, error=False):
    today = ist_today()
    days = [(today + timedelta(days=i)).isoformat() for i in range(-2, 3)]
    loc = {"daily": {"time": days, "temperature_2m_max": [30.0, 31.0, 61.0 if bad else 32.0, 33.0, 34.0],
                     "temperature_2m_min": [22.0] * 5, "apparent_temperature_max": [35.0] * 5, "precipitation_sum": [0.0, 5.0, 1.0, 0.0, 2.0],
                     "precipitation_probability_max": [0, 50, 20, 0, 30], "relative_humidity_2m_mean": [70] * 5}}
    return {"error": True, "reason": "boom"} if error else [loc] * n


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_weather_refresh_splits_observed_and_forecast(db, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    run = refresh_forecast(db, client=_client(lambda req: httpx.Response(200, json=_payload(28))))
    assert run.status == "success"
    today = ist_today()
    assert db.scalar(select(func.max(WeatherObservation.date))) == today - timedelta(days=1)
    assert db.scalar(select(func.min(WeatherForecast.target_date))) == today
    # idempotent: refreshing again must not duplicate rows
    n1 = db.scalar(select(func.count()).select_from(WeatherForecast))
    refresh_forecast(db, client=_client(lambda req: httpx.Response(200, json=_payload(28))))
    assert db.scalar(select(func.count()).select_from(WeatherForecast)) == n1


def test_weather_out_of_range_values_dropped_not_stored(db, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    run = refresh_forecast(db, client=_client(lambda req: httpx.Response(200, json=_payload(28, bad=True))))
    assert run.status == "success" and run.warnings
    assert db.scalar(select(func.max(WeatherForecast.tmax_c))) < 55


def test_weather_failure_is_recorded_and_stores_nothing(db, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    before = db.scalar(select(func.count()).select_from(WeatherObservation))
    for handler in (lambda r: httpx.Response(500), lambda r: httpx.Response(200, json=_payload(0, error=True)),
                    lambda r: httpx.Response(200, json=_payload(3))):   # wrong location count
        run = refresh_forecast(db, client=_client(handler))
        assert run.status == "failed" and run.message
    assert db.scalar(select(func.count()).select_from(WeatherObservation)) == before


def test_failed_refresh_keeps_freshness_aging_and_reports_error(db, client, tokens, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    refresh_forecast(db, client=_client(lambda r: httpx.Response(503)))
    fr = {f["key"]: f for f in client.get("/api/data/freshness", headers=tokens["dmho"]).json()}
    assert fr["weather"]["status"] == "missing" and "FAILED" in fr["weather"]["detail"]   # no successful refresh in the test DB
