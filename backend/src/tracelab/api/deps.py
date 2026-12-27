"""FastAPI dependencies: session, principal, project resolution."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from tracelab.core.errors import ApiError
from tracelab.db.session import get_session_factory
from tracelab.tenancy.models import Project
from tracelab.tenancy.service import Principal, authenticate, resolve_project


def get_db(request: Request) -> Iterator[Session]:
    """One session (and one transaction) per request.

    The engine comes from `app.state` so tests can point the whole application at
    a throwaway database without monkey-patching module globals.
    """
    factory = getattr(request.app.state, "session_factory", None) or get_session_factory()
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]


#: Declared only so `openapi.json` documents the scheme; validation below is
#: explicit, because a bad scheme must produce our error envelope, not FastAPI's.
bearer_scheme = HTTPBearer(auto_error=False, description="TraceLab API key")


def get_principal(
    session: DbSession,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    if not authorization and bearer is not None:
        authorization = f"{bearer.scheme} {bearer.credentials}"
    if not authorization:
        raise ApiError("unauthorized", "missing Authorization header")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError("unauthorized", "expected 'Authorization: Bearer <api-key>'")
    return authenticate(session, token.strip())


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def get_project(
    session: DbSession,
    principal: CurrentPrincipal,
    x_tracelab_project: Annotated[str | None, Header()] = None,
) -> Project:
    return resolve_project(session, principal, x_tracelab_project)


CurrentProject = Annotated[Project, Depends(get_project)]


def require_scope(principal: Principal, scope: str) -> None:
    principal.require(scope)
