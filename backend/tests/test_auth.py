import pytest

PROTECTED = ["/api/overview", "/api/districts", "/api/map/districts", "/api/hospitals", "/api/hospitals/summary",
             "/api/weather/latest", "/api/data/freshness", "/api/data/runs", "/api/auth/me"]


@pytest.mark.parametrize("path", PROTECTED)
def test_protected_endpoints_require_auth(client, path):
    assert client.get(path).status_code == 401


def test_health_is_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["districts"] == 28


def test_login_and_me(client):
    r = client.post("/api/auth/login", json={"username": "fieldworker", "password": "demo1234"})
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["role"] == "field_worker" and body["user"]["district"] == "Guntur"
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json()["username"] == "fieldworker"


def test_bad_credentials_and_garbage_token(client):
    assert client.post("/api/auth/login", json={"username": "dmho", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "ghost", "password": "x"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.token"}).status_code == 401


def test_login_throttle(client):
    codes = [client.post("/api/auth/login", json={"username": "throttle-me", "password": "x"}).status_code for _ in range(10)]
    assert codes[:8] == [401] * 8 and codes[8:] == [429, 429]


def test_deactivated_user_token_rejected(client, tokens, db):
    from app.models import User
    db.get(User, 2).is_active = False  # dmho
    db.commit()
    assert client.get("/api/auth/me", headers=tokens["dmho"]).status_code == 401
