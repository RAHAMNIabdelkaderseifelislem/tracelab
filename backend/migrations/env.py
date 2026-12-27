"""Alembic environment.

Reads the database URL from the environment (`TRACELAB_DATABASE_URL`), sets a
lock timeout so a waiting DDL statement cannot block traffic, and imports the
model registry so autogenerate sees every table (ADR-0023).
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from tracelab.config import get_settings
from tracelab.db import registry  # noqa: F401  (import side effect: metadata)
from tracelab.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

url = os.environ.get("TRACELAB_DATABASE_URL") or get_settings().database_url
config.set_main_option("sqlalchemy.url", url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        # A DDL statement waiting on a lock blocks writers; fail fast instead.
        # NOTE: this must be committed immediately. Under SQLAlchemy 2.x any
        # statement opens an implicit transaction, and if one is already open
        # Alembic treats `begin_transaction()` as a no-op - the migration then
        # reports success and silently rolls back when the connection closes.
        connection.execute(text("SET lock_timeout = '3s'"))
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
