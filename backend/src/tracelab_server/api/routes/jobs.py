"""Job endpoints: enqueue and inspect background work."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas import JobRequest
from tracelab_server.core.errors import invalid_payload
from tracelab_server.jobs import queue
from tracelab_server.tenancy.service import project_in_org, trace_in_org

router = APIRouter()


def _authorise_target(session: DbSession, auth: Auth, payload: JobRequest) -> None:
    """Resolve the job's target **inside the caller's organisation**, or refuse.

    A job payload names a record, and the worker acts on whatever it names. If
    the API does not resolve that record in the caller's organisation here, an
    authenticated tenant can make the worker write to another tenant's data —
    which is exactly what happened before this check existed (cost fields of a
    foreign trace were rewritten by a job enqueued from another organisation).
    """
    if payload.kind == "trace.reprice":
        trace_id = payload.payload.get("traceId")
        if not isinstance(trace_id, str) or not trace_id:
            raise invalid_payload([{"path": "payload.traceId", "message": "Required"}])
        trace_in_org(session, org_id=auth.org_id, trace_id=trace_id)
    else:  # project.recost
        project_ref = payload.payload.get("projectId")
        if not isinstance(project_ref, str) or not project_ref:
            raise invalid_payload([{"path": "payload.projectId", "message": "Required"}])
        project_in_org(session, org_id=auth.org_id, project_ref=project_ref)


@router.post("/v1/jobs", status_code=202)
def enqueue_job(payload: JobRequest, session: DbSession, auth: Auth) -> dict[str, object]:
    _authorise_target(session, auth, payload)
    project = payload.payload.get("projectId")
    job = queue.enqueue(
        session,
        kind=payload.kind,
        payload=payload.payload,
        org_id=auth.org_id,
        project_id=project if isinstance(project, str) else None,
    )
    return {"id": job.id, "kind": job.kind, "status": job.status}


@router.get("/v1/jobs")
def list_jobs(
    session: DbSession,
    auth: Auth,
    limit: Annotated[int, Query()] = 20,
) -> dict[str, object]:
    return {"items": queue.list_recent(session, org_id=auth.org_id, limit=limit)}
