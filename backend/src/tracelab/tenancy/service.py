"""Tenancy services: bootstrap, credential issuing and authentication.

Single-user local mode in this release: one organization, one workspace, one
project, one API key. Multi-user RBAC lands in v0.4 (ROADMAP.md); the tables
already carry the shape so it is additive rather than a migration of everything.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab.core.errors import ApiError
from tracelab.core.ids import new_id
from tracelab.tenancy.models import ApiKey, BootstrapState, Organization, Project, Workspace

KEY_PREFIX = "tl_live"
_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


@dataclass(frozen=True)
class Principal:
    """The resolved caller. `org_id` always comes from here, never from a body."""

    org_id: str
    workspace_id: str | None
    project_id: str | None
    key_id: str
    scopes: tuple[str, ...]
    actor_type: str = "api_key"

    def require(self, scope: str) -> None:
        if scope in self.scopes or "admin" in self.scopes:
            return
        raise ApiError("forbidden", f"this key does not carry the {scope!r} scope")


def hash_key(plain: str) -> bytes:
    """SHA-256 of a 256-bit random secret (ADR-0010). No salt, by design."""
    return hashlib.sha256(plain.encode("utf-8")).digest()


def make_key() -> tuple[str, str, bytes]:
    """Return (plaintext, prefix, hash). The plaintext is shown exactly once."""
    secret = "".join(secrets.choice(_ALPHABET) for _ in range(43))
    plain = f"{KEY_PREFIX}_{secrets.token_hex(4)}.{secret}"
    prefix = plain[:16]
    return plain, prefix, hash_key(plain)


def create_api_key(
    session: Session,
    org_id: str,
    name: str,
    *,
    workspace_id: str | None = None,
    project_id: str | None = None,
    scopes: tuple[str, ...] = ("read", "write"),
) -> tuple[ApiKey, str]:
    plain, prefix, digest = make_key()
    key = ApiKey(
        id=new_id("key"),
        org_id=org_id,
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        prefix=prefix,
        key_hash=digest,
        scopes=list(scopes),
    )
    session.add(key)
    session.flush()
    return key, plain


def authenticate(session: Session, plain: str) -> Principal:
    if not plain:
        raise ApiError("unauthorized")
    row = session.execute(
        select(ApiKey).where(ApiKey.key_hash == hash_key(plain), ApiKey.revoked_at.is_(None))
    ).scalar_one_or_none()
    if row is None:
        raise ApiError("unauthorized")
    return Principal(
        org_id=row.org_id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        key_id=row.id,
        scopes=tuple(row.scopes),
    )


def bootstrap(
    session: Session, api_key_plain: str | None = None, *, slug: str = "tracelab"
) -> dict[str, object]:
    """Create the local org/workspace/project on first boot. Idempotent.

    When `api_key_plain` is given, that exact key is provisioned instead of a
    generated one (used by tests and by `docker compose` with a pinned key).
    """
    state = session.get(BootstrapState, 1)
    if state is not None:
        project = session.get(Project, state.project_id)
        return {
            "created": False,
            "orgId": state.org_id,
            "projectId": state.project_id,
            "projectSlug": project.slug if project else None,
            "apiKey": None,
            "apiKeyPrefix": None,
        }

    org = Organization(id=new_id("org"), slug=slug, name="TraceLab")
    session.add(org)
    session.flush()

    workspace = Workspace(
        id=new_id("wsp"), org_id=org.id, slug="default", name="Default", is_default=True
    )
    session.add(workspace)
    session.flush()

    project = Project(
        id=new_id("prj"),
        org_id=org.id,
        workspace_id=workspace.id,
        slug="default",
        name="Default project",
    )
    session.add(project)
    session.flush()

    if api_key_plain:
        key = ApiKey(
            id=new_id("key"),
            org_id=org.id,
            workspace_id=workspace.id,
            project_id=project.id,
            name="bootstrap",
            prefix=api_key_plain[:16],
            key_hash=hash_key(api_key_plain),
            scopes=["read", "write", "admin"],
        )
        session.add(key)
        session.flush()
        plaintext: str | None = None
    else:
        # Generated here, so this is the only moment the plaintext can be shown.
        key, plaintext = create_api_key(
            session,
            org.id,
            "bootstrap",
            workspace_id=workspace.id,
            project_id=project.id,
            scopes=("read", "write", "admin"),
        )

    session.add(BootstrapState(id=1, org_id=org.id, project_id=project.id))
    session.flush()
    return {
        "created": True,
        "orgId": org.id,
        "projectId": project.id,
        "projectSlug": project.slug,
        "apiKey": plaintext,
        "apiKeyPrefix": key.prefix,
    }


def resolve_project(session: Session, principal: Principal, project_id: str | None) -> Project:
    """Resolve the project a request acts on, honouring the key's scope."""
    wanted = project_id or principal.project_id
    if wanted is None:
        stmt = select(Project).where(Project.org_id == principal.org_id).order_by(Project.id)
        project = session.execute(stmt).scalars().first()
        if project is None:
            raise ApiError("not_found", "no project exists in this organization")
        return project
    project = session.get(Project, wanted)
    if project is None or project.org_id != principal.org_id:
        # Cross-tenant reads must not reveal existence.
        raise ApiError("not_found", f"project {wanted!r} was not found")
    if principal.project_id is not None and principal.project_id != project.id:
        raise ApiError("project_mismatch")
    return project
