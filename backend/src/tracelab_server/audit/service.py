"""Audit-event storage and export (v0.8.0, M17).

Recording lives here; *when* to record lives in the audit middleware
(``api/app.py``): every mutating ``/v1`` request that succeeds produces
exactly one event. Events record who acted (bootstrap key / API key /
member session), with what role, on which route — never a request body
or a credential, so the log itself is safe to export and archive.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.db.models import AuditEvent
from tracelab_server.tenancy.service import AuthContext

EXPORT_LIMIT_MAX = 10_000


def record(
    session: Session,
    *,
    auth: AuthContext,
    method: str,
    path: str,
    status_code: int,
    target_id: str | None = None,
) -> AuditEvent:
    """Append one audit event for a successful mutation."""
    event = AuditEvent(
        id=new_id("aud"),
        org_id=auth.org_id,
        project_id=auth.project_id,
        actor_kind=auth.actor_kind,
        actor_id=auth.actor_id,
        member_id=auth.member_id,
        role=auth.role,
        method=method,
        path=path,
        status_code=status_code,
        target_id=target_id,
    )
    session.add(event)
    session.flush()
    return event


def view(event: AuditEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "orgId": event.org_id,
        "projectId": event.project_id,
        "actorKind": event.actor_kind,
        "actorId": event.actor_id,
        "memberId": event.member_id,
        "role": event.role,
        "method": event.method,
        "path": event.path,
        "statusCode": event.status_code,
        "targetId": event.target_id,
        "createdAt": event.created_at.isoformat() if event.created_at else None,
    }


def _scoped(session: Session, auth: AuthContext) -> Any:
    """Events this credential may see: its own project, nothing wider.

    An admin *member* session resolves to the org's first project like any
    other credential (see tenancy ``_authenticate_session``), so the audit
    view is project-shaped for every actor kind — a key for project A must
    never export project B's audit trail, and sessions inherit the same
    boundary rather than silently widening it.
    """
    return (
        select(AuditEvent)
        .where(AuditEvent.org_id == auth.org_id, AuditEvent.project_id == auth.project_id)
        .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
    )


def list_events(
    session: Session, *, auth: AuthContext, limit: int = 200, offset: int = 0
) -> list[AuditEvent]:
    """Most recent events first (the list view), still project-scoped."""
    stmt = _scoped(session, auth).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    return list(session.scalars(stmt.limit(limit).offset(offset)).all())


def _csv_safe(value: Any) -> Any:
    """Neutralise spreadsheet formula injection in exported cells.

    A cell starting with ``=``, ``+``, ``-``, ``@``, a tab or a carriage
    return executes as a formula when the export is opened in a
    spreadsheet. Prefixing a single quote renders it inert text in Excel,
    Sheets and LibreOffice alike. Audit fields are mostly server-generated
    ids today; escaping by default keeps that true by construction, not by
    convention, if a free-text field ever joins the export.
    """
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def export_events(session: Session, *, auth: AuthContext, fmt: str, limit: int) -> str:
    """Chronological export as JSONL or CSV (the M17 deliverable)."""
    capped = max(1, min(limit, EXPORT_LIMIT_MAX))
    events = list(session.scalars(_scoped(session, auth).limit(capped)).all())
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer,
            fieldnames=[
                "id",
                "createdAt",
                "actorKind",
                "actorId",
                "memberId",
                "role",
                "method",
                "path",
                "statusCode",
                "targetId",
            ],
        )
        writer.writeheader()
        for event in events:
            row = view(event)
            writer.writerow({key: _csv_safe(row[key]) for key in writer.fieldnames})
        return buffer.getvalue()
    return "".join(json.dumps(view(event)) + "\n" for event in events)
