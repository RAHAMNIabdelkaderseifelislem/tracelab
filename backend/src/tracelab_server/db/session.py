"""Engine and session factory.

Synchronous SQLAlchemy by design: one request, one transaction, no hidden
await points. The async driver buys concurrency this service does not need yet
and costs a debugging framework it cannot afford.
"""

from __future__ import annotations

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
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def create_db_engine(url: str | None = None, *, echo: bool = False) -> Engine:
    """Create an engine for ``url`` (default: the configured database)."""
    target = url or get_settings().database_url
    if target.startswith("sqlite"):
        engine = create_engine(
            target,
            echo=echo,
            future=True,
            connect_args={"check_same_thread": False},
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
