"""Request dependencies: database session, authentication, error translation."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from tracelab_server.core.errors import ApiError, unauthorized
from tracelab_server.db.session import get_session_factory
from tracelab_server.tenancy.service import AuthContext


def get_db() -> Iterator[Session]:
    """One session per request, committed on success."""
    session = get_session_factory()()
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
