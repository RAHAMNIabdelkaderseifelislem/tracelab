"""Job endpoints: enqueue and inspect background work."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas import JobRequest
from tracelab_server.jobs import queue

router = APIRouter()


@router.post("/v1/jobs", status_code=202)
def enqueue_job(payload: JobRequest, session: DbSession, auth: Auth) -> dict[str, object]:
    job = queue.enqueue(session, kind=payload.kind, payload=payload.payload, org_id=auth.org_id)
    return {"id": job.id, "kind": job.kind, "status": job.status}


@router.get("/v1/jobs")
def list_jobs(
    session: DbSession,
    auth: Auth,
    limit: Annotated[int, Query()] = 20,
) -> dict[str, object]:
    return {"items": queue.list_recent(session, org_id=auth.org_id, limit=limit)}
