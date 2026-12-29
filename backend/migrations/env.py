"""Alembic environment.

Reads the URL from ``TRACELAB_DATABASE_URL``, imports the model metadata so
autogenerate sees every table (ADR-0023), and keeps a lock timeout on PostgreSQL
so a waiting DDL statement cannot block traffic for minutes.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context

from tracelab_server.config import get_settings
from tracelab_server.db import models  # noqa: F401  (import registers the tables)
from tracelab_server.db.base import Base
from tracelab_server.db.session import create_db_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    return os.environ.get("TRACELAB_DATABASE_URL") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_db_engine(_url())
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            # Bound the time a DDL statement may wait for a lock. Committed
            # immediately: SQLAlchemy 2.0 opens an implicit transaction for the
            # SET, and leaving it open would silently roll back the migration.
            connection.exec_driver_sql("SET lock_timeout = '5s'")
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # SQLite cannot ALTER most constraints; batch mode recreates the table.
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()
        # Belt and braces: PostgreSQL DDL is transactional, so an uncommitted
        # connection means an unmigrated database that still reports success.
        connection.commit()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
