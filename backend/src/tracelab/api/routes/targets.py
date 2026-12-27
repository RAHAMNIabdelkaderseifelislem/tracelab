"""Target registry endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from tracelab.api.deps import CurrentPrincipal, CurrentProject, DbSession
from tracelab.api.schemas import TargetCreate, TargetProbeResponse, TargetRead
from tracelab.api.serialize import target_read
from tracelab.core.levels import describe
from tracelab.targets.service import (
    TargetInput,
    create_target,
    get_target,
    latest_probe,
    list_targets,
    probe_target,
)

router = APIRouter(prefix="/v1/targets", tags=["targets"])


@router.post("", response_model=TargetRead, status_code=status.HTTP_201_CREATED)
def register_target(
    payload: TargetCreate,
    response: Response,
    session: DbSession,
    principal: CurrentPrincipal,
    project: CurrentProject,
) -> dict[str, object]:
    principal.require("write")
    target = create_target(
        session,
        principal,
        project.id,
        TargetInput(
            name=payload.name,
            endpoint_url=payload.endpoint_url,
            method=payload.method,
            auth_mode=payload.auth_mode,
            auth_header=payload.auth_header,
            secret_ref=payload.secret_ref,
            architecture=payload.architecture,
            response_config=payload.response_config,
            declared_level=payload.declared_level,
        ),
        actor_id=principal.key_id,
    )
    response.headers["X-Tracelab-Note"] = (
        "Observed level is unknown until you POST /v1/targets/{id}/probe; "
        "declared level is never trusted on its own."
    )
    return target_read(target)


@router.get("", response_model=list[TargetRead])
def get_targets(
    session: DbSession, principal: CurrentPrincipal, project: CurrentProject
) -> list[dict[str, object]]:
    principal.require("read")
    return [
        target_read(target, latest_probe(session, target.id))
        for target in list_targets(session, principal, project.id)
    ]


@router.get("/{target_id}", response_model=TargetRead)
def get_one_target(
    target_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> dict[str, object]:
    principal.require("read")
    target = get_target(session, principal, target_id)
    return target_read(target, latest_probe(session, target.id))


@router.post(
    "/{target_id}/probe", response_model=TargetProbeResponse, status_code=status.HTTP_200_OK
)
def probe(
    target_id: str,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> dict[str, object]:
    principal.require("write")
    target = get_target(session, principal, target_id)
    settings = request.app.state.settings
    record = probe_target(
        session,
        principal,
        target,
        timeout_seconds=min(10.0, settings.target_timeout_seconds),
        actor_id=principal.key_id,
    )
    session.commit()
    body = target_read(target, record)
    body["levelMeaning"] = describe(record.level) if record.level else None
    return body
