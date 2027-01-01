"""Request dependencies: database session, authentication, error translation."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from tracelab_server.core.errors import ApiError, unauthorized
from tracelab_server.db.session import (
    get_session_factory,
    note_transaction_origin,
    warn_if_slow,
)
from tracelab_server.tenancy.service import AuthContext


def get_db(request: Request) -> Iterator[Session]:
    """One session per request, committed on success.

    The session is open for the whole request, and on SQLite ``BEGIN IMMEDIATE``
    means it holds the database's single write lock for that whole time. A handler
    that waits on the network inside this window (a probe, say) therefore blocks
    every other writer — including authentication — and they start failing once the
    busy timeout runs out. Logging slow transactions is how that stays visible.
    """
    session = get_session_factory()()
    # The audit middleware (api/app.py) records the mutation's audit event
    # into this very session, under a savepoint, before teardown commits it:
    # a second session here would deadlock on SQLite's single write lock
    # (the handler session is still open) and lose the event after a 15s
    # busy-timeout. Same transaction = the event and the mutation commit
    # together, or not at all.
    request.state.db_session = session
    origin = note_transaction_origin(sys._getframe(1), label=request.url.path)
    started = time.monotonic()
    try:
        yield session
        session.commit()
    except ApiError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        warn_if_slow(started, origin)


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def get_auth_context(request: Request) -> AuthContext:
    """The context resolved by the authentication middleware.

    Missing state means the route is public or the middleware did not run; both
    are programming errors, so the request is refused rather than treated as
    anonymous access.
    """
    context: AuthContext | None = getattr(request.state, "auth", None)
    if context is None:
        raise unauthorized()
    return context


DbSession = Annotated[Session, Depends(get_db)]
Auth = Annotated[AuthContext, Depends(get_auth_context)]
