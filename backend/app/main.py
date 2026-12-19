import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import func, select, text

from . import scheduler
from .config import get_settings
from .db import Base, SessionLocal, engine
from . import models  # noqa: F401  (register all tables before create_all)
from .models import District
from .routers import allocation, auth, community as community_router, feedback as feedback_router, field as field_router, public, scenarios, briefs, data, districts, hospitals, ingest, overview, pipeline, reports, risk, weather, ask

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # no-op if present; real migrations (Alembic) come with PostgreSQL
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="AP Seasonal Disease & Heatwave Early-Warning API",
    version="0.2.0",
    description="Data integration, hospital readiness, multi-agent risk pipeline, action briefs, reports, Ask AI. "
                "Case, hospital and facility data are SIMULATED; weather is live from Open-Meteo.",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"])
app.add_middleware(GZipMiddleware, minimum_size=1000)

for r in (auth.router, districts.router, hospitals.router, weather.router, overview.router, data.router, ingest.router, risk.router, briefs.router, pipeline.router, reports.router, ask.router, allocation.router, feedback_router.router, scenarios.router, community_router.router, public.router, field_router.router):
    app.include_router(r)


@app.get("/api/health", tags=["meta"])
def health():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
        n = db.scalar(select(func.count()).select_from(District)) or 0
    return {"status": "ok", "seeded": n > 0, "districts": n}
