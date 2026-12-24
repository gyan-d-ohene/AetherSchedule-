"""SQLAlchemy 2.x engine/session bound to the Django-owned schema.

FastAPI never runs migrations; it attaches to aether_shared.tables metadata
which mirrors apps/*/models.py exactly. All access is SQLAlchemy Core/ORM —
no raw psycopg2 scattered around.

Engines:
  * get_engine()          — primary (reads AND writes)
  * get_read_engine()     — read replica when settings.replica_dsn is set,
                            otherwise the primary. Slot listing is the only
                            consumer; every mutation goes to the primary.
"""
from __future__ import annotations

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.config import get_settings

_engine: Engine | None = None
_session_factory: sessionmaker | None = None
_read_engine: Engine | None = None
_read_session_factory: sessionmaker | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_engine(
            settings.sqlalchemy_dsn,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            future=True,
        )

        @event.listens_for(_engine, "connect")
        def _set_timezone(dbapi_conn, _record):  # pragma: no cover
            cursor = dbapi_conn.cursor()
            cursor.execute("SET timezone = 'UTC'")
            cursor.close()

    return _engine


def get_read_engine() -> Engine:
    """Replica engine when configured; primary otherwise. Read-only by
    convention — nothing in the engine writes through it."""
    global _read_engine
    if _read_engine is None:
        settings = get_settings()
        dsn = settings.replica_dsn or settings.sqlalchemy_dsn
        _read_engine = create_engine(
            dsn,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            future=True,
        )

        @event.listens_for(_read_engine, "connect")
        def _set_timezone_read(dbapi_conn, _record):  # pragma: no cover
            cursor = dbapi_conn.cursor()
            cursor.execute("SET timezone = 'UTC'")
            cursor.close()

    return _read_engine


def get_session_factory() -> sessionmaker:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


def get_read_session_factory() -> sessionmaker:
    """Sessions bound to the read engine (replica when configured)."""
    global _read_session_factory
    if _read_session_factory is None:
        _read_session_factory = sessionmaker(bind=get_read_engine(), expire_on_commit=False, future=True)
    return _read_session_factory


def ping_db() -> bool:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
