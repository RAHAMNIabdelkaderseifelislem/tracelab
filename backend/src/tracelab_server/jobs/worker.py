"""The worker loop.

One process, no scheduler: it leases jobs, runs them, records the outcome, and
sleeps when there is nothing to do. Handlers are idempotent because delivery is
at-least-once by design (a lease can expire while a job is still running).
"""

from __future__ import annotations

import logging
import signal
import socket
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from tracelab_server.config import get_settings
from tracelab_server.db.models import Job
from tracelab_server.db.session import session_scope
from tracelab_server.jobs import queue
from tracelab_server.telemetry import service as telemetry

logger = logging.getLogger("tracelab.worker")


def handle_trace_reprice(session: Session, job: Job) -> dict[str, Any]:
    trace_id = job.payload.get("traceId")
    if not trace_id:
        raise ValueError("trace.reprice requires payload.traceId")
    updated = telemetry.reprice_trace(session, str(trace_id))
    return {"updatedSpans": updated}


def handle_project_recost(session: Session, job: Job) -> dict[str, Any]:
    """Recompute costs for every trace in a project, one trace at a time."""
    from sqlalchemy import select

    from tracelab_server.db.models import Trace

    project_id = job.payload.get("projectId")
    if not project_id:
        raise ValueError("project.recost requires payload.projectId")
    trace_ids = session.scalars(select(Trace.id).where(Trace.project_id == project_id)).all()
    updated = sum(telemetry.reprice_trace(session, trace_id) for trace_id in trace_ids)
    return {"traces": len(trace_ids), "updatedSpans": updated}


HANDLERS: dict[str, Callable[[Session, Job], dict[str, Any]]] = {
    "trace.reprice": handle_trace_reprice,
    "project.recost": handle_project_recost,
}


def run_once(worker_id: str | None = None) -> int:
    """Claim and run one batch. Returns how many jobs ran."""
    worker = worker_id or f"{socket.gethostname()}:{__import__('os').getpid()}"
    ran = 0
    with session_scope() as session:
        jobs = queue.claim(session, worker_id=worker)
        session.commit()
        for job in jobs:
            handler = HANDLERS.get(job.kind)
            try:
                if handler is None:
                    raise ValueError(f"no handler for {job.kind}")
                result = handler(session, job)
                queue.complete(session, job)
                logger.info("job_succeeded", extra={"job_id": job.id, "result": result})
            except Exception as exc:
                logger.exception("job_failed", extra={"job_id": job.id})
                session.rollback()
                job = session.get(Job, job.id) or job
                queue.fail(session, job, f"{type(exc).__name__}: {exc}")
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
        ran = run_once()
        batches += 1
        if stop_after is not None and batches >= stop_after:
            break
        if ran == 0:
            time.sleep(settings.worker_poll_seconds)
    logger.info("worker_stopped", extra={"batches": batches})
