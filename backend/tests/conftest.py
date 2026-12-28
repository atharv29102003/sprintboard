"""Shared fixtures: a fresh app wired to a per-test temp SQLite DB.

The test app is built with an explicit Settings instance pointing at a
temporary file, so no .env is ever read (Global Constraint). Each test
gets its own file and schema, torn down afterwards.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Base, init_test_session
from app.main import create_app


@pytest.fixture()
def app(tmp_path: Iterator) -> Iterator:
    db_file = tmp_path / "test.sqlite3"
    url = f"sqlite:///{db_file.as_posix()}"

    settings = Settings(
        _env_file=None,  # never read .env in tests
        DATABASE_URL=url,
        SECRET_KEY="test-secret-key-do-not-use-in-prod",
        ENV="test",
    )

    # Point the module-level engine/session factory at the temp file.
    engine, _session_factory = init_test_session(url)
    from app.db import Base

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    application = create_app(settings)
    yield application
    Base.metadata.drop_all(engine)


@pytest.fixture()
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db(app):
    """A raw ORM session against the same temp database as the app."""
    from app.db import SessionLocal

    session = SessionLocal()
    yield session
    session.close()
