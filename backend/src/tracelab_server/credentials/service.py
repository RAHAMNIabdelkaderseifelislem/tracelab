"""Credential storage and resolution.

Two kinds, one interface:

``encrypted``
    The secret is sealed with AES-256-GCM (see :mod:`tracelab_server.core.crypto`)
    and bound to its own row. This is what most deployments use, because the
    operator sets one key in the environment and never touches the database.

``env_ref``
    The row stores only the *name* of an environment variable that the operator
    sets in their own deployment. Nothing secret is in the database at all, which
    is what a reviewer who does not want secrets in a database asks for.

Either way the plaintext exists only inside a connector call. ``resolve`` is
called at the moment of the request, and nothing caches it.

**The env-ref denylist is a security control, not tidiness.** ``env_ref`` means
"send the value of this variable to my endpoint". Without a denylist a tenant with
an API key could name ``TRACELAB_SECRET_KEY``, point a target at their own server,
and receive this deployment's master key — turning a convenience feature into an
exfiltration primitive. Platform and cloud-provider variables are therefore
refused by prefix, and the refusal names the rule rather than the value.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.config import get_settings
from tracelab_server.core import crypto
from tracelab_server.core.errors import ApiError, invalid_payload
from tracelab_server.db.models import Credential
from tracelab_server.tenancy.service import AuthContext

ENV_VAR_PATTERN: Final = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")

#: Variables a tenant may never point a target at. See the module docstring: the
#: failure mode is this deployment's own secrets being delivered to someone else.
DENIED_ENV_PREFIXES: Final = (
    "TRACELAB_",
    "AWS_",
    "AZURE_",
    "GOOGLE_",
    "GCP_",
    "OPENAI_",
    "ANTHROPIC_",
    "DATABASE_",
    "POSTGRES",
    "PG",
    "MYSQL",
    "MSSQL",
    "REDIS",
    "SMTP_",
    "SSH_",
    "DOCKER_",
    "GITHUB_",
    "GITLAB_",
    "KUBE",
    "VERCEL_",
    "SUPABASE_",
)


class CredentialError(Exception):
    """A credential could not be resolved.

    ``reason`` is a stable class the run engine records on the case
    (``env_var_unset``, ``undecryptable``, ``revoked``, ``not_configured``);
    ``message`` is safe to store — it names a variable, never a value.
    """

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class CredentialView:
    """What the API returns. There is no field here that can hold a secret."""

    id: str
    name: str
    kind: str
    env_var: str | None
    fingerprint: str
    last_used_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None

    def to_wire(self) -> dict[str, Any]:
        def iso(value: datetime | None) -> str | None:
            return value.astimezone(UTC).isoformat() if value else None

        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "envVar": self.env_var,
            "fingerprint": self.fingerprint,
            "lastUsedAt": iso(self.last_used_at),
            "createdAt": iso(self.created_at),
            "revokedAt": iso(self.revoked_at),
        }


def view(row: Credential) -> CredentialView:
    return CredentialView(
        id=row.id,
        name=row.name,
        kind=row.kind,
        env_var=row.env_var,
        fingerprint=row.fingerprint,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
        revoked_at=row.revoked_at,
    )


def _check_env_var(name: str) -> str:
    if not ENV_VAR_PATTERN.match(name):
        raise invalid_payload(
            [{"path": "envVar", "message": "Expected an upper-case environment variable name"}]
        )
    for prefix in DENIED_ENV_PREFIXES:
        if name.startswith(prefix):
            raise invalid_payload(
                [
                    {
                        "path": "envVar",
                        "message": (
                            f"{prefix}* variables belong to the platform or a provider and "
                            "cannot be referenced by a target"
                        ),
                    }
                ]
            )
    return name


def create(
    session: Session,
    auth: AuthContext,
    *,
    name: str,
    kind: str,
    value: str | None = None,
    env_var: str | None = None,
) -> Credential:
    """Store a credential. The plaintext is sealed and then dropped."""
    if kind == "encrypted":
        if not value:
            raise invalid_payload([{"path": "value", "message": "Required for kind=encrypted"}])
        credential_id = new_id("cred")
        try:
            sealed = crypto.seal(credential_id, value)
            fingerprint = crypto.fingerprint(value)
        except crypto.CryptoError as exc:
            # Not a client error: the deployment is misconfigured. Saying so
            # plainly beats accepting the write and failing on first use.
            raise ApiError(
                503,
                {
                    "error": "credential_key_unavailable",
                    "message": str(exc),
                },
            ) from exc
        row = Credential(
            id=credential_id,
            org_id=auth.org_id,
            project_id=auth.project_id,
            name=name,
            kind=kind,
            ciphertext=sealed.ciphertext,
            nonce=sealed.nonce,
            key_id=sealed.key_id,
            fingerprint=fingerprint,
        )
    elif kind == "env_ref":
        if not env_var:
            raise invalid_payload([{"path": "envVar", "message": "Required for kind=env_ref"}])
        if value:
            raise invalid_payload([{"path": "value", "message": "Not accepted for kind=env_ref"}])
        row = Credential(
            id=new_id("cred"),
            org_id=auth.org_id,
            project_id=auth.project_id,
            name=name,
            kind=kind,
            env_var=_check_env_var(env_var),
            # No plaintext exists here, so the fingerprint is of the name: it
            # distinguishes two references without pretending to be a secret.
            fingerprint=crypto.fingerprint(f"env:{env_var}"),
        )
    else:
        raise invalid_payload([{"path": "kind", "message": "Expected 'encrypted' or 'env_ref'"}])

    session.add(row)
    session.flush()
    return row


def get(session: Session, *, org_id: str, project_id: str, credential_id: str) -> Credential | None:
    """A credential in this **project**, or ``None``.

    Scoped to the project rather than only the organisation: a credential is a
    bearer secret for one target, and the listing is per project, so a read that
    ignored ``project_id`` would answer 200 for an id the listing never showed -
    a cross-project reference by guesswork. Organisations remain the tenancy root,
    so nothing crosses an org boundary either way; this is the tighter of the two
    scopes and it matches every other v0.3.0 object.
    """
    return session.scalar(
        select(Credential).where(
            Credential.id == credential_id,
            Credential.org_id == org_id,
            Credential.project_id == project_id,
        )
    )


def list_for_project(session: Session, *, project_id: str) -> list[Credential]:
    return list(
        session.scalars(
            select(Credential)
            .where(Credential.project_id == project_id)
            .order_by(Credential.created_at, Credential.id)
        )
    )


def revoke(session: Session, credential: Credential) -> Credential:
    """Mark a credential unusable. The row stays so runs can still resolve history."""
    if credential.revoked_at is None:
        credential.revoked_at = datetime.now(UTC)
        session.flush()
    return credential


def resolve_secret(credential: Credential) -> str:
    """The plaintext, for the duration of one call.

    Raises :class:`CredentialError` rather than returning ``None``: a connector
    must never silently send an unauthenticated request, because the target's
    answer to that is indistinguishable from a wrong one and the run would report
    a quality failure that is really a configuration failure (PR-M19-07).
    """
    if credential.revoked_at is not None:
        raise CredentialError("revoked", f"credential {credential.name!r} was revoked")
    if credential.kind == "encrypted":
        if not (credential.ciphertext and credential.nonce):
            raise CredentialError("not_configured", "credential has no ciphertext")
        try:
            return crypto.open_sealed(
                credential.id,
                ciphertext=credential.ciphertext,
                nonce=credential.nonce,
            )
        except crypto.CryptoError as exc:
            raise CredentialError(
                "undecryptable",
                "credential could not be decrypted with the current TRACELAB_SECRET_KEY",
            ) from exc
    if credential.kind == "env_ref":
        name = credential.env_var or ""
        value = os.environ.get(name)
        if value is None:
            raise CredentialError(
                "env_var_unset", f"environment variable {name} is not set in this deployment"
            )
        if not value:
            raise CredentialError("env_var_empty", f"environment variable {name} is empty")
        return value
    raise CredentialError("not_configured", f"unknown credential kind {credential.kind!r}")


def mark_used(session: Session, credential: Credential) -> None:
    """Record use, once a minute at most.

    The same reasoning as ``api_keys.last_used_at``: a write on every call turns
    read traffic into write traffic, and on SQLite that is contention for nothing.
    """
    now = datetime.now(UTC)
    previous = credential.last_used_at
    if previous is not None:
        if previous.tzinfo is None:  # SQLite hands back naive datetimes
            previous = previous.replace(tzinfo=UTC)
        if (now - previous).total_seconds() < 60:
            return
    credential.last_used_at = now


def bind(session: Session, auth: AuthContext, credential_id: str | None) -> Credential | None:
    """Resolve a ``credentialId`` named by a target, scoped to the caller's org."""
    if credential_id is None:
        return None
    credential = get(
        session, org_id=auth.org_id, project_id=auth.project_id, credential_id=credential_id
    )
    if credential is None:
        raise invalid_payload([{"path": "credentialId", "message": "Unknown credential"}])
    return credential


def deny_used_by_target() -> str:
    """Human-readable denylist, for error messages and docs."""
    return ", ".join(prefix + "*" for prefix in DENIED_ENV_PREFIXES)


def settings_secret_configured() -> bool:
    return bool(get_settings().secret_key)
