"""Tenancy and authentication.

An API key is presented as ``tl_<secret>``; the database stores only a SHA-256
digest and an 11-character prefix. Lookup is by prefix (indexed), comparison is
constant time, and the *project* the key is scoped to is the project every
request operates on — a payload can name a different project only to be told so,
never to succeed.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.clock import now
from tracelab_core.ids import new_id

from tracelab_server.core.errors import forbidden, not_found, unauthorized
from tracelab_server.db.models import ApiKey, Organization, Project, Trace, Workspace

KEY_PREFIX = "tl_"
PREFIX_LENGTH = 11  # "tl_" + 8 characters, enough to find a row by index


@dataclass(frozen=True)
class AuthContext:
    """What a request is allowed to act on."""

    org_id: str
    project_id: str
    project_slug: str
    key_id: str | None
    mode: str  # "key" | "bootstrap"

    def require_project(self, requested: str | None) -> str:
        """Validate a payload/query ``projectId`` against the key's project.

        Clients written against the TypeScript API send ``projectId`` in the body
        (and sometimes the query string). Accepting a *different* project would
        be a tenancy hole, so a mismatch is a 403 that names the reason.
        """
        if requested is None or requested == "" or requested == self.project_id:
            return self.project_id
        if requested == self.project_slug:
            return self.project_id
        raise forbidden(
            f"API key is scoped to project {self.project_slug!r}; request named {requested!r}"
        )


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def generate_key() -> str:
    """A new API key: ``tl_`` plus 32 base32 characters."""
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    body = "".join(secrets.choice(alphabet) for _ in range(32))
    return f"{KEY_PREFIX}{body}"


def _key_prefix(plaintext: str) -> str:
    return plaintext[:PREFIX_LENGTH]


def create_api_key(session: Session, *, org_id: str, project_id: str | None, name: str) -> str:
    """Create a key and return its plaintext exactly once."""
    plaintext = generate_key()
    session.add(
        ApiKey(
            id=new_id("key"),
            org_id=org_id,
            project_id=project_id,
            name=name,
            prefix=_key_prefix(plaintext),
            secret_hash=hash_key(plaintext),
        )
    )
    return plaintext


def ensure_tenancy(
    session: Session,
    *,
    org_slug: str = "local",
    workspace_slug: str = "default",
    project_slug: str = "default",
) -> tuple[Organization, Workspace, Project]:
    """Idempotently provision organisation -> workspace -> project.

    Split out from :func:`bootstrap` because the two callers want different
    things: ``tracelab-db bootstrap`` mints a key for a human, while a
    one-command start (``docker compose up``, ``scripts/dev.sh``) only needs the
    tenancy rows to exist so ``TRACELAB_BOOTSTRAP_API_KEY`` resolves to a
    project. Neither may create a second organisation on a re-run.
    """
    org = session.scalar(select(Organization).where(Organization.slug == org_slug))
    if org is None:
        org = Organization(id=new_id("org"), slug=org_slug, name=org_slug.replace("-", " ").title())
        session.add(org)
        session.flush()

    workspace = session.scalar(
        select(Workspace).where(Workspace.org_id == org.id, Workspace.slug == workspace_slug)
    )
    if workspace is None:
        workspace = Workspace(
            id=new_id("wsp"), org_id=org.id, slug=workspace_slug, name=workspace_slug.title()
        )
        session.add(workspace)
        session.flush()

    project = session.scalar(
        select(Project).where(Project.workspace_id == workspace.id, Project.slug == project_slug)
    )
    if project is None:
        project = Project(
            id=new_id("prj"),
            org_id=org.id,
            workspace_id=workspace.id,
            slug=project_slug,
            name=project_slug.title(),
        )
        session.add(project)
        session.flush()

    return org, workspace, project


def bootstrap(
    session: Session,
    *,
    org_slug: str = "local",
    workspace_slug: str = "default",
    project_slug: str = "default",
    key_name: str = "bootstrap",
) -> dict[str, str]:
    """Provision the tenancy and issue one API key (printed once by the CLI)."""
    org, workspace, project = ensure_tenancy(
        session, org_slug=org_slug, workspace_slug=workspace_slug, project_slug=project_slug
    )
    plaintext = create_api_key(session, org_id=org.id, project_id=project.id, name=key_name)
    session.flush()
    return {
        "org_id": org.id,
        "workspace_id": workspace.id,
        "project_id": project.id,
        "project_slug": project.slug,
        "api_key": plaintext,
    }


#: Authenticating a request used to write `last_used_at` on every single call,
#: which turned every read into a write and made the API and the worker fight
#: over SQLite's one write lock (`database is locked`, a 500 on ingest while a
#: worker poll was in flight). A coarse timestamp is all this field is good for,
#: so it is refreshed at most once a minute - and a failure to refresh it never
#: fails the request, because a bookkeeping write must not decide whether a
#: customer's trace is accepted.
LAST_USED_REFRESH_SECONDS = 60


def _stamp_last_used(row: ApiKey) -> None:
    current = row.last_used_at
    moment = now()
    if current is not None:
        if current.tzinfo is None:
            # SQLite hands back naive datetimes; Postgres hands back aware ones.
            current = current.replace(tzinfo=UTC)
        age = (moment - current).total_seconds()
        if 0 <= age < LAST_USED_REFRESH_SECONDS:
            return
    row.last_used_at = moment


def authenticate(
    session: Session, token: str | None, *, bootstrap_key: str | None = None
) -> AuthContext:
    """Resolve a bearer token to an :class:`AuthContext`.

    Order matters: a real key always wins, so setting ``TRACELAB_BOOTSTRAP_API_KEY``
    cannot silently keep a stale credential alive. When no ``api_keys`` row
    exists at all, the bootstrap key admits the request and is attributed to the
    first project, which is what makes ``docker compose up`` usable in one step.
    """
    if not token:
        raise unauthorized()

    rows = session.scalars(select(ApiKey).where(ApiKey.prefix == _key_prefix(token))).all()
    digest = hash_key(token)
    for row in rows:
        if row.revoked_at is not None:
            continue
        if not hmac.compare_digest(row.secret_hash, digest):
            continue
        project = session.get(Project, row.project_id) if row.project_id else None
        if project is None:
            project = session.scalar(select(Project).order_by(Project.created_at).limit(1))
        if project is None:
            raise unauthorized("API key has no project")
        _stamp_last_used(row)
        return AuthContext(
            org_id=row.org_id,
            project_id=project.id,
            project_slug=project.slug,
            key_id=row.id,
            mode="key",
        )

    if bootstrap_key and hmac.compare_digest(bootstrap_key, token):
        project = session.scalar(select(Project).order_by(Project.created_at).limit(1))
        if project is not None:
            return AuthContext(
                org_id=project.org_id,
                project_id=project.id,
                project_slug=project.slug,
                key_id=None,
                mode="bootstrap",
            )

    raise unauthorized()


def project_in_org(session: Session, *, org_id: str, project_ref: str) -> Project:
    """Resolve a project id **or** slug inside one organisation.

    Raises ``404`` when the reference resolves to nothing in this organisation,
    which is the same answer the trace endpoints give: a tenant must not be able
    to tell "does not exist" from "exists, but not for you".
    """
    project = session.get(Project, project_ref)
    if project is None or project.org_id != org_id:
        project = session.scalar(
            select(Project).where(Project.slug == project_ref, Project.org_id == org_id)
        )
    if project is None or project.org_id != org_id:
        raise not_found(f"No project {project_ref}")
    return project


def trace_in_org(session: Session, *, org_id: str, trace_id: str) -> Trace:
    """Resolve a trace that belongs to this organisation, or raise ``404``.

    Job payloads name records; without this check an authenticated tenant could
    point a background job at another tenant's trace and have the *worker* write
    to it. Reads already scoped by project; this closes the same hole on the
    write path.
    """
    trace = session.get(Trace, trace_id)
    if trace is None:
        raise not_found(f"No trace {trace_id}")
    project = session.get(Project, trace.project_id)
    if project is None or project.org_id != org_id:
        raise not_found(f"No trace {trace_id}")
    return trace


def bootstrap_key_from_env() -> str | None:
    value = os.environ.get("TRACELAB_BOOTSTRAP_API_KEY")
    return value or None
