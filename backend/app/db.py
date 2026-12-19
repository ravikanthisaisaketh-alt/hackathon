"""Database engine/session. Portable on purpose: no SQLite-only types or SQL in the models.

Migrating to PostgreSQL+PostGIS later means: change EWS_DATABASE_URL, add Alembic, and promote
`districts.geometry` (GeoJSON in a JSON column today) to a PostGIS geometry column.
"""
from collections.abc import Iterator

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

# Deterministic constraint names -> clean Alembic autogenerate/migrations later.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def normalize_url(url: str) -> str:
    """Accepts the connection string exactly as Neon / Heroku / Supabase show it (postgres:// or postgresql://) and selects the psycopg 3 driver."""
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+psycopg://" + url[len(old):]
    return url


def make_engine(url: str | None = None):
    url = normalize_url(url or get_settings().database_url)
    kwargs = {}
    if url.startswith("postgresql"):
        # Neon scales to zero and closes idle connections: test each pooled connection before use and recycle them regularly.
        kwargs.update(pool_pre_ping=True, pool_recycle=240, pool_size=5, max_overflow=5)
        if "-pooler" in url:      # Neon's pooled endpoint is PgBouncer in transaction mode: server-side prepared statements must be off
            kwargs["connect_args"] = {"prepare_threshold": None}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")   # SQLite ignores FKs by default
            cur.execute("PRAGMA journal_mode=WAL")  # readers don't block the background writer
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
