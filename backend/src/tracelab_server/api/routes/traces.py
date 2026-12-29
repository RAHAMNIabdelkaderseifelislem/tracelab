"""Read endpoints: trace list, trace detail, scores and statistics."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.telemetry import service

router = APIRouter()


@router.get("/v1/traces")
def list_traces(
    session: DbSession,
    auth: Auth,
    search: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    tags: Annotated[str | None, Query()] = None,
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    limit: Annotated[int | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
) -> dict[str, Any]:
    auth.require_project(project_id)
    tag_list = [tag.strip() for tag in tags.split(",") if tag.strip()] if tags else None
    return service.list_traces(
        session,
        auth,
        search=search,
        status=status if status in {"ok", "error"} else None,
        tags=tag_list,
        from_=from_,
        to=to,
        limit=limit,
        cursor=cursor,
    )


@router.get("/v1/traces/{trace_id}")
def get_trace(
    trace_id: str,
    session: DbSession,
    auth: Auth,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
) -> dict[str, Any]:
    auth.require_project(project_id)
    trace = service.get_trace(session, auth, trace_id)
    return {"trace": trace, "scores": service.list_scores(session, auth, trace_id)}


@router.get("/v1/traces/{trace_id}/scores")
def get_trace_scores(
    trace_id: str,
    session: DbSession,
    auth: Auth,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
) -> dict[str, Any]:
    auth.require_project(project_id)
    return {"items": service.list_scores(session, auth, trace_id)}


@router.get("/v1/stats")
def stats(
    session: DbSession,
    auth: Auth,
    window_hours: Annotated[int, Query(alias="windowHours")] = 24,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
) -> dict[str, Any]:
    auth.require_project(project_id)
    return service.stats(session, auth, window_hours)
