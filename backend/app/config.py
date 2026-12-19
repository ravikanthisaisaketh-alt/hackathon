"""Runtime configuration (env vars / .env). Everything tunable lives here, not in code paths."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_prefix="EWS_", extra="ignore")

    # SQLite for the MVP. Swap for postgresql+psycopg://... later; models use only portable types.
    database_url: str = f"sqlite:///{BACKEND_DIR / 'data' / 'ews.db'}"

    # Auth. The default secret is for local dev ONLY — set EWS_JWT_SECRET anywhere shared.
    jwt_secret: str = "dev-insecure-secret-change-me-before-sharing"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 8 * 60

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Background jobs (APScheduler). Disabled automatically in tests.
    scheduler_enabled: bool = True
    weather_refresh_hours: int = 3

    # Weather source (Open-Meteo; free, no key).
    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_archive_url: str = "https://archive-api.open-meteo.com/v1/archive"
    weather_timeout_s: float = 30.0

    # Upload limits
    max_upload_bytes: int = 5 * 1024 * 1024
    max_upload_rows: int = 50_000

    # Community reporting (public form). Photos are stored re-encoded without metadata and are only served to signed-in staff.
    community_upload_dir: str = str(BACKEND_DIR / "data" / "uploads" / "community")
    community_photo_max_bytes: int = 3 * 1024 * 1024
    community_rate_limit: int = 8                 # reports per IP per window
    community_rate_window_s: int = 600

    # Freshness thresholds. (fresh_within, stale_after); between the two = "aging".
    weather_fresh_hours: int = 12
    weather_stale_hours: int = 36
    hospital_fresh_days: int = 7
    hospital_stale_days: int = 14
    cases_fresh_days: int = 10   # measured from the END of the latest reported week
    cases_stale_days: int = 17



@lru_cache
def get_settings() -> Settings:
    return Settings()
