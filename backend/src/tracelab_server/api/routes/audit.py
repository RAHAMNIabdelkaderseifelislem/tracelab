"""Audit log reads (v0.8.0, M17). Admin-only per the RBAC matrix; scoped to
the caller's project like every other surface.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.audit import service as audit_service

router = APIRouter()


@router.get("/v1/audit")
def list_audit(
    session: DbSession,
    auth: Auth,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    events = audit_service.list_events(session, auth=auth, limit=limit, offset=offset)
    return {"items": [audit_service.view(event) for event in events]}


@router.get("/v1/audit/export")
def export_audit(
    session: DbSession,
    auth: Auth,
    format: Annotated[str, Query(pattern="^(jsonl|csv)$")] = "jsonl",
    limit: Annotated[int, Query(ge=1, le=10000)] = 10000,
) -> PlainTextResponse:
    body = audit_service.export_events(session, auth=auth, fmt=format, limit=limit)
    media_type = "text/csv" if format == "csv" else "application/x-ndjson"
    return PlainTextResponse(
        body,
        media_type=media_type,
        headers={"content-disposition": f'attachment; filename="audit.{format}"'},
    )
