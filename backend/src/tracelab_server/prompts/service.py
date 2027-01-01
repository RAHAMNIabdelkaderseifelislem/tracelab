"""Prompt/config registry service (v0.7.0, M10).

Prompts are names; bodies are immutable version rows; aliases are the
movable pointers clients resolve. Configuring the same way:
``(kind, name)`` streams of payload versions. Nothing here interprets a
body or a payload — consumers (judge, gate) decide what a version means;
the registry guarantees the bookkeeping: unique names per project,
monotone version numbers, atomic alias moves.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import conflict, not_found
from tracelab_server.db.models import ConfigVersion, Prompt, PromptAlias, PromptVersion


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


# --- wire shapes -----------------------------------------------------------


def prompt_to_wire(prompt: Prompt) -> dict[str, Any]:
    return {
        "id": prompt.id,
        "name": prompt.name,
        "description": prompt.description,
        "projectId": prompt.project_id,
        "createdAt": _iso(prompt.created_at),
    }


def version_to_wire(version: PromptVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "promptId": version.prompt_id,
        "version": version.version,
        "body": version.body,
        "params": version.params,
        "createdAt": _iso(version.created_at),
    }


def alias_to_wire(alias: PromptAlias, version: PromptVersion) -> dict[str, Any]:
    return {
        "id": alias.id,
        "promptId": alias.prompt_id,
        "alias": alias.alias,
        "version": version.version,
        "versionId": version.id,
        "updatedAt": _iso(alias.updated_at),
    }


def config_to_wire(config: ConfigVersion) -> dict[str, Any]:
    return {
        "id": config.id,
        "kind": config.kind,
        "name": config.name,
        "version": config.version,
        "payload": config.payload,
        "projectId": config.project_id,
        "createdAt": _iso(config.created_at),
    }


# --- prompts ---------------------------------------------------------------


def create_prompt(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    name: str,
    description: str | None = None,
) -> Prompt:
    existing = session.scalar(
        select(Prompt).where(Prompt.project_id == project_id, Prompt.name == name)
    )
    if existing is not None:
        raise conflict(f"prompt {name!r} already exists in this project")
    row = Prompt(
        id=new_id("prm"),
        org_id=org_id,
        project_id=project_id,
        name=name,
        description=description,
    )
    session.add(row)
    session.flush()
    return row


def list_prompts(session: Session, *, org_id: str, project_id: str) -> list[Prompt]:
    return list(
        session.scalars(
            select(Prompt)
            .where(Prompt.org_id == org_id, Prompt.project_id == project_id)
            .order_by(Prompt.created_at, Prompt.id)
        )
    )


def get_prompt(session: Session, *, org_id: str, project_id: str, prompt_id: str) -> Prompt:
    row = session.scalar(
        select(Prompt).where(
            Prompt.id == prompt_id,
            Prompt.org_id == org_id,
            Prompt.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("prompt not found")
    return row


def delete_prompt(session: Session, *, org_id: str, project_id: str, prompt_id: str) -> None:
    row = get_prompt(session, org_id=org_id, project_id=project_id, prompt_id=prompt_id)
    session.delete(row)
    session.flush()


# --- prompt versions -------------------------------------------------------


def _next_version(session: Session, model: Any, *where: Any) -> int:
    current = session.scalar(
        select(func.max(model.version)).where(*where)
    )
    return int(current or 0) + 1


def add_version(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    prompt: Prompt,
    body: str,
    params: dict[str, Any] | None = None,
) -> PromptVersion:
    row = PromptVersion(
        id=new_id("prmv"),
        org_id=org_id,
        project_id=project_id,
        prompt_id=prompt.id,
        version=_next_version(session, PromptVersion, PromptVersion.prompt_id == prompt.id),
        body=body,
        params=params or {},
    )
    session.add(row)
    session.flush()
    return row


def list_versions(session: Session, *, prompt: Prompt) -> list[PromptVersion]:
    return list(
        session.scalars(
            select(PromptVersion)
            .where(PromptVersion.prompt_id == prompt.id)
            .order_by(PromptVersion.version)
        )
    )


def get_version(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    prompt_id: str,
    version: int,
) -> PromptVersion:
    get_prompt(session, org_id=org_id, project_id=project_id, prompt_id=prompt_id)
    row = session.scalar(
        select(PromptVersion).where(
            PromptVersion.prompt_id == prompt_id,
            PromptVersion.version == version,
        )
    )
    if row is None:
        raise not_found(f"prompt version {version} not found")
    return row


# --- prompt aliases --------------------------------------------------------


def set_alias(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    prompt: Prompt,
    alias: str,
    version: int,
) -> tuple[PromptAlias, PromptVersion]:
    target = get_version(
        session, org_id=org_id, project_id=project_id, prompt_id=prompt.id, version=version
    )
    row = session.scalar(
        select(PromptAlias).where(PromptAlias.prompt_id == prompt.id, PromptAlias.alias == alias)
    )
    if row is None:
        row = PromptAlias(
            id=new_id("pal"),
            org_id=org_id,
            project_id=project_id,
            prompt_id=prompt.id,
            alias=alias,
            prompt_version_id=target.id,
        )
        session.add(row)
    else:
        row.prompt_version_id = target.id
    session.flush()
    return row, target


def resolve_alias(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    prompt: Prompt,
    alias: str,
) -> tuple[PromptAlias, PromptVersion]:
    row = session.scalar(
        select(PromptAlias).where(PromptAlias.prompt_id == prompt.id, PromptAlias.alias == alias)
    )
    if row is None:
        raise not_found(f"alias {alias!r} not found for this prompt")
    target = session.get(PromptVersion, row.prompt_version_id)
    if target is None:  # pragma: no cover - FK guarantees existence
        raise not_found(f"alias {alias!r} points at a missing version")
    return row, target


# --- config versions -------------------------------------------------------


def create_config_version(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    kind: str,
    name: str,
    payload: dict[str, Any],
) -> ConfigVersion:
    row = ConfigVersion(
        id=new_id("cfgv"),
        org_id=org_id,
        project_id=project_id,
        kind=kind,
        name=name,
        version=_next_version(
            session,
            ConfigVersion,
            ConfigVersion.project_id == project_id,
            ConfigVersion.kind == kind,
            ConfigVersion.name == name,
        ),
        payload=payload,
    )
    session.add(row)
    session.flush()
    return row


def list_config_versions(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    kind: str | None = None,
    name: str | None = None,
) -> list[ConfigVersion]:
    query = select(ConfigVersion).where(
        ConfigVersion.org_id == org_id, ConfigVersion.project_id == project_id
    )
    if kind is not None:
        query = query.where(ConfigVersion.kind == kind)
    if name is not None:
        query = query.where(ConfigVersion.name == name)
    return list(
        session.scalars(
            query.order_by(ConfigVersion.kind, ConfigVersion.name, ConfigVersion.version)
        )
    )


def get_config_version(
    session: Session, *, org_id: str, project_id: str, config_id: str
) -> ConfigVersion:
    row = session.scalar(
        select(ConfigVersion).where(
            ConfigVersion.id == config_id,
            ConfigVersion.org_id == org_id,
            ConfigVersion.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("config version not found")
    return row


def latest_config_version(
    session: Session, *, org_id: str, project_id: str, kind: str, name: str
) -> ConfigVersion:
    row = session.scalar(
        select(ConfigVersion)
        .where(
            ConfigVersion.project_id == project_id,
            ConfigVersion.kind == kind,
            ConfigVersion.name == name,
        )
        .order_by(ConfigVersion.version.desc())
        .limit(1)
    )
    if row is None:
        raise not_found(f"no config versions for kind={kind!r} name={name!r}")
    return row
