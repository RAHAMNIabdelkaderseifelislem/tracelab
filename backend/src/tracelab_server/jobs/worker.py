"""The worker loop.

One process, no scheduler: it leases jobs, runs them, records the outcome, and
sleeps when there is nothing to do. Handlers are idempotent because delivery is
at-least-once by design (a lease can expire while a job is still running).
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from tracelab_server.config import get_settings
from tracelab_server.db.models import Job, Project, Trace
from tracelab_server.db.session import session_scope
from tracelab_server.jobs import queue
from tracelab_server.telemetry import service as telemetry

logger = logging.getLogger("tracelab.worker")


class JobScopeError(PermissionError):
    """The job names a record its organisation does not own."""


def _require_scope(session: Session, job: Job, *, org_id: str | None) -> None:
    """Refuse to act on a record outside the job's organisation.

    Defence in depth: the API resolves targets before enqueueing, but a job can
    also be written by an operator, an older build or a bug. ``org_id`` is None
    only for records created outside any tenant (system work) and is treated as
    trusted; anything else must match exactly.
    """
    if job.org_id is None or org_id == job.org_id:
        return
    raise JobScopeError(f"job {job.id} is scoped to another organisation")


def handle_trace_reprice(session: Session, job: Job) -> dict[str, Any]:
    trace_id = job.payload.get("traceId")
    if not trace_id:
        raise ValueError("trace.reprice requires payload.traceId")
    trace = session.get(Trace, str(trace_id))
    if trace is None:
        raise ValueError(f"no trace {trace_id}")
    project = session.get(Project, trace.project_id)
    _require_scope(session, job, org_id=project.org_id if project else None)
    updated = telemetry.reprice_trace(session, str(trace_id))
    return {"updatedSpans": updated}


def handle_project_recost(session: Session, job: Job) -> dict[str, Any]:
    """Recompute costs for every trace in a project, one trace at a time."""
    from sqlalchemy import select

    from tracelab_server.db.models import Trace

    project_id = job.payload.get("projectId")
    if not project_id:
        raise ValueError("project.recost requires payload.projectId")
    project = session.get(Project, str(project_id))
    if project is None:
        raise ValueError(f"no project {project_id}")
    _require_scope(session, job, org_id=project.org_id)
    trace_ids = session.scalars(select(Trace.id).where(Trace.project_id == project.id)).all()
    updated = sum(telemetry.reprice_trace(session, trace_id) for trace_id in trace_ids)
    return {"traces": len(trace_ids), "updatedSpans": updated}


HANDLERS: dict[str, Callable[[Session, Job], dict[str, Any]]] = {
    "trace.reprice": handle_trace_reprice,
    "project.recost": handle_project_recost,
}


def run_once(worker_id: str | None = None) -> int:
    """Claim and run one batch. Returns how many jobs ran."""
    worker = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    ran = 0
    with session_scope() as session:
        jobs = queue.claim(session, worker_id=worker)
        session.commit()
        for job in jobs:
            handler = HANDLERS.get(job.kind)
            # Read the id *now*. After a failed flush the session is poisoned -
            # every attribute access tries to reload and raises
            # PendingRollbackError - so the handler must not touch `job` before
            # it has been recovered.
            job_id = job.id
            try:
                if handler is None:
                    raise ValueError(f"no handler for {job.kind}")
                result = handler(session, job)
                queue.complete(session, job)
                logger.info("job_succeeded", extra={"job_id": job_id, "result": result})
            except JobScopeError as exc:
                # Permanent: the payload names a record this organisation does
                # not own. Retrying cannot change that.
                session.rollback()
                logger.warning("job_refused", extra={"job_id": job_id, "reason": str(exc)})
                refreshed = session.get(Job, job_id)
                if refreshed is not None:
                    queue.bury(session, refreshed, f"{type(exc).__name__}: {exc}")
            except Exception as exc:
                session.rollback()
                logger.exception("job_failed", extra={"job_id": job_id})
                refreshed = session.get(Job, job_id)
                if refreshed is not None:
                    queue.fail(session, refreshed, f"{type(exc).__name__}: {exc}")
            session.commit()
            ran += 1
    return ran


def run_forever(stop_after: int | None = None) -> None:
    """Poll until interrupted. ``stop_after`` runs a bounded number of batches."""
    settings = get_settings()
    running = True

    def _stop(_signum: int, _frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    batches = 0
    logger.info("worker_started", extra={"poll_seconds": settings.worker_poll_seconds})
    while running:
        try:
            ran = run_once()
        except Exception:
            # A transient database error - SQLite's write lock, a dropped
            # Postgres connection - must not take the worker down with it: the
            # loop is the thing that recovers, so the loop is the thing that
            # survives. The failed batch is retried on the next poll.
            logger.exception("worker_batch_failed")
            ran = 0
        batches += 1
        if stop_after is not None and batches >= stop_after:
            break
        if ran == 0:
            time.sleep(settings.worker_poll_seconds)
    logger.info("worker_stopped", extra={"batches": batches})
