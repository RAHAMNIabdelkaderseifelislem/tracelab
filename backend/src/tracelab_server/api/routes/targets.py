"""Target endpoints: register, edit, read, probe.

Editing returns the new version number in the body and ``X-Tracelab-Target-Version``
so a client can tell an edit that changed the callable shape (a new version) from
one that only changed a description (no new version). Runs pin the version, so that
distinction is what makes an old run's report still true.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from tracelab_server import connectors
from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import (
    AdversarialAuthorize,
    ProbeRequest,
    TargetCreate,
    TargetUpdate,
)
from tracelab_server.core.errors import invalid_payload, not_found
from tracelab_server.db.models import TargetVersion
from tracelab_server.targets import service

router = APIRouter()


@router.get("/v1/connectors")
def list_connectors() -> dict[str, Any]:
    """What this server can actually call, for the wizard's first step."""
    return {"items": connectors.describe()}


@router.post("/v1/targets", status_code=201)
def create_target(payload: TargetCreate, session: DbSession, auth: Auth) -> JSONResponse:
    target, version = service.create(
        session,
        auth,
        name=payload.name,
        connector_kind=payload.connector_kind,
        config=payload.config,
        description=payload.description,
        environment=payload.environment,
        credential_id=payload.credential_id,
        rate_limit_per_minute=payload.rate_limit_per_minute,
        timeout_ms=payload.timeout_ms,
        budget_usd=payload.budget_usd,
        declared_components=[c.model_dump(by_alias=True) for c in payload.declared_components],
        declared_edges=[e.model_dump(by_alias=True) for e in payload.declared_edges],
    )
    body = service.to_wire(target, latest_digest=version.digest)
    body["version"] = version.version
    return JSONResponse(status_code=201, content=body, headers={"x-tracelab-target-version": "1"})


@router.get("/v1/targets")
def list_targets(
    session: DbSession,
    auth: Auth,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
) -> dict[str, Any]:
    auth.require_project(project_id)
    rows = service.list_for_project(session, project_id=auth.project_id)
    items = []
    for row in rows:
        latest = session.scalar(
            select(TargetVersion)
            .where(TargetVersion.target_id == row.id)
            .order_by(TargetVersion.version.desc())
            .limit(1)
        )
        items.append(service.to_wire(row, latest_digest=latest.digest if latest else None))
    return {"items": items}


@router.get("/v1/targets/{target_id}")
def get_target(
    target_id: str,
    session: DbSession,
    auth: Auth,
    version: Annotated[int | None, Query()] = None,
) -> dict[str, Any]:
    target = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, target_id=target_id
    )
    versions = list(
        session.scalars(
            select(TargetVersion)
            .where(TargetVersion.target_id == target.id)
            .order_by(TargetVersion.version)
        )
    )
    current = service.version_row(
        session, target_id=target.id, version=version or target.current_version
    )
    if current is None:
        raise not_found(f"No version {version} of target {target_id}")
    body = service.to_wire(target, latest_digest=current.digest)
    body["versions"] = [
        {
            # The row id is what a run pins, so it is part of the read: a client
            # must not have to guess it from a version number.
            "id": row.id,
            "version": row.version,
            "digest": row.digest,
            "createdAt": row.created_at.isoformat() if row.created_at else None,
        }
        for row in versions
    ]
    return body


@router.patch("/v1/targets/{target_id}")
def update_target(
    target_id: str, payload: TargetUpdate, session: DbSession, auth: Auth
) -> JSONResponse:
    target = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, target_id=target_id
    )
    fields = payload.model_fields_set
    updated, version = service.update(
        session,
        auth,
        target,
        name=payload.name if "name" in fields else None,
        description=payload.description if "description" in fields else None,
        environment=payload.environment if "environment" in fields else None,
        connector_kind=payload.connector_kind if "connector_kind" in fields else None,
        config=payload.config if "config" in fields else None,
        credential_id=payload.credential_id,
        credential_id_set="credential_id" in fields,
        rate_limit_per_minute=(
            payload.rate_limit_per_minute if "rate_limit_per_minute" in fields else None
        ),
        timeout_ms=payload.timeout_ms if "timeout_ms" in fields else None,
        budget_usd=payload.budget_usd if "budget_usd" in fields else None,
        declared_components=(
            [c.model_dump(by_alias=True) for c in payload.declared_components]
            if payload.declared_components is not None
            else None
        ),
        declared_edges=(
            [e.model_dump(by_alias=True) for e in payload.declared_edges]
            if payload.declared_edges is not None
            else None
        ),
    )
    body = service.to_wire(updated, latest_digest=version.digest if version else None)
    body["version"] = updated.current_version
    body["newVersionCreated"] = version is not None
    return JSONResponse(
        status_code=200,
        content=body,
        headers={"x-tracelab-target-version": str(updated.current_version)},
    )


@router.post("/v1/targets/{target_id}/authorize-adversarial")
def authorize_target_adversarial(
    target_id: str, payload: AdversarialAuthorize, session: DbSession, auth: Auth
) -> dict[str, Any]:
    """Record the ownership confirmation adversarial packs demand (ADR-0032).

    Admin-only per the RBAC matrix. ``confirm`` must be true: this is the
    operator stating "we own this target or are authorised to test it", and
    the statement (with the confirmer's identity) is stored on the target.
    """
    if not payload.confirm:
        raise invalid_payload(
            [{"path": "confirm", "message": "Must be true to confirm authorisation"}]
        )
    target = service.authorize_adversarial(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        target_id=target_id,
        actor_id=auth.actor_id,
    )
    return service.to_wire(target)


@router.post("/v1/targets/{target_id}/probe")
def probe_target(
    target_id: str, payload: ProbeRequest, session: DbSession, auth: Auth
) -> dict[str, Any]:
    target = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, target_id=target_id
    )
    result = service.probe(session, auth, target, probe_input=payload.input)
    return result.to_wire()
