"""Deployment readiness: single-service static serving, production safety guard, database URL handling."""
import importlib

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.db import normalize_url


@pytest.fixture()
def static_app(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>SPA</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "sw.js").write_text("// sw")
    (tmp_path.parent / "secret.txt").write_text("TOP SECRET")
    monkeypatch.setenv("EWS_STATIC_DIR", str(tmp_path))
    m = importlib.reload(app_main)
    yield TestClient(m.app)
    monkeypatch.delenv("EWS_STATIC_DIR")
    importlib.reload(app_main)


def test_the_built_frontend_is_served_by_the_api_with_spa_fallback(static_app):
    assert "SPA" in static_app.get("/").text and "SPA" in static_app.get("/districts/16").text and "SPA" in static_app.get("/field").text
    assert static_app.get("/assets/app.js").text == "console.log(1)"
    sw = static_app.get("/sw.js")
    assert sw.status_code == 200 and sw.headers["cache-control"] == "no-cache"          # the service worker must never be cached stale
    assert static_app.get("/api/health").json()["status"] == "ok"


def test_unknown_api_paths_are_json_404_not_the_web_page(static_app):
    r = static_app.get("/api/definitely-not-a-route")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("path", ["/../secret.txt", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"])
def test_files_outside_the_static_folder_are_never_served(static_app, path):
    assert "TOP SECRET" not in static_app.get(path).text


def test_production_refuses_the_default_signing_secret(monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("EWS_ENV", "production")
    monkeypatch.setattr(get_settings(), "jwt_secret", "dev-insecure-secret-change-me-before-sharing")
    with pytest.raises(RuntimeError, match="EWS_JWT_SECRET"):
        app_main._check_production()
    monkeypatch.setattr(get_settings(), "jwt_secret", "short")
    with pytest.raises(RuntimeError):
        app_main._check_production()
    monkeypatch.setattr(get_settings(), "jwt_secret", "x" * 40)
    app_main._check_production()                                   # a strong secret is accepted
    monkeypatch.delenv("EWS_ENV")
    monkeypatch.setattr(get_settings(), "jwt_secret", "dev-insecure-secret-change-me-before-sharing")
    app_main._check_production()                                   # development keeps working without configuration


@pytest.mark.parametrize("given,expected", [
    ("postgresql://u:p@ep-1.neon.tech/neondb?sslmode=require", "postgresql+psycopg://u:p@ep-1.neon.tech/neondb?sslmode=require"),
    ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"), ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"), ("sqlite:///x.db", "sqlite:///x.db")])
def test_database_urls_are_accepted_as_neon_shows_them(given, expected):
    assert normalize_url(given) == expected
