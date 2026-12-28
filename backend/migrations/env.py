"""Alembic environment: wires migrations to the app's models and settings."""
from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.db import Base
from app.config import Settings

# Make app.* importable when alembic runs from the backend/ directory.
config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Import every model module so Base.metadata is complete at autogenerate
# time. As models land in later tasks, add their modules here.
import app.models  # noqa: F401  (created in Task 2)

target_metadata = Base.metadata


def _url() -> str:
    # Allow an explicit override, else use the app's configured URL.
    return os.environ.get("ALEMBIC_DATABASE_URL") or Settings().DATABASE_URL


def run_migrations_offline() -> None:
    url = _url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _url()
    configuration = {"sqlalchemy.url": url}
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=url.startswith("sqlite"),
        )
        with context.begin_transaction():
            context.run_migrations()


if context.get_context().as_sql:
    run_migrations_offline()
else:
    run_migrations_online()
