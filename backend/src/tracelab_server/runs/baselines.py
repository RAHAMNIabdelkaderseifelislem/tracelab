"""Named baselines: runs promoted as a project's reference (v0.7.0, M11).

A baseline is a decision, not a measurement: promoting a run records
``name -> run_id`` in the project's namespace and nothing about the run
changes. The regression gate resolves a baseline name to its run and
compares candidates against it; the run row itself stays immutable
history. Names are unique per project (409 on a duplicate — moving a
baseline is delete + promote, never a silent overwrite).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import conflict, not_found
from tracelab_server.db.models import Baseline
from tracelab_server.runs import engine


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def to_wire(baseline: Baseline) -> dict[str, Any]:
    return {
        "id": baseline.id,
        "name": baseline.name,
        "runId": baseline.run_id,
        "projectId": baseline.project_id,
        "createdAt": _iso(baseline.created_at),
    }


def promote(session: Session, *, org_id: str, project_id: str, name: str, run_id: str) -> Baseline:
    """Point ``name`` at an existing run of this project."""
    engine.get(session, org_id=org_id, project_id=project_id, run_id=run_id)
    existing = session.scalar(
        select(Baseline).where(Baseline.project_id == project_id, Baseline.name == name)
    )
    if existing is not None:
        raise conflict(f"baseline {name!r} already exists in this project")
    row = Baseline(
        id=new_id("bsl"),
        org_id=org_id,
        project_id=project_id,
        name=name,
        run_id=run_id,
    )
    session.add(row)
    session.flush()
    return row


def list_baselines(
    session: Session, *, org_id: str, project_id: str, name: str | None = None
) -> list[Baseline]:
    query = select(Baseline).where(Baseline.org_id == org_id, Baseline.project_id == project_id)
    if name is not None:
        query = query.where(Baseline.name == name)
    return list(session.scalars(query.order_by(Baseline.created_at, Baseline.id)))


def get_baseline(session: Session, *, org_id: str, project_id: str, baseline_id: str) -> Baseline:
    row = session.scalar(
        select(Baseline).where(
            Baseline.id == baseline_id,
            Baseline.org_id == org_id,
            Baseline.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("baseline not found")
    return row


def resolve_by_name(session: Session, *, org_id: str, project_id: str, name: str) -> Baseline:
    row = session.scalar(
        select(Baseline).where(
            Baseline.org_id == org_id,
            Baseline.project_id == project_id,
            Baseline.name == name,
        )
    )
    if row is None:
        raise not_found(f"baseline {name!r} not found")
    return row


def delete_baseline(session: Session, *, org_id: str, project_id: str, baseline_id: str) -> None:
    row = get_baseline(session, org_id=org_id, project_id=project_id, baseline_id=baseline_id)
    session.delete(row)
    session.flush()
