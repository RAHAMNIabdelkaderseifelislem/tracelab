"""ORM models.

**Every table here is one a release reads and writes.** ADR-0028 says a table
exists only once a release queries it, so v0.2.0 shipped the tracing core

    organizations -> workspaces -> projects -> api_keys
                                     |
                                     +-> traces -> spans
                                     +-> scores
                                     +-> jobs (the worker's queue)

and v0.3.0 adds the evaluation spine

    projects
      +-> credentials                 (sealed secrets, or env-var references)
      +-> targets -> target_versions  (what a run calls, and the exact shape)
      +-> datasets -> dataset_versions -> dataset_items
      +-> runs -> run_cases -> case_scores

Everything else in ``DATABASE_SCHEMA.md`` (datasets, evaluation runs, prompts,
metrics, alerts) arrives with the release that queries it. A reviewer sees a
change to a live table here, not to a speculative one.

Tenancy (ADR-0025): organisation is the root, workspace groups projects, and
every telemetry row carries ``org_id`` as well as ``project_id`` so a scoped
query is one predicate away from safe and a cross-org row is impossible to
write without lying about two columns at once.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tracelab_server.db.base import Base, JsonType, timestamp_column

# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    workspaces: Mapped[list[Workspace]] = relationship(back_populates="organization")


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("org_id", "slug", name="uq_workspaces_org_id_slug"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="workspaces")
    projects: Mapped[list[Project]] = relationship(back_populates="workspace")


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_id_slug"),
        Index("ix_projects_org_id", "org_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="projects")


class ApiKey(Base):
    """An API key is stored as a SHA-256 digest plus a searchable prefix.

    The plaintext is returned exactly once, at creation, and never logged. A
    database leak therefore yields no usable credential, and a support request
    can still identify a key by its prefix.
    """

    __tablename__ = "api_keys"
    __table_args__ = (
        Index("ix_api_keys_prefix", "prefix"),
        CheckConstraint(
            "role IN ('viewer','annotator','admin')",
            name="api_keys_role_valid",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: v0.8.0 RBAC: the ceiling of what this key may do (viewer < annotator <
    #: admin). Keys minted before roles existed are migrated to 'admin' —
    #: they already had unrestricted access, and silently demoting a working
    #: deployment's only key would brick it. The HTTP creation endpoint
    #: defaults new keys to 'viewer' instead.
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="admin", server_default="admin"
    )
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    last_used_at = timestamp_column(nullable=True)
    revoked_at = timestamp_column(nullable=True)


class OrgMember(Base):
    """A person in an organisation (v0.8.0, M16).

    Members authenticate by email + password and receive a session token
    (:class:`UserSession`); the member's ``role`` is the ceiling for every
    project in the org. Passwords are stored only as PBKDF2 digests
    (``core.passwords``) — a database leak yields no usable credential.
    Email is unique across the deployment: one operator runs one org today,
    and allowing the same email in two orgs would make login ambiguous.
    """

    __tablename__ = "org_members"
    __table_args__ = (
        Index("ix_org_members_org_id", "org_id"),
        CheckConstraint(
            "role IN ('viewer','annotator','admin')",
            name="org_members_role_valid",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="viewer", server_default="viewer"
    )
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)
    last_login_at = timestamp_column(nullable=True)


class UserSession(Base):
    """A login session token for a member (v0.8.0).

    Only a SHA-256 digest + searchable prefix are stored, exactly like API
    keys: the plaintext token (`tls_…`) is returned once at login. Sessions
    expire (`expires_at`) and can be revoked at logout.
    """

    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_prefix", "token_prefix"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    member_id: Mapped[str] = mapped_column(
        ForeignKey("org_members.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    expires_at = timestamp_column(nullable=False)
    revoked_at = timestamp_column(nullable=True)


class AuditEvent(Base):
    """One successful mutation, attributable to whoever performed it (v0.8.0, M17).

    Written by the audit middleware for every mutating `/v1` request that
    succeeds — exactly one row per mutation. ``actor_kind`` is ``bootstrap``
    (the env bootstrap key), ``key`` (a project API key, ``actor_id`` = key
    id) or ``member`` (a login session, ``actor_id`` = member id), so an
    export answers "who did this, as what, and when" without storing secrets:
    no request body, no credential, ever.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_org_created", "org_id", "created_at"),
        Index("ix_audit_events_project_created", "project_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    actor_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    member_id: Mapped[str | None] = mapped_column(
        ForeignKey("org_members.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    #: First path parameter (a run/target/dataset id, say): enough to answer
    #: "what did they touch" from the export alone.
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)


class RetentionPolicy(Base):
    """Per-project retention windows (v0.8.0, M17). One row per project.

    ``NULL`` days means "keep forever" for that data class — absence of a
    policy row is also keep-forever, so a project that never configured
    retention loses nothing. Deletion itself lives in
    ``retention.service``: dry-run plans, apply executes and is audited.
    """

    __tablename__ = "retention_policies"
    __table_args__ = (Index("ix_retention_policies_project_id", "project_id", unique=True),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    traces_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    runs_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


class Trace(Base):
    __tablename__ = "traces"
    __table_args__ = (
        Index("ix_traces_project_id_timestamp", "project_id", "timestamp"),
        Index("ix_traces_session_id", "session_id"),
        CheckConstraint("status IN ('ok','error')", name="status_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    timestamp = timestamp_column(nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: Stored as JSON on both engines; see the module docstring and PARITY.md.
    tags: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JsonType, nullable=True)
    input: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    output: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    release: Mapped[str | None] = mapped_column(String(128), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bookmarked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Denormalised so list filtering by status is one indexed predicate rather
    #: than an aggregate over spans. Recomputed on every ingest of the trace.
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="ok")
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    spans: Mapped[list[Span]] = relationship(
        back_populates="trace", cascade="all, delete-orphan", order_by="Span.start_time"
    )


class Span(Base):
    __tablename__ = "spans"
    __table_args__ = (
        Index("ix_spans_trace_id_start_time", "trace_id", "start_time"),
        CheckConstraint(
            "type IN ('llm','tool','retriever','agent','chain','embedding','event',"
            "'memory','guardrail','handoff')",
            name="type_valid",
        ),
        CheckConstraint("status IN ('ok','error','unset')", name="status_valid"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    trace_id: Mapped[str] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    start_time = timestamp_column(nullable=False)
    end_time = timestamp_column(nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Numeric(14, 3), nullable=True)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="unset")
    level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    output: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(16, 8), nullable=True)
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    #: How ``attributes`` was read (v0.4.0). Holds the mapping version, the
    #: attribute names that version recognised and the ones it did not, plus the
    #: OTLP details that are not ours to invent (scope, call kind, links). Kept
    #: out of ``attributes`` on purpose: the attribute map is what arrived, and a
    #: record of our reading must not be indistinguishable from the client's data.
    attributes_meta: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    #: The component this span came from, as its instrumentor named it
    #: (``tracelab.component.id``). This is what the architecture graph is built
    #: from and what the declared-vs-observed comparison joins on; NULL means the
    #: span did not say, and the graph falls back to the span name, flagged.
    component_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    trace: Mapped[Trace] = relationship(back_populates="spans")


class Score(Base):
    """A measurement attached to a trace or span.

    ``idempotency_key`` is a digest of the score's identity — trace, span, name,
    source and evaluator. A retried export therefore updates the existing score
    instead of inflating the average, which is what "idempotent upsert" has to
    mean for scores: duplicates are not additive rows, they are the same
    measurement twice.
    """

    __tablename__ = "scores"
    __table_args__ = (
        Index("ix_scores_project_id_trace_id", "project_id", "trace_id"),
        Index("ix_scores_project_id_created_at", "project_id", "created_at"),
        CheckConstraint("value >= 0 AND value <= 1", name="value_in_range"),
        CheckConstraint("data_type IN ('numeric','boolean','categorical')", name="data_type_valid"),
        CheckConstraint("source IN ('api','evaluator','human')", name="source_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    trace_id: Mapped[str] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), nullable=False
    )
    span_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(6, 5), nullable=False)
    data_type: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    evaluator_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at = timestamp_column(nullable=False)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


class Job(Base):
    """Postgres-backed job queue.

    One table, no broker: the queue is a row whose state is the lock. Claiming
    uses ``FOR UPDATE SKIP LOCKED`` on PostgreSQL so N workers never take the
    same row, and leases expire so a killed worker cannot strand work.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_run_at", "status", "run_at"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="status_valid"
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    run_at = timestamp_column(nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    locked_at = timestamp_column(nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)


# Imported for their side effect: registering the v0.3.0 evaluation tables on
# ``Base.metadata`` so ``create_all`` (tests) and Alembic (deployments) see the
# same schema. Placed last because they are a separate module only to keep this
# file readable, not to introduce a layer.
from tracelab_server.db.models_eval import (  # noqa: E402
    Baseline,
    CaseScore,
    ConfigVersion,
    Credential,
    Dataset,
    DatasetItem,
    DatasetVersion,
    Diagnosis,
    DiagnosisEvidence,
    DiagnosisFinding,
    EvaluatorVersion,
    HumanLabel,
    Prompt,
    PromptAlias,
    PromptVersion,
    Run,
    RunCase,
    Target,
    TargetVersion,
)

__all__ = [
    "ApiKey",
    "Baseline",
    "CaseScore",
    "ConfigVersion",
    "Credential",
    "Dataset",
    "DatasetItem",
    "DatasetVersion",
    "Diagnosis",
    "DiagnosisEvidence",
    "DiagnosisFinding",
    "EvaluatorVersion",
    "HumanLabel",
    "Job",
    "Organization",
    "Project",
    "Prompt",
    "PromptAlias",
    "PromptVersion",
    "Run",
    "RunCase",
    "Score",
    "Span",
    "Target",
    "TargetVersion",
    "Trace",
    "Workspace",
]
