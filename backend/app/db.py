"""Database engine + session factory.

SQLite is the default (ADR-002). WAL mode and ``check_same_thread=False``
are enabled so the single-process dev server can open the same file across
threads (uvicorn's threadpool) without lock contention. For PostgreSQL the
same code works unchanged — no Postgres-specific SQL is used anywhere
(models use only cross-DB types; JSON is stored as TEXT).
"""
from __future__ import annotations

import os
from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base shared by all ORM models."""

    pass


class PKMixin:
    """Adds a shared integer primary-key column."""

    id: int


def _build_engine(database_url: str, echo: bool = False):
    kwargs: dict = {"echo": echo, "pool_pre_ping": True}

    if database_url.startswith("sqlite"):
        # SQLite needs the thread flag; PostgreSQL uses its own pool and
        # ignores this key entirely, so set it only when relevant.
        kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_engine(database_url, **kwargs)

    if database_url.startswith("sqlite"):
        # WAL gives concurrent readers a clean lock; a write transaction
        # still blocks writers, but our transactions are short (one card
        # move, one auth rotation) so contention stays trivial.
        @event.listens_for(engine, "connect")
        def _enable_sqlite_pragmas(dbapi_conn, _record) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        # The file must live on a real directory; SQLite won't create it.
        _ensure_sqlite_dir(database_url)

    return engine


def _ensure_sqlite_dir(database_url: str) -> None:
    # "sqlite:///./sprintboard.db" -> "./sprintboard.db"
    path = database_url.split("sqlite:///", 1)[-1]
    if path and path not in {":memory:", "sqlite:////memory"}:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)


def _make_engine_and_session() -> tuple:
    settings = get_settings()
    engine = _build_engine(settings.DATABASE_URL)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, SessionLocal


# Module-level singletons for the running app. Tests build their own engine
# via :func:`init_test_session` and swap these out.
Engine, SessionLocal = _make_engine_and_session()


def init_test_session(database_url: str, echo: bool = False):
    """Point the module-level factory at a fresh engine (used by tests)."""
    global Engine, SessionLocal
    Engine = _build_engine(database_url, echo=echo)
    SessionLocal = sessionmaker(bind=Engine, autoflush=False, expire_on_commit=False)
    return Engine, SessionLocal


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: one session per request, closed on exit."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
