"""Runtime configuration (env vars / .env). Everything tunable lives here, not in code paths."""
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env.local"), env_prefix="EWS_", extra="ignore", populate_by_name=True)

    # SQLite for the MVP. Swap for postgresql+psycopg://... later; models use only portable types.
    # EWS_DATABASE_URL wins; otherwise the pooled DATABASE_URL that `neon deploy` writes to the project's .env.local; otherwise the local SQLite file.
    database_url: str = Field(default=f"sqlite:///{BACKEND_DIR / 'data' / 'ews.db'}", validation_alias=AliasChoices("EWS_DATABASE_URL", "DATABASE_URL"))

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



def _export_llm_env() -> None:
    """Make ANTHROPIC_API_KEY / EWS_CLAUDE_MODEL from backend/.env visible to the Anthropic SDK (pydantic only reads EWS_* names into Settings).
    A value already present in the real environment wins."""
    import os
    f = BACKEND_DIR / ".env"
    if os.environ.get("EWS_SKIP_DOTENV_KEYS") or not f.is_file():
        return
    for line in f.read_text().splitlines():
        k, sep, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if sep and k in ("ANTHROPIC_API_KEY", "EWS_CLAUDE_MODEL", "GEMINI_API_KEY", "GOOGLE_API_KEY", "EWS_GEMINI_MODEL") and v:
            os.environ.setdefault(k, v)


_export_llm_env()


@lru_cache
def get_settings() -> Settings:
    return Settings()
