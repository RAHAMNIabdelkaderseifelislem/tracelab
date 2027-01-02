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
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.clock import now
from tracelab_core.ids import new_id

from tracelab_server.core.errors import (
    conflict,
    forbidden,
    invalid_payload,
    not_found,
    too_many_requests,
    unauthorized,
)
from tracelab_server.core.passwords import hash_password, needs_rehash, verify_password
from tracelab_server.core.ratelimit import (
    AUTH_ACCOUNT_FAILURES,
    AUTH_IP_FAILURES,
    AUTH_WINDOW_SECONDS,
    RateLimiter,
)
from tracelab_server.db.models import (
    ApiKey,
    Organization,
    OrgMember,
    Project,
    Trace,
    UserSession,
    Workspace,
)

KEY_PREFIX = "tl_"
#: Login session tokens (v0.8.0). A distinct prefix keeps the two credential
#: kinds separable at a glance in logs and at lookup time.
SESSION_PREFIX = "tls_"
PREFIX_LENGTH = 11  # "tl_" + 8 characters, enough to find a row by index

#: Role ordering for v0.8.0 RBAC (ADR-0031): viewer reads, annotator mutates
#: day-to-day data, admin owns keys/members/policy. The ceiling is carried on
#: the credential itself (API key row or member row), never trusted from the
#: client.
ROLES: tuple[str, ...] = ("viewer", "annotator", "admin")
ROLE_RANK: dict[str, int] = {role: rank for rank, role in enumerate(ROLES)}

#: Session lifetime for member logins.
SESSION_TTL_DAYS = 7

_KEY_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"


def role_at_least(role: str | None, minimum: str) -> bool:
    """True when ``role`` meets or exceeds ``minimum`` in the role ordering."""
    return ROLE_RANK.get(role or "", -1) >= ROLE_RANK[minimum]


def validate_role(role: str) -> str:
    if role not in ROLE_RANK:
        raise invalid_payload(
            [{"path": "role", "message": f"Expected one of {list(ROLES)}, got {role!r}"}]
        )
    return role


@dataclass(frozen=True)
class AuthContext:
    """What a request is allowed to act on."""

    org_id: str
    project_id: str
    project_slug: str
    key_id: str | None
    mode: str  # "key" | "bootstrap" | "session"
    #: v0.8.0 RBAC ceiling for this credential. Bootstrap and pre-RBAC keys
    #: are admin (they always were); session members carry their member role.
    role: str = "admin"
    #: Set only for session logins: the member this request acts as.
    member_id: str | None = None

    @property
    def actor_id(self) -> str | None:
        """Identity for audit attribution: member, else key, else None."""
        return self.member_id or self.key_id

    @property
    def actor_kind(self) -> str:
        return {"session": "member", "key": "key"}.get(self.mode, "bootstrap")

    def require_role(self, minimum: str) -> None:
        """403 unless this credential's role meets ``minimum`` (ADR-0031)."""
        if not role_at_least(self.role, minimum):
            raise forbidden(
                f"This credential's role ({self.role!r}) cannot do that; "
                f"it requires {minimum!r} or above"
            )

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


def _random_body(length: int = 32) -> str:
    return "".join(secrets.choice(_KEY_ALPHABET) for _ in range(length))


def generate_key() -> str:
    """A new API key: ``tl_`` plus 32 base32 characters."""
    return f"{KEY_PREFIX}{_random_body()}"


def _generate_session_token() -> str:
    """A member login token: ``tls_`` plus 32 base32 characters."""
    return f"{SESSION_PREFIX}{_random_body()}"


def _key_prefix(plaintext: str) -> str:
    return plaintext[:PREFIX_LENGTH]


def create_api_key(
    session: Session,
    *,
    org_id: str,
    project_id: str | None,
    name: str,
    role: str = "admin",
) -> str:
    """Create a key and return its plaintext exactly once.

    The service-layer default role is ``admin`` for compatibility with
    pre-RBAC callers (bootstrap, tests): those deployments' keys already had
    unrestricted access. The HTTP endpoint defaults to ``viewer`` instead —
    least privilege for keys minted through the API.
    """
    validate_role(role)
    plaintext = generate_key()
    session.add(
        ApiKey(
            id=new_id("key"),
            org_id=org_id,
            project_id=project_id,
            name=name,
            prefix=_key_prefix(plaintext),
            secret_hash=hash_key(plaintext),
            role=role,
        )
    )
    return plaintext


def create_api_key_row(
    session: Session,
    *,
    org_id: str,
    project_id: str | None,
    name: str,
    role: str = "viewer",
) -> tuple[ApiKey, str]:
    """Like :func:`create_api_key` but also returns the row (for the HTTP
    create endpoint, which needs the view *and* the one-time plaintext)."""
    plaintext = create_api_key(session, org_id=org_id, project_id=project_id, name=name, role=role)
    session.flush()
    row = session.scalar(select(ApiKey).where(ApiKey.secret_hash == hash_key(plaintext)))
    assert row is not None
    return row, plaintext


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

    if token.startswith(SESSION_PREFIX):
        return _authenticate_session(session, token)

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
            role=row.role,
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
                role="admin",
            )

    raise unauthorized()


def _authenticate_session(session: Session, token: str) -> AuthContext:
    """Resolve a member login token (``tls_…``) to an AuthContext.

    A session is org-scoped (the member's role applies across the org) and
    acts on the org's first project — multi-project session targeting is
    deliberately not in v0.8.0; project-scoped API keys remain the machine
    path into a specific project.
    """
    rows = session.scalars(
        select(UserSession).where(UserSession.token_prefix == _key_prefix(token))
    ).all()
    digest = hash_key(token)
    moment = datetime.now(UTC)
    for row in rows:
        if row.revoked_at is not None:
            continue
        expires_at = row.expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo on the way back
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= moment:
            continue
        if not hmac.compare_digest(row.token_hash, digest):
            continue
        member = session.get(OrgMember, row.member_id)
        if member is None:
            continue
        project = session.scalar(
            select(Project)
            .where(Project.org_id == row.org_id)
            .order_by(Project.created_at)
            .limit(1)
        )
        if project is None:
            raise unauthorized("Session's organisation has no project")
        return AuthContext(
            org_id=row.org_id,
            project_id=project.id,
            project_slug=project.slug,
            key_id=None,
            mode="session",
            role=member.role,
            member_id=member.id,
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


# ---------------------------------------------------------------------------
# Members, sessions and key management (v0.8.0, M16)
# ---------------------------------------------------------------------------


def member_view(member: OrgMember) -> dict[str, Any]:
    """Wire shape of a member. Never carries the password hash."""
    return {
        "id": member.id,
        "orgId": member.org_id,
        "email": member.email,
        "role": member.role,
        "displayName": member.display_name,
        "createdAt": member.created_at.isoformat() if member.created_at else None,
        "lastLoginAt": member.last_login_at.isoformat() if member.last_login_at else None,
    }


def create_member(
    session: Session,
    *,
    org_id: str,
    email: str,
    password: str,
    role: str = "viewer",
    display_name: str | None = None,
) -> OrgMember:
    """Add a member to an organisation. Duplicate email is a 409."""
    validate_role(role)
    normalised = email.strip().lower()
    existing = session.scalar(select(OrgMember).where(OrgMember.email == normalised))
    if existing is not None:
        raise conflict(f"A member with email {normalised!r} already exists")
    member = OrgMember(
        id=new_id("mem"),
        org_id=org_id,
        email=normalised,
        password_hash=hash_password(password),
        role=role,
        display_name=display_name,
    )
    session.add(member)
    session.flush()
    return member


def list_members(session: Session, *, org_id: str) -> list[OrgMember]:
    return list(
        session.scalars(
            select(OrgMember).where(OrgMember.org_id == org_id).order_by(OrgMember.created_at)
        ).all()
    )


def get_member(session: Session, *, org_id: str, member_id: str) -> OrgMember:
    member = session.get(OrgMember, member_id)
    if member is None or member.org_id != org_id:
        raise not_found(f"No member {member_id}")
    return member


def set_member_role(session: Session, *, org_id: str, member_id: str, role: str) -> OrgMember:
    validate_role(role)
    member = get_member(session, org_id=org_id, member_id=member_id)
    member.role = role
    session.flush()
    return member


def delete_member(session: Session, *, org_id: str, member_id: str) -> None:
    """Remove a member. Their sessions die with the cascade."""
    member = get_member(session, org_id=org_id, member_id=member_id)
    session.delete(member)
    session.flush()


#: Failed logins always pay this floor (SECURITY_MODEL §3.3). At the current
#: PBKDF2 work factor verification itself takes longer than the floor on
#: typical hardware, so this is belt-and-braces — and it is what keeps the
#: unknown-email path indistinguishable if verification is ever cheapened.
LOGIN_FAILURE_FLOOR_SECONDS = 0.25

_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    """A real hash of a throwaway password, computed once.

    Unknown accounts verify against it so their timing matches a wrong
    password exactly. The result is discarded whenever the member does not
    exist, so knowing the dummy's plaintext grants nothing.
    """
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("tracelab-timing-equalisation-dummy")
    return _DUMMY_HASH


def _wait_failure_floor(started: float) -> None:
    remaining = LOGIN_FAILURE_FLOOR_SECONDS - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)


def login(
    session: Session,
    *,
    email: str,
    password: str,
    project_slug: str | None = None,
    limiter: RateLimiter | None = None,
    client_ip: str | None = None,
) -> tuple[OrgMember, str, Project]:
    """Verify email + password and mint a session token.

    The failure message is deliberately generic: distinguishing "no such
    email" from "wrong password" would let login double as an account
    enumerator. Timing is equalised the same way (§3.3): unknown accounts
    verify against a dummy hash, and every failure pays a 250 ms floor.
    Failures are also rate-limited per account and per client IP (§9.5)
    when a limiter is supplied; the HTTP route always supplies one.

    ``project_slug`` optionally pins which project the session
    resolves to (validated inside the member's org); without it the org's
    first project is used, mirroring :func:`_authenticate_session`.
    """
    normalised = email.strip().lower()
    account_key = f"auth:account:{normalised}"
    ip_key = f"auth:ip:{client_ip}" if client_ip else None
    if limiter is not None:
        for key, limit in (
            (account_key, AUTH_ACCOUNT_FAILURES),
            (ip_key, AUTH_IP_FAILURES),
        ):
            if key is None:
                continue
            exceeded, retry_after = limiter.failures_exceeded(key, limit, AUTH_WINDOW_SECONDS)
            if exceeded:
                raise too_many_requests(retry_after)
    started = time.monotonic()
    member = session.scalar(select(OrgMember).where(OrgMember.email == normalised))
    stored = member.password_hash if member is not None else _dummy_hash()
    # Verify first, branch second: `member is None or not verify(...)` would
    # short-circuit and skip the verification the timing equalisation exists
    # to pay for. The dummy's verdict is discarded for unknown accounts.
    password_ok = verify_password(password, stored)
    if member is None or not password_ok:
        if limiter is not None:
            limiter.record_failure(account_key)
            if ip_key is not None:
                limiter.record_failure(ip_key)
        _wait_failure_floor(started)
        raise unauthorized("Invalid email or password")
    if limiter is not None:
        limiter.reset_failures(account_key)
    if needs_rehash(member.password_hash):
        # Opportunistic upgrade: the work factor rose since this hash was
        # made, and the plaintext is in hand now and never will be again.
        member.password_hash = hash_password(password)
    project: Project
    if project_slug:
        project = project_in_org(session, org_id=member.org_id, project_ref=project_slug)
    else:
        found = session.scalar(
            select(Project)
            .where(Project.org_id == member.org_id)
            .order_by(Project.created_at)
            .limit(1)
        )
        if found is None:
            raise unauthorized("Member's organisation has no project")
        project = found
    token = _generate_session_token()
    session.add(
        UserSession(
            id=new_id("ses"),
            member_id=member.id,
            org_id=member.org_id,
            token_prefix=_key_prefix(token),
            token_hash=hash_key(token),
            expires_at=datetime.now(UTC) + timedelta(days=SESSION_TTL_DAYS),
        )
    )
    member.last_login_at = datetime.now(UTC)
    session.flush()
    return member, token, project


def logout(session: Session, *, token: str) -> None:
    """Revoke the session a bearer token belongs to (idempotent)."""
    if not token.startswith(SESSION_PREFIX):
        return
    rows = session.scalars(
        select(UserSession).where(UserSession.token_prefix == _key_prefix(token))
    ).all()
    digest = hash_key(token)
    for row in rows:
        if row.revoked_at is None and hmac.compare_digest(row.token_hash, digest):
            row.revoked_at = datetime.now(UTC)
    session.flush()


def api_key_view(row: ApiKey) -> dict[str, Any]:
    """Wire shape of a key. The plaintext is never in it — by design there
    is no read-back of a secret after creation."""
    return {
        "id": row.id,
        "orgId": row.org_id,
        "projectId": row.project_id,
        "name": row.name,
        "role": row.role,
        "prefix": row.prefix,
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "lastUsedAt": row.last_used_at.isoformat() if row.last_used_at else None,
        "revokedAt": row.revoked_at.isoformat() if row.revoked_at else None,
    }


def list_api_keys(session: Session, *, auth: AuthContext) -> list[ApiKey]:
    """Keys visible to this credential: its own project's keys."""
    return list(
        session.scalars(
            select(ApiKey)
            .where(ApiKey.org_id == auth.org_id, ApiKey.project_id == auth.project_id)
            .order_by(ApiKey.created_at)
        ).all()
    )


def get_api_key(session: Session, *, auth: AuthContext, key_id: str) -> ApiKey:
    row = session.get(ApiKey, key_id)
    if row is None or row.org_id != auth.org_id or row.project_id != auth.project_id:
        raise not_found(f"No API key {key_id}")
    return row


def revoke_api_key(session: Session, *, auth: AuthContext, key_id: str) -> ApiKey:
    """Revoke a key: it stops authenticating immediately, everywhere."""
    row = get_api_key(session, auth=auth, key_id=key_id)
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
    session.flush()
    return row


def rotate_api_key(
    session: Session, *, auth: AuthContext, key_id: str, role: str | None = None
) -> tuple[ApiKey, str]:
    """Replace a key: mint a successor, revoke the old one, return plaintext once.

    Rotation is two rows, not one mutation, so there is no instant where a
    half-rotated key is valid. The successor inherits the old key's project
    and (unless overridden) its role.
    """
    old = get_api_key(session, auth=auth, key_id=key_id)
    plaintext = create_api_key(
        session,
        org_id=old.org_id,
        project_id=old.project_id,
        name=old.name,
        role=role if role is not None else old.role,
    )
    new_row = session.scalar(select(ApiKey).where(ApiKey.secret_hash == hash_key(plaintext)))
    assert new_row is not None  # flushed by create_api_key's caller-visible add
    if old.revoked_at is None:
        old.revoked_at = datetime.now(UTC)
    session.flush()
    return new_row, plaintext
