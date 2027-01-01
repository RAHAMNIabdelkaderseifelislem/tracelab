"""Prompt/config registry endpoints (v0.7.0, M10).

Prompts are names with immutable versioned bodies and movable aliases;
configurations are ``(kind, name)`` streams of payload versions. The
registry stores and versions — consumers interpret.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Response

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import (
    ConfigVersionCreate,
    PromptAliasSet,
    PromptCreate,
    PromptRenderRequest,
    PromptVersionCreate,
)
from tracelab_server.prompts import service

router = APIRouter()


# --- prompts ---------------------------------------------------------------


@router.post("/v1/prompts", status_code=201)
def create_prompt(payload: PromptCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = service.create_prompt(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=payload.name,
        description=payload.description,
    )
    return service.prompt_to_wire(row)


@router.get("/v1/prompts")
def list_prompts(session: DbSession, auth: Auth) -> dict[str, Any]:
    rows = service.list_prompts(session, org_id=auth.org_id, project_id=auth.project_id)
    return {"items": [service.prompt_to_wire(row) for row in rows]}


@router.get("/v1/prompts/{prompt_id}")
def get_prompt(prompt_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = service.get_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    return service.prompt_to_wire(row)


@router.delete("/v1/prompts/{prompt_id}", status_code=204)
def delete_prompt(prompt_id: str, session: DbSession, auth: Auth) -> Response:
    service.delete_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    return Response(status_code=204)


# --- prompt versions -------------------------------------------------------


@router.post("/v1/prompts/{prompt_id}/versions", status_code=201)
def add_prompt_version(
    prompt_id: str, payload: PromptVersionCreate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    prompt = service.get_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    row = service.add_version(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        prompt=prompt,
        body=payload.body,
        params=payload.params,
    )
    return service.version_to_wire(row)


@router.get("/v1/prompts/{prompt_id}/versions")
def list_prompt_versions(prompt_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    prompt = service.get_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    rows = service.list_versions(session, prompt=prompt)
    return {"items": [service.version_to_wire(row) for row in rows]}


@router.get("/v1/prompts/{prompt_id}/versions/{version}")
def get_prompt_version(
    prompt_id: str, version: int, session: DbSession, auth: Auth
) -> dict[str, Any]:
    row = service.get_version(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        prompt_id=prompt_id,
        version=version,
    )
    return service.version_to_wire(row)


# --- prompt aliases --------------------------------------------------------


@router.put("/v1/prompts/{prompt_id}/aliases/{alias}")
def set_prompt_alias(
    prompt_id: str,
    alias: str,
    payload: PromptAliasSet,
    session: DbSession,
    auth: Auth,
) -> dict[str, Any]:
    prompt = service.get_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    row, target = service.set_alias(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        prompt=prompt,
        alias=alias,
        version=payload.version,
    )
    return service.alias_to_wire(row, target)


@router.get("/v1/prompts/{prompt_id}/aliases/{alias}")
def resolve_prompt_alias(
    prompt_id: str, alias: str, session: DbSession, auth: Auth
) -> dict[str, Any]:
    prompt = service.get_prompt(
        session, org_id=auth.org_id, project_id=auth.project_id, prompt_id=prompt_id
    )
    _row, target = service.resolve_alias(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        prompt=prompt,
        alias=alias,
    )
    return {**service.version_to_wire(target), "alias": alias}


@router.post("/v1/prompts/{prompt_id}/render")
def render_prompt(
    prompt_id: str, payload: PromptRenderRequest, session: DbSession, auth: Auth
) -> dict[str, Any]:
    """Render a pinned prompt body with variables (v0.8.1, #38).

    A read-class POST (API_DESIGN §20): any authenticated role may render,
    which is why the role guard classifies it as ``viewer``.
    """
    return service.render_prompt(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        prompt_id=prompt_id,
        version=payload.version,
        alias=payload.alias,
        variables=payload.variables,
    )


# --- config versions -------------------------------------------------------
# `/latest` is registered before `/{config_id}` so "latest" is never
# mistaken for an id.


@router.get("/v1/configs/latest")
def latest_config_version(
    session: DbSession,
    auth: Auth,
    kind: str = Query(min_length=1),
    name: str = Query(min_length=1),
) -> dict[str, Any]:
    row = service.latest_config_version(
        session, org_id=auth.org_id, project_id=auth.project_id, kind=kind, name=name
    )
    return service.config_to_wire(row)


@router.post("/v1/configs", status_code=201)
def create_config_version(
    payload: ConfigVersionCreate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    row = service.create_config_version(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        kind=payload.kind,
        name=payload.name,
        payload=payload.payload,
    )
    return service.config_to_wire(row)


@router.get("/v1/configs")
def list_config_versions(
    session: DbSession,
    auth: Auth,
    kind: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    rows = service.list_config_versions(
        session, org_id=auth.org_id, project_id=auth.project_id, kind=kind, name=name
    )
    return {"items": [service.config_to_wire(row) for row in rows]}


@router.get("/v1/configs/{config_id}")
def get_config_version(config_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = service.get_config_version(
        session, org_id=auth.org_id, project_id=auth.project_id, config_id=config_id
    )
    return service.config_to_wire(row)
