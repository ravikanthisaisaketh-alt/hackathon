"""Test harness: one seeded template DB (offline, deterministic) copied per test."""
import os
import shutil
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="ews-tests-"))
os.environ["EWS_DATABASE_URL"] = f"sqlite:///{_TMP / 'template.db'}"   # must be set before importing app
os.environ["EWS_SCHEDULER_ENABLED"] = "false"
os.environ["EWS_SKIP_DOTENV_KEYS"] = "1"          # tests never use real AI keys from .env
for _k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
    os.environ.pop(_k, None)

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import main as app_main  # noqa: E402
from app.db import Base, SessionLocal, engine, get_db, make_engine  # noqa: E402
from app.seed import seed_reference  # noqa: E402
from app.services import sample_data  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def template_db():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_reference(db)
        db.commit()
        sample_data.generate_cases(db, np.random.default_rng(sample_data.SEED))  # climatology weather: no network
        sample_data.generate_facilities(db)
        sample_data.generate_hospital_data(db)
        db.commit()
    engine.dispose()
    yield _TMP / "template.db"
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture()
def sf(template_db, tmp_path, monkeypatch):
    """Session factory bound to a private copy of the seeded DB."""
    path = tmp_path / "test.db"
    shutil.copy(template_db, path)
    eng = make_engine(f"sqlite:///{path}")
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(app_main, "SessionLocal", Session)
    yield Session
    eng.dispose()


@pytest.fixture()
def db(sf):
    with sf() as s:
        yield s


@pytest.fixture()
def client(db):
    def _get_db():
        yield db
    app_main.app.dependency_overrides[get_db] = _get_db
    with TestClient(app_main.app) as c:
        yield c
    app_main.app.dependency_overrides.clear()


@pytest.fixture()
def tokens(client):
    def login(u):
        r = client.post("/api/auth/login", json={"username": u, "password": "demo1234"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return {u: login(u) for u in ("admin", "dmho", "fieldworker")}


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """Login throttle and Ask-AI limiter are in-memory per process: isolate tests from each other."""
    from app.routers import ask, auth
    ask._HITS.clear()
    from app.routers import public
    public._HITS.clear(); public._LOOKUPS.clear()
    auth._FAILS.clear()
    yield


# ---- test layers: `pytest -m unit`, `-m integration`, `-m system` (see scripts/test.sh) -----------------------------
_LAYER = {"test_risk_rules": "unit", "test_readiness": "unit", "test_allocation": "unit", "test_scenarios": "unit", "test_weather_models": "unit", "test_resources": "unit",
          "test_auth": "integration", "test_api": "integration", "test_ingestion": "integration", "test_field": "integration", "test_community": "integration", "test_feedback": "integration", "test_deploy": "integration",
          "test_e2e_demo": "system"}


def pytest_collection_modifyitems(items):
    import pytest as _pytest
    for it in items:
        layer = _LAYER.get(it.module.__name__.split(".")[-1])
        if layer:
            it.add_marker(getattr(_pytest.mark, layer))
