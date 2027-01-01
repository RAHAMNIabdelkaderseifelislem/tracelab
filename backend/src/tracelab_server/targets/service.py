"""Target registry: what a run can call, and the exact shape it was called at.

Two ideas carry this module.

**A target is versioned, not edited.** Changing a connector's URL, its template,
its timeout or its declared architecture inserts a new ``target_version`` row;
runs pin a version, so "the run that passed last month" still means what it meant
last month. A run that pinned v2 keeps reporting v2 after someone edits the
target to v3 (PR-M19-02).

**A target's config is validated on write.** The connector that will perform the
call validates it, so a bad JSONPath or an unknown key is a 400 at registration
time rather than a ``contract_mismatch`` on case 12 of a run the operator has
already paid for.

Credentials are referenced, never embedded: ``credentialId`` points at a
``credentials`` row scoped to the caller's organisation, and a pointer to another
organisation's credential is a 400, not a silent ``NULL``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server import connectors
from tracelab_server.connectors.base import ConfigError, ConnectorError, ConnectorRequest
from tracelab_server.core.errors import ApiError, invalid_payload, not_found
from tracelab_server.credentials import service as credentials_service
from tracelab_server.credentials.service import CredentialError
from tracelab_server.db.models import Credential, Target, TargetVersion
from tracelab_server.tenancy.service import AuthContext

ENVIRONMENTS: Final = ("sandbox", "dev", "staging", "production")

#: Component kinds a declared architecture may name. The vocabulary is fixed so
#: the map renders consistently and so "observed vs declared" has something to
#: compare against.
COMPONENT_KINDS: Final = ("agent", "tool", "retriever", "memory", "model")


@dataclass(frozen=True)
class TargetSnapshot:
    """A pinned version, ready to call."""

    target_id: str
    version: int
    connector_kind: str
    config: dict[str, Any]
    timeout_ms: int
    credential: Credential | None
    declared_components: list[dict[str, Any]]
    declared_edges: list[dict[str, Any]]


def _issue(path: str, message: str) -> ApiError:
    return invalid_payload([{"path": path, "message": message}])


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest_of(
    *,
    connector_kind: str,
    config: dict[str, Any],
    timeout_ms: int,
    credential_id: str | None,
    declared_components: list[dict[str, Any]],
    declared_edges: list[dict[str, Any]],
) -> str:
    """SHA-256 over everything a call depends on.

    ``credential_id`` is included as an id, never as a value: rotating the secret
    behind a credential does not create a target version (the call shape did not
    change), while pointing the target at a different credential does.
    """
    payload = {
        "connectorKind": connector_kind,
        "config": config,
        "timeoutMs": timeout_ms,
        "credentialId": credential_id,
        "declaredComponents": declared_components,
        "declaredEdges": declared_edges,
    }
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


def validate_config(connector_kind: str, config: dict[str, Any]) -> None:
    """Run the connector's own validation, translated into a 400."""
    try:
        connector = connectors.get(connector_kind)
    except ConfigError as exc:
        raise _issue(f"connectorKind.{exc.field}", exc.message) from exc
    try:
        connector.validate_config(config)
    except ConfigError as exc:
        raise _issue(f"config.{exc.field}", exc.message) from exc


def validate_components(
    components: list[dict[str, Any]] | None, edges: list[dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Declared architecture: unique ids, known kinds, edges that resolve."""
    components = components or []
    edges = edges or []
    seen: set[str] = set()
    for index, component in enumerate(components):
        if not isinstance(component, dict):
            raise _issue(f"declaredComponents.{index}", "Expected an object")
        unknown = set(component) - {"id", "kind", "name", "description"}
        if unknown:
            raise _issue(f"declaredComponents.{index}", f"Unknown keys {sorted(unknown)}")
        identifier = component.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise _issue(f"declaredComponents.{index}.id", "Required")
        if identifier in seen:
            raise _issue(f"declaredComponents.{index}.id", f"Duplicate id {identifier!r}")
        seen.add(identifier)
        kind = component.get("kind")
        if kind not in COMPONENT_KINDS:
            raise _issue(
                f"declaredComponents.{index}.kind", f"Expected one of {list(COMPONENT_KINDS)}"
            )
        name = component.get("name")
        if not isinstance(name, str) or not name:
            raise _issue(f"declaredComponents.{index}.name", "Required")
        for key in ("description",):
            if component.get(key) is not None and not isinstance(component.get(key), str):
                raise _issue(f"declaredComponents.{index}.{key}", "Expected a string")
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            raise _issue(f"declaredEdges.{index}", "Expected an object")
        unknown = set(edge) - {"from", "to", "relation"}
        if unknown:
            raise _issue(f"declaredEdges.{index}", f"Unknown keys {sorted(unknown)}")
        for key in ("from", "to"):
            value = edge.get(key)
            if value not in seen:
                raise _issue(
                    f"declaredEdges.{index}.{key}", f"References unknown component {value!r}"
                )
        if edge["from"] == edge["to"]:
            raise _issue(f"declaredEdges.{index}", "A component cannot connect to itself")
        if edge.get("relation") is not None and not isinstance(edge["relation"], str):
            raise _issue(f"declaredEdges.{index}.relation", "Expected a string")
    return components, edges


def _snapshot_payload(
    *,
    connector_kind: str,
    config: dict[str, Any],
    timeout_ms: int,
    credential_id: str | None,
    declared_components: list[dict[str, Any]],
    declared_edges: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "connector_kind": connector_kind,
        "config": config,
        "timeout_ms": timeout_ms,
        "credential_id": credential_id,
        "declared_components": declared_components,
        "declared_edges": declared_edges,
    }


def _add_version(
    session: Session,
    target: Target,
    *,
    digest: str,
    connector_kind: str,
    config: dict[str, Any],
    timeout_ms: int,
    credential_id: str | None,
    declared_components: list[dict[str, Any]],
    declared_edges: list[dict[str, Any]],
) -> TargetVersion:
    version = TargetVersion(
        id=new_id("tgtv"),
        target_id=target.id,
        version=target.current_version,
        digest=digest,
        connector_kind=connector_kind,
        config=config,
        credential_id=credential_id,
        timeout_ms=timeout_ms,
        declared_components=declared_components,
        declared_edges=declared_edges,
    )
    session.add(version)
    session.flush()
    return version


def create(
    session: Session,
    auth: AuthContext,
    *,
    name: str,
    connector_kind: str,
    config: dict[str, Any],
    description: str | None = None,
    environment: str = "sandbox",
    credential_id: str | None = None,
    rate_limit_per_minute: int | None = None,
    timeout_ms: int = 30_000,
    budget_usd: float | None = None,
    declared_components: list[dict[str, Any]] | None = None,
    declared_edges: list[dict[str, Any]] | None = None,
) -> tuple[Target, TargetVersion]:
    if environment not in ENVIRONMENTS:
        raise _issue("environment", f"Expected one of {list(ENVIRONMENTS)}")
    if connector_kind not in connectors.REGISTRY:
        raise _issue("connectorKind", f"Expected one of {sorted(connectors.REGISTRY)}")
    validate_config(connector_kind, config)
    components, edges = validate_components(declared_components, declared_edges)
    credential = credentials_service.bind(session, auth, credential_id)
    if timeout_ms <= 0:
        raise _issue("timeoutMs", "Expected a positive number of milliseconds")
    if rate_limit_per_minute is not None and rate_limit_per_minute <= 0:
        raise _issue("rateLimitPerMinute", "Expected a positive number")

    digest = digest_of(
        connector_kind=connector_kind,
        config=config,
        timeout_ms=timeout_ms,
        credential_id=credential.id if credential else None,
        declared_components=components,
        declared_edges=edges,
    )
    target = Target(
        id=new_id("tgt"),
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=name,
        description=description,
        environment=environment,
        connector_kind=connector_kind,
        config=config,
        credential_id=credential.id if credential else None,
        rate_limit_per_minute=rate_limit_per_minute,
        timeout_ms=timeout_ms,
        budget_usd=budget_usd,
        declared_components=components,
        declared_edges=edges,
        current_version=1,
    )
    session.add(target)
    session.flush()
    version = _add_version(
        session,
        target,
        digest=digest,
        connector_kind=connector_kind,
        config=config,
        timeout_ms=timeout_ms,
        credential_id=credential.id if credential else None,
        declared_components=components,
        declared_edges=edges,
    )
    return target, version


def update(
    session: Session,
    auth: AuthContext,
    target: Target,
    *,
    name: str | None = None,
    description: str | None = None,
    environment: str | None = None,
    connector_kind: str | None = None,
    config: dict[str, Any] | None = None,
    credential_id: str | None = None,
    credential_id_set: bool = False,
    rate_limit_per_minute: int | None = None,
    timeout_ms: int | None = None,
    budget_usd: float | None = None,
    declared_components: list[dict[str, Any]] | None = None,
    declared_edges: list[dict[str, Any]] | None = None,
) -> tuple[Target, TargetVersion | None]:
    """Apply an edit. A change to the callable shape mints a new version.

    ``credential_id_set`` distinguishes "leave the credential alone" from "clear
    it": with ``credential_id=None`` alone those two are the same request, and
    guessing which one the client meant is how a target silently loses its key.
    """
    if name is not None:
        target.name = name
    if description is not None:
        target.description = description
    if environment is not None:
        if environment not in ENVIRONMENTS:
            raise _issue("environment", f"Expected one of {list(ENVIRONMENTS)}")
        target.environment = environment
    if rate_limit_per_minute is not None:
        target.rate_limit_per_minute = rate_limit_per_minute

    next_kind = connector_kind or target.connector_kind
    next_config = config if config is not None else target.config
    next_timeout = timeout_ms if timeout_ms is not None else target.timeout_ms
    next_credential_id = target.credential_id
    if credential_id_set:
        bound = credentials_service.bind(session, auth, credential_id)
        next_credential_id = bound.id if bound else None
    components, edges = validate_components(
        declared_components if declared_components is not None else target.declared_components,
        declared_edges if declared_edges is not None else target.declared_edges,
    )
    if budget_usd is not None:
        target.budget_usd = budget_usd

    digest = digest_of(
        connector_kind=next_kind,
        config=next_config,
        timeout_ms=next_timeout,
        credential_id=next_credential_id,
        declared_components=components,
        declared_edges=edges,
    )
    current = session.scalar(
        select(TargetVersion)
        .where(TargetVersion.target_id == target.id)
        .order_by(TargetVersion.version.desc())
        .limit(1)
    )
    if current is not None and current.digest == digest:
        # Editing a description is not a new callable shape: no version churn, so
        # "v7" keeps meaning "a different way of calling this target".
        target.connector_kind = next_kind
        target.config = next_config
        target.timeout_ms = next_timeout
        target.credential_id = next_credential_id
        target.declared_components = components
        target.declared_edges = edges
        session.flush()
        return target, None

    validate_config(next_kind, next_config)
    target.connector_kind = next_kind
    target.config = next_config
    target.timeout_ms = next_timeout
    target.credential_id = next_credential_id
    target.declared_components = components
    target.declared_edges = edges
    target.current_version = (current.version if current else 0) + 1
    session.flush()
    version = _add_version(
        session,
        target,
        digest=digest,
        connector_kind=next_kind,
        config=next_config,
        timeout_ms=next_timeout,
        credential_id=next_credential_id,
        declared_components=components,
        declared_edges=edges,
    )
    return target, version


def get(session: Session, *, org_id: str, project_id: str, target_id: str) -> Target:
    """Fetch one target, scoped to the caller's project (v0.8.0).

    Project scoping (not just org) is what makes a target id from project B
    indistinguishable from a nonexistent id for a project-A credential —
    the cross-project 404 rule every other surface follows.
    """
    target = session.scalar(
        select(Target).where(
            Target.id == target_id, Target.org_id == org_id, Target.project_id == project_id
        )
    )
    if target is None:
        raise not_found(f"No target {target_id}")
    return target


def authorize_adversarial(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    target_id: str,
    actor_id: str | None,
) -> Target:
    """Record the ownership confirmation adversarial packs require (ADR-0032).

    The confirming identity is stored with the timestamp: "authorised" must
    answer "confirmed by whom" long after the fact. Re-confirming refreshes
    both fields (and is itself an audited mutation via the middleware).
    """
    target = get(session, org_id=org_id, project_id=project_id, target_id=target_id)
    target.adversarial_authorized_at = datetime.now(UTC)
    target.adversarial_authorized_by = actor_id
    session.flush()
    return target


def list_for_project(session: Session, *, project_id: str) -> list[Target]:
    return list(
        session.scalars(
            select(Target)
            .where(Target.project_id == project_id, Target.archived_at.is_(None))
            .order_by(Target.created_at, Target.id)
        )
    )


def version_row(session: Session, *, target_id: str, version: int) -> TargetVersion | None:
    return session.scalar(
        select(TargetVersion).where(
            TargetVersion.target_id == target_id, TargetVersion.version == version
        )
    )


def snapshot(session: Session, target: Target, version: int | None = None) -> TargetSnapshot:
    """Pin a target at a version (default: current) and load what a call needs."""
    row = version_row(session, target_id=target.id, version=version or target.current_version)
    if row is None:
        raise not_found(f"No version {version} of target {target.id}")
    credential: Credential | None = None
    if row.credential_id:
        credential = credentials_service.get(
            session,
            org_id=target.org_id,
            project_id=target.project_id,
            credential_id=row.credential_id,
        )
    return TargetSnapshot(
        target_id=target.id,
        version=row.version,
        connector_kind=row.connector_kind,
        config=row.config,
        timeout_ms=row.timeout_ms,
        credential=credential,
        declared_components=row.declared_components,
        declared_edges=row.declared_edges,
    )


@dataclass
class ProbeResult:
    ok: bool
    level: str | None
    latency_ms: float | None
    error_class: str | None
    message: str | None
    status: int | None = None
    output_preview: str | None = None

    def to_wire(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "level": self.level,
            "latencyMs": self.latency_ms,
            "errorClass": self.error_class,
            "message": self.message,
            "status": self.status,
            "outputPreview": self.output_preview,
        }


def probe(
    session: Session, auth: AuthContext, target: Target, *, probe_input: Any = "ping"
) -> ProbeResult:
    """Call the target once, outside any run (PR-M19-03).

    A failed probe is a **successful request**: the endpoint answers 200 with
    ``ok: false`` and a classified reason. The alternative — a 500 — tells the
    operator nothing about *why*, and a probe that hides its own result is worse
    than no probe.

    The declared level is never trusted over the observed one: ``level`` here is
    what the reply actually revealed.
    """
    snapshot_ = snapshot(session, target)
    try:
        connector = connectors.get(snapshot_.connector_kind)
    except ConfigError as exc:  # pragma: no cover - validated on write
        return ProbeResult(False, None, None, "contract_mismatch", exc.message)
    secret: str | None = None
    if snapshot_.credential is not None:
        try:
            secret = credentials_service.resolve_secret(snapshot_.credential)
        except CredentialError as exc:
            return ProbeResult(False, None, None, "credential_unresolved", exc.message)
    # Everything this function needs from the database has been read. End the
    # transaction before calling out: on SQLite a request-scoped session holds the
    # single write lock for as long as it lives, so probing a slow target would
    # otherwise freeze every other writer — including a target's own span export —
    # for the length of the probe.
    session.commit()
    try:
        result = connector.call(
            snapshot_.config,
            ConnectorRequest(input=probe_input, secret=secret, timeout_ms=snapshot_.timeout_ms),
        )
    except ConnectorError as exc:
        return ProbeResult(False, None, None, exc.error_class, exc.message, status=exc.status)
    return ProbeResult(
        ok=True,
        level=result.level,
        latency_ms=result.latency_ms,
        error_class=None,
        message=None,
        output_preview=(result.output_text or "")[:200] or None,
    )


def to_wire(target: Target, *, latest_digest: str | None = None) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    return {
        "id": target.id,
        "name": target.name,
        "description": target.description,
        "environment": target.environment,
        "connectorKind": target.connector_kind,
        "config": target.config,
        "credentialId": target.credential_id,
        "rateLimitPerMinute": target.rate_limit_per_minute,
        "timeoutMs": target.timeout_ms,
        "budgetUsd": float(target.budget_usd) if target.budget_usd is not None else None,
        "declaredComponents": target.declared_components,
        "declaredEdges": target.declared_edges,
        "currentVersion": target.current_version,
        "adversarialAuthorizedAt": iso(target.adversarial_authorized_at),
        "adversarialAuthorizedBy": target.adversarial_authorized_by,
        "digest": latest_digest,
        "createdAt": iso(target.created_at),
        "updatedAt": iso(target.updated_at),
        "archivedAt": iso(target.archived_at),
    }


__all__ = [
    "COMPONENT_KINDS",
    "ENVIRONMENTS",
    "ProbeResult",
    "TargetSnapshot",
    "authorize_adversarial",
    "create",
    "digest_of",
    "get",
    "list_for_project",
    "probe",
    "snapshot",
    "to_wire",
    "update",
    "validate_components",
    "validate_config",
    "version_row",
]
