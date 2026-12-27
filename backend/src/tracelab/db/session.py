"""Engine and session factory.

Synchronous SQLAlchemy by design (ADR-0004): simple transaction boundaries beat a
higher concurrency ceiling the product does not yet need.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from tracelab.config import get_settings

_engine = None
_SessionFactory: sessionmaker[Session] | None = None


def get_engine(  # type: ignore[no-untyped-def]
    url: str | None = None,
    *,
    echo: bool = False,
):
    """Return a process-wide engine (or one for an explicit URL, used by tests)."""
    global _engine, _SessionFactory
    target = url or get_settings().database_url
    if _engine is None or str(_engine.url) != target:
        _engine = create_engine(
            target,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            echo=echo,
            future=True,
        )
        _SessionFactory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_session_factory(url: str | None = None) -> sessionmaker[Session]:
    get_engine(url)
    assert _SessionFactory is not None
    return _SessionFactory


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    factory = get_session_factory(url)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
