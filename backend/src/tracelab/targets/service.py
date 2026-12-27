"""Target registry services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab.audit.service import record
from tracelab.core.clock import now
from tracelab.core.errors import ApiError, not_found
from tracelab.core.ids import new_id
from tracelab.targets import client as target_client
from tracelab.targets.models import Target, TargetProbe
from tracelab.tenancy.service import Principal


@dataclass(frozen=True)
class TargetInput:
    name: str
    endpoint_url: str
    method: str = "POST"
    auth_mode: str = "none"
    auth_header: str = "Authorization"
    secret_ref: str | None = None
    architecture: dict[str, Any] | None = None
    response_config: dict[str, Any] | None = None
    declared_level: str | None = None


def to_spec(target: Target) -> target_client.TargetSpec:
    return target_client.TargetSpec(
        endpoint_url=target.endpoint_url,
        method=target.method,
        auth_mode=target.auth_mode,
        auth_header=target.auth_header,
        secret_ref=target.secret_ref,
        response_config=dict(target.response_config or {}),
    )


def create_target(
    session: Session, principal: Principal, project_id: str, payload: TargetInput, *, actor_id: str
) -> Target:
    existing = session.execute(
        select(Target).where(Target.project_id == project_id, Target.name == payload.name)
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError("identity_conflict", f"a target named {payload.name!r} already exists")

    target = Target(
        id=new_id("tgt"),
        org_id=principal.org_id,
        project_id=project_id,
        name=payload.name,
        endpoint_url=payload.endpoint_url,
        method=payload.method,
        auth_mode=payload.auth_mode,
        auth_header=payload.auth_header,
        secret_ref=payload.secret_ref,
        architecture=payload.architecture or {},
        response_config=payload.response_config or {},
        declared_level=payload.declared_level,
    )
    session.add(target)
    record(
        session,
        org_id=principal.org_id,
        actor_type=principal.actor_type,
        actor_id=actor_id,
        action="target.create",
        resource_type="target",
        resource_id=target.id,
        after={
            "name": target.name,
            "endpointUrl": target.endpoint_url,
            "authMode": target.auth_mode,
            "declaredLevel": target.declared_level,
        },
    )
    session.flush()
    return target


def get_target(session: Session, principal: Principal, target_id: str) -> Target:
    target = session.get(Target, target_id)
    if target is None or target.org_id != principal.org_id:
        raise not_found("target", target_id)
    return target


def list_targets(session: Session, principal: Principal, project_id: str) -> list[Target]:
    stmt = (
        select(Target)
        .where(Target.project_id == project_id, Target.org_id == principal.org_id)
        .order_by(Target.created_at.desc())
    )
    return list(session.execute(stmt).scalars())


def probe_target(
    session: Session,
    principal: Principal,
    target: Target,
    *,
    timeout_seconds: float = 10.0,
    actor_id: str,
    http_client: Any = None,
) -> TargetProbe:
    """Call the target once, record what actually happened, and store the level
    we observed (not the level the user declared)."""
    call = target_client.probe(to_spec(target), timeout_seconds=timeout_seconds, client=http_client)
    ok = call.kind == target_client.KIND_OK
    probe = TargetProbe(
        id=new_id("tgt"),
        org_id=principal.org_id,
        target_id=target.id,
        ok=ok,
        http_status=call.http_status,
        latency_ms=call.latency_ms,
        level=call.level if ok else None,
        error=call.error,
        evidence={
            "kind": call.kind,
            "bodyPreview": call.body_preview,
            "missingSecret": call.missing_secret,
            "probedAt": now().isoformat(),
        },
    )
    session.add(probe)
    if ok:
        target.observed_level = call.level
    record(
        session,
        org_id=principal.org_id,
        actor_type=principal.actor_type,
        actor_id=actor_id,
        action="target.probe",
        resource_type="target",
        resource_id=target.id,
        after={"ok": ok, "httpStatus": call.http_status, "level": call.level, "kind": call.kind},
    )
    session.flush()
    return probe


def latest_probe(session: Session, target_id: str) -> TargetProbe | None:
    stmt = (
        select(TargetProbe)
        .where(TargetProbe.target_id == target_id)
        .order_by(TargetProbe.created_at.desc())
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()
