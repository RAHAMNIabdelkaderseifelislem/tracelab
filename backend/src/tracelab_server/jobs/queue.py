"""A durable job queue in one table.

Why not Celery/RQ/Redis: the queue is the database the service already runs, the
volume is thousands of jobs a day, and a second stateful dependency is a second
thing to operate, back up and explain. ``SELECT ... FOR UPDATE SKIP LOCKED`` is
the only feature this design needs from the database, and PostgreSQL has had it
since 9.5.

Behaviour that matters operationally:

* **Claims are leases.** A worker that dies mid-job stops refreshing
  ``locked_at``; after ``TRACELAB_JOB_LEASE_SECONDS`` the job is reclaimed by
  another worker. At-least-once delivery, so handlers must be idempotent.
* **Retries are bounded.** ``attempts`` increments on claim; when it reaches
  ``max_attempts`` the job becomes ``failed`` with ``last_error`` instead of
  being retried forever.
* **Enqueue is transactional.** A job enqueued in the same transaction as the
  data it refers to exists only if that data exists.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tracelab_core.clock import now
from tracelab_core.ids import new_id

from tracelab_server.config import get_settings
from tracelab_server.db.models import Job

KINDS = frozenset({"trace.reprice", "project.recost"})


def enqueue(
    session: Session,
    *,
    kind: str,
    payload: dict[str, Any] | None = None,
    org_id: str | None = None,
    project_id: str | None = None,
    run_at: Any = None,
) -> Job:
    """Enqueue a job.

    ``org_id`` is the tenant the job belongs to and is what the worker checks
    before touching anything (see ``worker.handle_*``). ``project_id`` is
    recorded in the payload for operators reading the queue, and is *not* trusted
    for authorisation: a handler re-resolves the target inside ``org_id``.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown job kind: {kind}")
    body = dict(payload or {})
    if project_id is not None:
        body.setdefault("projectId", project_id)
    job = Job(
        id=new_id("job"),
        org_id=org_id,
        kind=kind,
        payload=body,
        status="queued",
        run_at=run_at or now(),
        max_attempts=get_settings().job_max_attempts,
    )
    session.add(job)
    session.flush()
    return job


def claim(session: Session, *, worker_id: str, limit: int | None = None) -> list[Job]:
    """Lease up to ``limit`` runnable jobs for this worker."""
    settings = get_settings()
    batch = limit or settings.worker_batch
    lease_cutoff = now() - timedelta(seconds=settings.job_lease_seconds)

    # Reclaim jobs whose lease expired before looking for fresh work.
    stale = session.scalars(
        select(Job)
        .where(Job.status == "running", Job.locked_at < lease_cutoff)
        .order_by(Job.run_at)
        .limit(batch)
    ).all()
    for job in stale:
        job.status = "queued"
        job.locked_at = None
        job.locked_by = None
    if stale:
        session.flush()

    stmt = (
        select(Job)
        .where(Job.status == "queued", Job.run_at <= now())
        .order_by(Job.run_at, Job.id)
        .limit(batch)
    )
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    jobs = list(session.scalars(stmt).all())
    for job in jobs:
        job.status = "running"
        job.locked_at = now()
        job.locked_by = worker_id
        job.attempts += 1
    session.flush()
    return jobs


def complete(session: Session, job: Job) -> None:
    job.status = "succeeded"
    job.locked_at = None
    job.last_error = None
    session.flush()


def bury(session: Session, job: Job, error: str) -> None:
    """Fail a job permanently, without retrying.

    For outcomes that cannot improve on a retry — an authorisation failure is
    the example: the same payload will be refused every time, and a retry storm
    on it is just noise in the logs.
    """
    job.last_error = error[:2000]
    job.locked_at = None
    job.status = "failed"
    session.flush()


def fail(session: Session, job: Job, error: str) -> None:
    job.last_error = error[:2000]
    job.locked_at = None
    if job.attempts >= job.max_attempts:
        job.status = "failed"
    else:
        job.status = "queued"
        job.run_at = now() + timedelta(seconds=min(300, 2**job.attempts))
    session.flush()


def pending_count(session: Session, org_id: str | None = None) -> int:
    stmt = select(func.count()).select_from(Job).where(Job.status == "queued")
    if org_id is not None:
        stmt = stmt.where(Job.org_id == org_id)
    return int(session.scalar(stmt) or 0)


def list_recent(session: Session, *, org_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
    stmt = select(Job).order_by(Job.created_at.desc()).limit(min(max(limit, 1), 100))
    if org_id is not None:
        stmt = stmt.where(Job.org_id == org_id)
    from tracelab_core.clock import to_iso

    return [
        {
            "id": job.id,
            "kind": job.kind,
            "status": job.status,
            "attempts": job.attempts,
            "maxAttempts": job.max_attempts,
            "payload": job.payload,
            "lastError": job.last_error,
            "createdAt": to_iso(job.created_at),
            "runAt": to_iso(job.run_at),
        }
        for job in session.scalars(stmt).all()
    ]
