"""Engine and session factory.

Synchronous SQLAlchemy by design: one request, one transaction, no hidden
await points. The async driver buys concurrency this service does not need yet
and costs a debugging framework it cannot afford.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from tracelab_server.config import get_settings

_engines: dict[str, Engine] = {}
_factories: dict[str, sessionmaker[Session]] = {}


def _apply_sqlite_pragmas(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection: object, _record: object) -> None:
        # No implicit BEGIN: the transaction is opened explicitly in `_begin`
        # below, as `BEGIN IMMEDIATE`.
        dbapi_connection.isolation_level = None  # type: ignore[attr-defined]
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        # Journal mode is a property of the *file*, not the connection, so setting
        # it on every connect is only ever a no-op — except when two connections
        # open at the same instant, where the switch needs a lock it cannot wait
        # for and raises `database is locked`. That is what happened the first time
        # a run engine opened several case sessions in parallel. Read it first and
        # only write when it is not already WAL.
        mode = cursor.execute("PRAGMA journal_mode").fetchone()
        if not mode or str(mode[0]).lower() != "wal":
            with contextlib.suppress(Exception):
                # A losing race is harmless: journal mode is persistent, and the
                # next connection to open will find it already WAL.
                cursor.execute("PRAGMA journal_mode=WAL")
        # The dev stack runs the API and a worker against one SQLite file. Both
        # write, and SQLite refuses a second writer immediately unless it is told
        # to wait - which surfaced as `OperationalError: database is locked` and
        # a 500 on score ingest while a worker poll was in flight. Five seconds
        # of patience is the documented remedy; Postgres, which is what CI and
        # Docker use, never takes this path.
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _begin(connection: object) -> None:
        """Open every SQLite transaction as ``BEGIN IMMEDIATE``.

        The dev stack runs the API and a worker against one file. A transaction
        that reads first and writes later - authentication reads a key and then
        stamps ``last_used_at`` - takes a read snapshot, and if another process
        commits in between, SQLite refuses the upgrade with ``SQLITE_BUSY``
        *immediately*: the busy timeout does not apply, because waiting could
        deadlock. That surfaced as `database is locked` and a 500 on ingest while
        the worker was polling. Taking the write lock up front removes the
        upgrade entirely; writers queue instead of failing. Postgres never takes
        this path - it is the database CI and Docker use.
        """
        connection.exec_driver_sql("BEGIN IMMEDIATE")  # type: ignore[attr-defined]


def create_db_engine(url: str | None = None, *, echo: bool = False) -> Engine:
    """Create an engine for ``url`` (default: the configured database)."""
    target = url or get_settings().database_url
    if target.startswith("sqlite"):
        engine = create_engine(
            target,
            echo=echo,
            future=True,
            connect_args={"check_same_thread": False, "isolation_level": None},
            poolclass=StaticPool if ":memory:" in target else None,
        )
        _apply_sqlite_pragmas(engine)
        return engine
    return create_engine(
        target, echo=echo, pool_pre_ping=True, pool_size=5, max_overflow=5, future=True
    )


def get_engine(url: str | None = None) -> Engine:
    """Process-wide engine, keyed by URL so tests can point at their own database."""
    target = url or get_settings().database_url
    if target not in _engines:
        _engines[target] = create_db_engine(target)
    return _engines[target]


def get_session_factory(url: str | None = None) -> sessionmaker[Session]:
    target = url or get_settings().database_url
    if target not in _factories:
        _factories[target] = sessionmaker(
            bind=get_engine(target), expire_on_commit=False, future=True
        )
    return _factories[target]


def dispose_engines() -> None:
    """Close every pooled connection. Used between tests and on shutdown."""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
    _factories.clear()


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = get_session_factory(url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
