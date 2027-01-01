"""Retention policy, dry-run and apply (v0.8.0, M17).

The policy is admin-owned; a dry run is annotator work (it deletes nothing,
and planning is how an operator checks a window before setting it); apply
is admin-only and itself audit-logged by the audit middleware.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import RetentionDryRun, RetentionPolicyPut
from tracelab_server.retention import service as retention_service
from tracelab_server.tenancy.service import AuthContext


def _effective(
    session: Any, auth: AuthContext, override: RetentionDryRun | None
) -> tuple[int | None, int | None]:
    """Windows for a planning pass: explicit override wins, else the policy."""
    if override is not None and (
        override.traces_days is not None or override.runs_days is not None
    ):
        # A field left null in an override means "no window for this class in
        # this pass", NOT "fall back" — a what-if that silently deletes runs
        # when you only asked about traces would be a nasty surprise.
        return override.traces_days, override.runs_days
    row = retention_service.get_policy(session, auth=auth)
    if row is None:
        return None, None
    return row.traces_days, row.runs_days


router = APIRouter()


@router.get("/v1/retention/policy")
def get_policy(session: DbSession, auth: Auth) -> dict[str, Any]:
    return retention_service.policy_view(
        retention_service.get_policy(session, auth=auth), auth=auth
    )


@router.put("/v1/retention/policy")
def put_policy(payload: RetentionPolicyPut, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = retention_service.set_policy(
        session, auth=auth, traces_days=payload.traces_days, runs_days=payload.runs_days
    )
    return retention_service.policy_view(row, auth=auth)


@router.post("/v1/retention/dry-run")
def dry_run(payload: RetentionDryRun, session: DbSession, auth: Auth) -> dict[str, Any]:
    traces_days, runs_days = _effective(session, auth, payload)
    return retention_service.plan(session, auth=auth, traces_days=traces_days, runs_days=runs_days)


@router.post("/v1/retention/apply")
def apply_retention(session: DbSession, auth: Auth) -> dict[str, Any]:
    traces_days, runs_days = _effective(session, auth, None)
    return retention_service.apply(session, auth=auth, traces_days=traces_days, runs_days=runs_days)
