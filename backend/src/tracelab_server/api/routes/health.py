"""Operational endpoints. Unauthenticated by design: a load balancer has no key."""

from __future__ import annotations

import time

from fastapi import APIRouter
from sqlalchemy import func, select, text

from tracelab_server import VERSION
from tracelab_server.api.deps import DbSession
from tracelab_server.config import get_settings
from tracelab_server.db.models import ApiKey
from tracelab_server.tenancy.service import bootstrap_key_from_env

router = APIRouter()
_STARTED_AT = time.monotonic()


@router.get("/health")
def health(session: DbSession) -> dict[str, object]:
    """Liveness. Mirrors the TypeScript shape so existing probes keep working."""
    settings = get_settings()
    # `auth` mirrors the reference API: a configured key means "required". The
    # database is consulted as well, because v0.2.0 can hold per-project keys that
    # the single-key reference could not; `count()` still returns 0, not None, so
    # the earlier `is not None` test could only ever be true.
    has_env_key = bool(settings.bootstrap_api_key or bootstrap_key_from_env())
    has_project_keys = bool(session.scalar(select(func.count()).select_from(ApiKey)))
    auth_required = has_env_key or has_project_keys
    return {
        "status": "ok",
        "service": "tracelab-api",
        "version": VERSION,
        "store": "sqlite" if settings.is_sqlite else "postgres",
        "auth": "required" if auth_required else "open",
        "uptimeSeconds": int(time.monotonic() - _STARTED_AT),
    }


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Kubernetes-style liveness: no database round trip."""
    return {"status": "ok"}


@router.get("/readyz")
def readyz(session: DbSession) -> dict[str, object]:
    """Readiness: proves the database answers and reports the schema revision."""
    revision = session.scalar(text("SELECT version_num FROM alembic_version"))
    return {"status": "ready", "schemaRevision": revision}


@router.get("/version")
def version() -> dict[str, str]:
    return {"version": VERSION, "service": "tracelab-api"}
