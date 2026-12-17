"""PostgreSQL access (psycopg3, sync pool) and migrations."""
import contextlib
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import get_settings

_pool = None
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(get_settings().database_url, min_size=1, max_size=12,
                               kwargs={"row_factory": dict_row, "autocommit": False}, open=True,
                               timeout=15)
    return _pool


def close_pool():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextlib.contextmanager
def conn():
    """Transaction scope: commits on success, rolls back on error."""
    with pool().connection() as c:
        yield c


def migrate(database_url=None):
    url = database_url or get_settings().database_url
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
        done = {r[0] for r in c.execute("SELECT version FROM schema_migrations").fetchall()}
        applied = []
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name in done:
                continue
            with c.transaction():
                c.execute(f.read_text())
                c.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (f.name,))
            applied.append(f.name)
        return applied
