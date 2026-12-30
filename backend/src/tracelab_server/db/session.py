"""Engine and session factory.

Synchronous SQLAlchemy by design: one request, one transaction, no hidden
await points. The async driver buys concurrency this service does not need yet
and costs a debugging framework it cannot afford.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from tracelab_server.config import get_settings

logger = logging.getLogger("tracelab.db")

#: A transaction that runs this long holds SQLite's single write lock for its whole
#: duration, and every other writer — including authentication — waits behind it.
#: Nothing in this service should take a second, so when one does it is a bug, and
#: naming the frame that opened it is the difference between a diagnosis and a
#: guessing game. Postgres does not serialise writers, so this is SQLite's tax.
SLOW_TRANSACTION_SECONDS = 1.0

#: How long a SQLite writer waits for the lock before giving up, in milliseconds.
SQLITE_BUSY_TIMEOUT_MS = 15000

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
        # a 500 on score ingest while a worker poll was in flight. Patience is the
        # documented remedy; Postgres, which is what CI and Docker use, never takes
        # this path.
        #
        # Five seconds was too little once tracing arrived: a run keeps three case
        # threads writing, and an instrumented target answers each case by posting
        # its spans back, so a burst is a run's writes *plus* a span batch per case.
        # Every expiry cost something real - a 503 to the exporter, which then
        # dropped the batch - so the wait is now long enough to outlast a burst.
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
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


def _caller_outside_contextlib(frame: FrameType) -> FrameType:
    """Walk out of `contextlib` so the warning names the code that opened the scope."""
    current: FrameType | None = frame
    while current is not None and current.f_code.co_filename.endswith(
        ("contextlib.py", "db/session.py")
    ):
        current = current.f_back
    return current or frame


def note_transaction_origin(caller: FrameType | None = None, label: str | None = None) -> str:
    """Describe who opened a transaction, for the slow-transaction warning."""
    frame = caller
    if frame is None:
        return "unknown"
    filename = frame.f_code.co_filename.rsplit("/", 1)[-1]
    where = f"{filename}:{frame.f_lineno} in {frame.f_code.co_name}"
    return f"{label} {where}" if label else where


def warn_if_slow(started: float, origin: str) -> None:
    spent = time.monotonic() - started
    if spent >= SLOW_TRANSACTION_SECONDS:
        logger.warning("slow transaction: %.2fs held by %s", spent, origin)


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = get_session_factory(url)()
    # `sys._getframe` rather than `inspect.stack`: this runs on every request and
    # every case, and the traceback machinery costs more than the check is worth.
    origin = note_transaction_origin(_caller_outside_contextlib(sys._getframe(1)))
    started = time.monotonic()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        warn_if_slow(started, origin)
