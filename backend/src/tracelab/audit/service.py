"""Writing audit rows.

Every mutation calls this inside its own transaction, so a committed change always
has exactly one audit row and a rolled-back change has none (invariant 5).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from tracelab.audit.models import AuditLog
from tracelab.core.logging import current_request_id


def record(
    session: Session,
    *,
    org_id: str,
    actor_type: str,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    after: dict[str, Any] | None = None,
) -> AuditLog:
    row = AuditLog(
        org_id=org_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        after=after,
        request_id=current_request_id(),
    )
    session.add(row)
    return row
