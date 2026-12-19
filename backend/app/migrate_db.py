"""Copy every table from one database to another (default: the local SQLite file -> the database in EWS_DATABASE_URL / --to).

    python -m app.migrate_db --to "postgresql://user:pass@ep-xxx.neon.tech/neondb?sslmode=require"
    python -m app.migrate_db --from-url sqlite:///data/demo.db --to "$NEON_URL"

Creates the tables on the target, copies rows in dependency order, and resets Postgres id sequences. It refuses to write into a database that
already holds data unless --force is given (which empties the target tables first). Nothing is changed in the source.
"""
import argparse
from pathlib import Path

from sqlalchemy import func, select, text

from . import models  # noqa: F401  (registers every table)
from .config import BACKEND_DIR
from .db import Base, make_engine, normalize_url

BATCH = 2000


def migrate(src_url: str, dst_url: str, force: bool = False) -> dict[str, int]:
    src, dst = make_engine(src_url), make_engine(dst_url)
    if src.url == dst.url:
        raise SystemExit("Source and target are the same database.")
    Base.metadata.create_all(src)                            # add any tables a older file lacks (empty; harmless)
    Base.metadata.create_all(dst)
    tables = Base.metadata.sorted_tables                     # parents before children
    with dst.connect() as c:
        existing = {t.name: c.scalar(select(func.count()).select_from(t)) for t in tables}
    if any(existing.values()) and not force:
        raise SystemExit("The target already contains data (" + ", ".join(f"{k}: {v}" for k, v in existing.items() if v) + "). Use --force to replace it.")
    copied: dict[str, int] = {}
    with src.connect() as s, dst.begin() as d:
        if force:
            for t in reversed(tables):                       # children before parents
                d.execute(t.delete())
        for t in tables:
            rows = s.execute(select(t)).mappings().all()
            for i in range(0, len(rows), BATCH):
                d.execute(t.insert(), [dict(r) for r in rows[i:i + BATCH]])
            copied[t.name] = len(rows)
        if dst.dialect.name == "postgresql":                 # explicit ids were inserted: move each sequence past the largest id
            for t in tables:
                pk = list(t.primary_key.columns)
                if len(pk) == 1 and pk[0].type.python_type is int:
                    d.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', '{pk[0].name}'), COALESCE((SELECT MAX({pk[0].name}) FROM {t.name}), 0) + 1, false)"))
    with dst.connect() as c:                                 # verify: row counts must match exactly
        bad = {t.name: (copied[t.name], c.scalar(select(func.count()).select_from(t))) for t in tables if c.scalar(select(func.count()).select_from(t)) != copied[t.name]}
    if bad:
        raise SystemExit(f"Row counts differ after copying: {bad}")
    return copied


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from-url", default=f"sqlite:///{BACKEND_DIR / 'data' / 'ews.db'}")
    ap.add_argument("--to", default=None, help="target database URL; default: DATABASE_URL_UNPOOLED from the project's .env.local (the direct Neon connection, best for bulk copies)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if not a.to:
        from dotenv import dotenv_values
        a.to = dotenv_values(BACKEND_DIR.parent / ".env.local").get("DATABASE_URL_UNPOOLED")
        if not a.to:
            raise SystemExit("No --to given and no DATABASE_URL_UNPOOLED in .env.local (run `neon deploy`).")
    out = migrate(a.from_url, a.to, a.force)
    print("Copied", sum(out.values()), "rows:", ", ".join(f"{k}={v}" for k, v in out.items() if v))
    print("Next: set EWS_DATABASE_URL in backend/.env to the same URL and restart the API.")
