"""Background jobs (APScheduler). The dashboard never triggers these: it only reads cached rows.

Sprint 1: periodic Open-Meteo refresh. Sprint 3 will register the multi-agent pipeline here.
"""
import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import func, select

from .config import get_settings
from .db import SessionLocal
from .models import IngestionRun, PipelineRun, utcnow
from .services.weather import refresh_forecast

log = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None


def weather_job() -> None:
    with SessionLocal() as db:
        run = refresh_forecast(db)
        log.info("scheduled weather refresh: %s (%s)", run.status, run.message)


def pipeline_job() -> None:
    """The heavy multi-agent pipeline: runs here, in the background, never on a page load."""
    from .agents import coordinator
    try:
        rid = coordinator.run_pipeline("scheduler")
        log.info("scheduled pipeline run %s finished", rid)
    except RuntimeError:
        log.info("pipeline already running; skipped")
    except Exception:  # noqa: BLE001
        log.exception("scheduled pipeline failed")


def escalation_job() -> None:
    from .agents import coordinator
    with SessionLocal() as db:
        n = coordinator.process_escalations(db)
        db.commit()
        if n:
            log.info("escalated %s alert(s)", n)


def start() -> None:
    global _scheduler
    s = get_settings()
    if not s.scheduler_enabled or _scheduler:
        return
    _scheduler = BackgroundScheduler(timezone="UTC")
    # If the last successful refresh is older than the interval (e.g. after downtime), run shortly after startup.
    with SessionLocal() as db:
        last = db.scalar(select(func.max(IngestionRun.finished_at)).where(IngestionRun.kind == "weather_forecast", IngestionRun.status == "success"))
    due_now = last is None or utcnow() - last > timedelta(hours=s.weather_refresh_hours)
    _scheduler.add_job(weather_job, "interval", hours=s.weather_refresh_hours, id="weather_refresh", max_instances=1, coalesce=True,
                       next_run_time=utcnow() + timedelta(seconds=15) if due_now else None)
    with SessionLocal() as db:
        last_run = db.scalar(select(func.max(PipelineRun.finished_at)).where(PipelineRun.status == "success"))
    run_due = last_run is None or utcnow() - last_run > timedelta(hours=6)
    _scheduler.add_job(pipeline_job, "interval", hours=6, id="pipeline", max_instances=1, coalesce=True,
                       next_run_time=utcnow() + timedelta(seconds=45) if run_due else None)
    _scheduler.add_job(escalation_job, "interval", minutes=15, id="escalations", max_instances=1, coalesce=True)
    _scheduler.start()
    log.info("scheduler started (weather every %sh, first run %s)", s.weather_refresh_hours, "in 15s" if due_now else "on interval")


def stop() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
