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
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
app.add_middleware(GZipMiddleware, minimum_size=1000)

for r in (auth.router, districts.router, hospitals.router, weather.router, overview.router, data.router, ingest.router, risk.router, briefs.router, pipeline.router, reports.router, ask.router, allocation.router, feedback_router.router, scenarios.router, community_router.router, public.router, field_router.router):
    app.include_router(r)


def _check_production() -> None:
    """In production the default (public) signing secret would let anyone forge a login: refuse to start."""
    import os
    cfg = get_settings()
    if os.environ.get("EWS_ENV", "").lower() == "production" and (cfg.jwt_secret.startswith("dev-insecure") or len(cfg.jwt_secret) < 32):
        raise RuntimeError("EWS_ENV=production requires EWS_JWT_SECRET to be set to a random string of at least 32 characters.")


_check_production()


@app.get("/api/health", tags=["meta"])
def health():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
        n = db.scalar(select(func.count()).select_from(District)) or 0
    return {"status": "ok", "seeded": n > 0, "districts": n}


# ---- single-service deployment: serve the built frontend (frontend/dist, or EWS_STATIC_DIR) from this API --------------------------
def _mount_frontend() -> None:
    import os
    from pathlib import Path

    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    root = Path(os.environ.get("EWS_STATIC_DIR") or Path(__file__).resolve().parents[2] / "frontend" / "dist")
    if not (root / "index.html").is_file():
        return
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            from fastapi import HTTPException
            raise HTTPException(404, "Not found")
        f = (root / path).resolve()
        if path and f.is_file() and root.resolve() in f.parents:      # real files (sw.js, favicon, ...) — never anything outside the folder
            return FileResponse(f, headers={"Cache-Control": "no-cache"} if path == "sw.js" else None)
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})   # every other route is a page of the single-page app


_mount_frontend()
