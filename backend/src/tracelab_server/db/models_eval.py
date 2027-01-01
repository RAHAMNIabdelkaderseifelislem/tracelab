"""ORM models for v0.3.0: targets, datasets, runs.

Appended to :mod:`tracelab_server.db.models` — see that module for the tenancy
and telemetry core. The invariants worth knowing before reading the columns:

* **A credential row never holds a readable secret.** ``credential.kind`` selects
  between ``encrypted`` (ciphertext + nonce + key id, sealed by
  :mod:`tracelab_server.core.crypto`) and ``env_ref`` (the *name* of an environment
  variable, resolved by the operator's own deployment). A CHECK constraint makes
  the two shapes mutually exclusive, so a row cannot be half one and half the
  other.
* **Versions are immutable.** ``target_versions`` and ``dataset_versions`` are
  append-only snapshots. Editing a target's connector or a dataset's items inserts
  a row; it never updates one. Runs pin ``target_version_id`` and
  ``dataset_version_id``, which is what makes a run replayable a year later.
* **A score is either measured or unavailable, never silently zero.** The
  ``case_scores`` CHECK constraint requires ``unavailable_reason`` whenever
  ``value`` is NULL (PR-M19-11). There is no default of 0 to fall into.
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
# Credentials
# ---------------------------------------------------------------------------


class Credential(Base):
    """A secret a connector may use, stored so that a database leak is not a key.

    ``kind = 'encrypted'`` keeps an AES-GCM ciphertext bound to this row's id;
    ``kind = 'env_ref'`` keeps only the name of an environment variable the
    operator sets in their own deployment, which is the option that satisfies a
    reviewer who does not want secrets in the database at all.

    There is no column for the plaintext, no endpoint that returns it, and no
    digest of it that can be reversed: ``fingerprint`` is an HMAC keyed by the
    server's own secret, so it identifies a credential without being an oracle.
    """

    __tablename__ = "credentials"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_credentials_project_id_name"),
        Index("ix_credentials_org_id", "org_id"),
        CheckConstraint("kind IN ('encrypted','env_ref')", name="kind_valid"),
        CheckConstraint(
            "CASE WHEN kind = 'encrypted' "
            "THEN ciphertext IS NOT NULL AND nonce IS NOT NULL "
            "AND key_id IS NOT NULL AND env_var IS NULL "
            "ELSE env_var IS NOT NULL AND ciphertext IS NULL AND nonce IS NULL END",
            name="kind_shape",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    env_var: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    key_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: HMAC of the secret: stable across rotations only if the value is the same.
    fingerprint: Mapped[str] = mapped_column(String(32), nullable=False)
    last_used_at = timestamp_column(nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)
    revoked_at = timestamp_column(nullable=True)


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------


class Target(Base):
    """Something a run can call: an agent, a chain, a whole HTTP service.

    ``config`` holds the connector's own shape (endpoint, method, headers, body
    template, response mapping) and is validated on write, so an invalid template
    is refused at registration rather than discovered on the 40th case.
    """

    __tablename__ = "targets"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_targets_project_id_name"),
        Index("ix_targets_project_id", "project_id"),
        CheckConstraint(
            "environment IN ('sandbox','dev','staging','production')",
            name="environment_valid",
        ),
        CheckConstraint(
            "connector_kind IN ('http_json','openai_chat','sse_stream','mcp')",
            name="connector_kind_valid",
        ),
        CheckConstraint("timeout_ms > 0", name="timeout_positive"),
        CheckConstraint(
            "rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0",
            name="rate_limit_positive",
        ),
        CheckConstraint("budget_usd IS NULL OR budget_usd >= 0", name="budget_non_negative"),
        CheckConstraint("current_version > 0", name="current_version_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    environment: Mapped[str] = mapped_column(String(16), nullable=False, default="sandbox")
    connector_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("credentials.id", ondelete="SET NULL"), nullable=True
    )
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timeout_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=30_000)
    budget_usd: Mapped[float | None] = mapped_column(Numeric(14, 6), nullable=True)
    #: Declared architecture: components and the edges between them. Versioned
    #: with the target, and never silently upgraded to "observed" (PR-M19-15).
    declared_components: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    declared_edges: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: v0.8.0: adversarial packs (prompt injection, tool misuse, exfiltration)
    #: may only run against a target an operator has explicitly confirmed they
    #: own or are authorised to test. NULL = not confirmed: a run whose dataset
    #: carries adversarial cases is refused before the first call. The
    #: `*_by` attribution (member/key id) is recorded because "I confirm" must
    #: answer "confirmed by whom" a year later.
    adversarial_authorized_at = timestamp_column(nullable=True)
    adversarial_authorized_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)
    archived_at = timestamp_column(nullable=True)

    versions: Mapped[list[TargetVersion]] = relationship(
        back_populates="target", cascade="all, delete-orphan", order_by="TargetVersion.version"
    )


class TargetVersion(Base):
    """Immutable snapshot of a target's callable shape.

    ``digest`` is a SHA-256 over the canonical JSON of everything a call depends
    on. Two versions with the same digest are the same target, which is what lets
    a run say "this was target v3" and mean it.
    """

    __tablename__ = "target_versions"
    __table_args__ = (
        UniqueConstraint("target_id", "version", name="uq_target_versions_target_id_version"),
        CheckConstraint("version > 0", name="version_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_id: Mapped[str] = mapped_column(
        ForeignKey("targets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    connector_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    credential_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timeout_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=30_000)
    declared_components: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    declared_edges: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    target: Mapped[Target] = relationship(back_populates="versions")


# ---------------------------------------------------------------------------
# Datasets
# ---------------------------------------------------------------------------


class Dataset(Base):
    """A named set of cases. The head pointer is a convenience; runs pin versions."""

    __tablename__ = "datasets"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
        Index("ix_datasets_project_id", "project_id"),
        CheckConstraint("current_version > 0", name="current_version_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    versions: Mapped[list[DatasetVersion]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", order_by="DatasetVersion.version"
    )


class DatasetVersion(Base):
    """An immutable import.

    ``digest`` is a SHA-256 over the canonical JSONL of the items, so an export
    re-imported produces the same digest — which is how round-tripping is proved
    rather than asserted (PR-M08-04).
    """

    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_dataset_versions_dataset_id_version"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("item_count >= 0", name="item_count_non_negative"),
        CheckConstraint("source_format IN ('jsonl','csv','api')", name="source_format_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What the import found that the items do not show: duplicate lines that were
    #: dropped, and the line each duplicated. Stored, not returned and forgotten, so
    #: an old version can still explain why its item count is lower than its file
    #: (PR-M08-08).
    report: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    #: ``{"seed": 42, "splits": [{"name": "dev", "weight": 0.5}, …]}`` once splits are
    #: assigned. The assignment itself lives on each item, so a query can filter
    #: without recomputing a hash of hashes (PR-M08-06).
    split_config: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    dataset: Mapped[Dataset] = relationship(back_populates="versions")
    items: Mapped[list[DatasetItem]] = relationship(
        back_populates="version", cascade="all, delete-orphan", order_by="DatasetItem.line_no"
    )


class DatasetItem(Base):
    """One case: what to send, and what a good answer looks like.

    ``line_no`` is the position in the imported file, preserved so a line-level
    validation error and a case-level failure can be tied back to the user's file.
    """

    __tablename__ = "dataset_items"
    __table_args__ = (
        UniqueConstraint("dataset_version_id", "line_no", name="uq_dataset_items_version_line"),
        CheckConstraint("line_no > 0", name="line_no_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    dataset_version_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    input: Mapped[Any] = mapped_column(JsonType, nullable=False)
    expected_output: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    expected_tools: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    expected_facts: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    #: The documents a correct answer should be grounded in. Retrieval metrics need
    #: to know what *should* have been retrieved, and no amount of watching the
    #: target tells you that (PR-M07-03).
    expected_context: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    #: The exact tool calls a correct run makes: ``[{"name": ..., "arguments": {...}}]``.
    #: NULL means "not specified" (tools.arguments is unavailable); expected_tools
    #: alone carries names only and cannot judge arguments (v0.5.0 stage B2).
    expected_tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JsonType, nullable=True, default=None
    )
    #: Whether this case is one the target should refuse. NULL means no
    #: expectation was recorded (safety.refusal is unavailable); a boolean —
    #: not "" — because "unspecified" and "must not refuse" are different claims.
    expected_refusal: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    tags: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    #: ``dev`` / ``holdout`` / whatever the version's split config named. NULL until
    #: splits are assigned: "unsplit" is a state, not a split called "".
    split: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: Set when the item was promoted from a production trace, so the golden set can
    #: be audited back to what actually happened (PR-M08-07).
    source_trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: SHA-256 of the item's canonical JSON: duplicate detection without a
    #: full-table comparison, and a stable identity across re-imports.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    version: Mapped[DatasetVersion] = relationship(back_populates="items")


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


class Run(Base):
    """One execution of a dataset version against a target version.

    Every knob that changes the result is stored, because a run whose settings
    are not recorded cannot be replayed and therefore cannot be trusted. Counters
    live on the row so progress is a cheap read during a long run rather than an
    aggregate over cases.
    """

    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_project_id_created_at", "project_id", "created_at"),
        Index("ix_runs_status", "status"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','capped')",
            name="status_valid",
        ),
        CheckConstraint("concurrency > 0", name="concurrency_positive"),
        CheckConstraint("retries >= 0", name="retries_non_negative"),
        CheckConstraint("cost_cap_usd IS NULL OR cost_cap_usd >= 0", name="cost_cap_non_negative"),
        CheckConstraint("total_cases >= 0", name="total_cases_non_negative"),
        CheckConstraint(
            "completed_cases >= 0 AND failed_cases >= 0 AND error_cases >= 0",
            name="counters_non_negative",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    target_version_id: Mapped[str] = mapped_column(
        ForeignKey("target_versions.id", ondelete="RESTRICT"), nullable=False
    )
    dataset_version_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    #: Everything that can change a score: metric set, seed, judge config, limits.
    config: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    metrics: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    cost_cap_usd: Mapped[float | None] = mapped_column(Numeric(14, 6), nullable=True)
    #: The operator accepted that a non-sandbox target may have real side effects.
    confirmed_side_effects: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Weakest observability level across cases: L0 black box, L1 metadata, L2 spans.
    level: Mapped[str] = mapped_column(String(4), nullable=False, default="L0")
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_cost_usd: Mapped[float] = mapped_column(Numeric(14, 6), nullable=False, default=0)
    cancel_requested_at = timestamp_column(nullable=True)
    started_at = timestamp_column(nullable=True)
    finished_at = timestamp_column(nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    cases: Mapped[list[RunCase]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="RunCase.line_no"
    )


class RunCase(Base):
    """One dataset item's journey through one run, saved as soon as it finishes.

    ``error_class`` is the connector contract's vocabulary (``transport_error``,
    ``auth_failed``, ``contract_mismatch`` …) rather than a free-text message, so
    a report can group failures without parsing prose.
    """

    __tablename__ = "run_cases"
    __table_args__ = (
        UniqueConstraint("run_id", "line_no", name="uq_run_cases_run_id_line_no"),
        Index("ix_run_cases_run_id", "run_id"),
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed','error','skipped','cancelled')",
            name="status_valid",
        ),
        CheckConstraint("attempt >= 0", name="attempt_non_negative"),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    dataset_item_id: Mapped[str | None] = mapped_column(
        ForeignKey("dataset_items.id", ondelete="SET NULL"), nullable=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    #: What *this reply* revealed: L0 body only, L1 tool calls/usage/cost/steps,
    #: L2 spans. Recorded per case because it decides whether an absent signal is
    #: evidence: a case at L0 that shows no tool calls cannot be scored on
    #: expectedTools, while a case at L1 that shows none has genuinely called none.
    level: Mapped[str] = mapped_column(String(2), nullable=False, default="L0", server_default="L0")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    expected_output: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    output: Mapped[Any | None] = mapped_column(JsonType, nullable=True)
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, nullable=False, default=list)
    #: Documents the target said it retrieved, when its reply reveals them. Empty
    #: means "not revealed", which is why the retrieval metrics are unavailable
    #: rather than zero for a target that reports no context.
    context: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Numeric(14, 3), nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(16, 8), nullable=True)
    error_class: Mapped[str | None] = mapped_column(String(48), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The trace id this case sent as ``traceparent`` (v0.4.0). Declared in
    #: migration 0002 and unused until now: it is what any span the target records
    #: for this trace joins on, which is what turns "the reply mentioned a tool
    #: call" into "here is the span where the tool ran". Indexed because the join
    #: is a lookup by trace id, once per case, on every run report.
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    #: v0.8.0 multi-turn: the conversation this case ran under. ``session_id``
    #: is the case's declared session (or the engine-generated
    #: ``<run>-<line>``), sent to the target on every turn so a stateful agent
    #: keeps one conversation. ``turns`` is the transcript the engine drove:
    #: ``[{"turn": n, "user": "...", "assistant": "...", "latencyMs": ...}]``.
    #: NULL/empty on a single-turn case — the legacy path stores no transcript.
    session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    turns: Mapped[list[dict[str, Any]] | None] = mapped_column(JsonType, nullable=True)
    started_at = timestamp_column(nullable=True)
    finished_at = timestamp_column(nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    run: Mapped[Run] = relationship(back_populates="cases")
    scores: Mapped[list[CaseScore]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="CaseScore.metric"
    )


class CaseScore(Base):
    """One metric's verdict on one case.

    ``value IS NULL`` means **unmeasured**, and then ``unavailable_reason`` says
    why ("this case has no expectation", "metric requires L1 metadata"). A
    measured score is ``0..1``. There is deliberately no third state in which a
    metric "sort of" passed: a metric that could not run must never look like a
    zero, because a mean over zeros is a lie about the target (PR-M19-11).
    """

    __tablename__ = "case_scores"
    __table_args__ = (
        # (run_case_id, metric, turn_index): NULL turn_index is the
        # conversation-level row; per-turn rows (multi-turn, v0.8.0) sit
        # beside it. SQL treats NULLs as distinct, so the DB does not enforce
        # "one conversation row per metric" — the engine writes exactly one.
        UniqueConstraint(
            "run_case_id", "metric", "turn_index", name="uq_case_scores_run_case_id_metric"
        ),
        Index("ix_case_scores_run_id_metric", "run_id", "metric"),
        CheckConstraint("kind IN ('deterministic','model_graded')", name="kind_valid"),
        CheckConstraint("value IS NULL OR (value >= 0 AND value <= 1)", name="value_in_range"),
        CheckConstraint(
            "(value IS NULL) = (unavailable_reason IS NOT NULL)", name="unavailable_has_reason"
        ),
        CheckConstraint("aggregation IN ('binary','mean','majority')", name="aggregation_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    run_case_id: Mapped[str] = mapped_column(
        ForeignKey("run_cases.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    #: v0.8.0 multi-turn: which turn this score judged. NULL = the
    #: conversation-level score (the only kind pre-0.8 runs have, and the kind
    #: comparisons/gates read). Per-turn rows (0-based) sit beside it.
    turn_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metric_version: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="deterministic")
    aggregation: Mapped[str] = mapped_column(String(16), nullable=False, default="binary")
    value: Mapped[float | None] = mapped_column(Numeric(6, 5), nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Numeric(6, 5), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    unavailable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Judge provenance: model id, prompt version, parameters, parsing rules.
    provenance: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    case: Mapped[RunCase] = relationship(back_populates="scores")


class HumanLabel(Base):
    """A person's score for one case under one metric: the ground truth a
    judge is calibrated against (v0.5.0 stage E).

    ``label`` is the score the human thinks the case deserved, on the same
    0..1 scale as the metric. One label per (case, metric): re-labelling is
    an update, not a second opinion — inter-rater agreement is a different
    study, and quietly storing two "the" labels would corrupt every mean.
    """

    __tablename__ = "human_labels"
    __table_args__ = (
        UniqueConstraint("run_case_id", "metric", name="uq_human_labels_case_metric"),
        Index("ix_human_labels_run_id_metric", "run_id", "metric"),
        CheckConstraint("label >= 0 AND label <= 1", name="label_in_range"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    run_case_id: Mapped[str] = mapped_column(
        ForeignKey("run_cases.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[float] = mapped_column(Numeric(6, 5), nullable=False)
    labeler: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Metric catalog pinning
# ---------------------------------------------------------------------------


class EvaluatorVersion(Base):
    """A metric version, pinned when it is first used in anger.

    The catalog is code (``evaluation/metrics.py``), which is the right place for it
    — but code can be edited while a version string stays the same, and then two
    runs labelled ``output.exact@1.0.0`` are not comparable. This table records the
    fingerprint of the implementation at the moment it was pinned, so re-publishing
    the same id and version with different logic is a loud 409 instead of a silent
    redefinition (PR-M07-01).

    Deliberately global rather than per-project: a metric means the same thing in
    every project, and two projects disagreeing about what ``status.ok`` computes
    would make cross-project comparison a fiction.
    """

    __tablename__ = "evaluator_versions"
    __table_args__ = (
        UniqueConstraint("metric_id", "version", name="uq_evaluator_versions_metric_version"),
        CheckConstraint("length(spec_hash) = 64", name="spec_hash_sha256"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    metric_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: SHA-256 over the metric's declared spec *and* its implementation source.
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pinned_at = timestamp_column(server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Failure diagnosis (v0.6.0)
# ---------------------------------------------------------------------------


class Diagnosis(Base):
    """One case's stored diagnosis: the verdict, its localisation bound, and
    the evidence graph under it.

    One row per diagnosed case. A deterministic refresh rewrites the
    deterministic findings; a model attribution replaces the model ones.
    ``rejected_claims`` keeps what the evidence check refused — a rejected
    model assertion must stay auditable rather than vanish, because the
    refusal *is* the finding about that claim. ``provenance`` records the
    attributor's model configuration and prompt version whenever the model
    stage ran, mirroring how judge scores record theirs.
    """

    __tablename__ = "diagnoses"
    __table_args__ = (
        UniqueConstraint("run_case_id", name="uq_diagnoses_run_case"),
        Index("ix_diagnoses_run_id", "run_id"),
        CheckConstraint("verdict IN ('diagnosed','inconclusive')", name="verdict_valid"),
        CheckConstraint("localisation IN ('internal','partial','none')", name="localisation_valid"),
        CheckConstraint("source IN ('deterministic','model')", name="source_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    run_case_id: Mapped[str] = mapped_column(
        ForeignKey("run_cases.id", ondelete="CASCADE"), nullable=False
    )
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    localisation: Mapped[str] = mapped_column(String(16), nullable=False)
    level: Mapped[str] = mapped_column(String(4), nullable=False, default="L0")
    #: Which stage wrote findings last; both stages' findings can coexist.
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="deterministic")
    missing_evidence: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    rejected_claims: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    provenance: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    findings: Mapped[list[DiagnosisFinding]] = relationship(
        back_populates="diagnosis", cascade="all, delete-orphan", order_by="DiagnosisFinding.rank_"
    )


class DiagnosisFinding(Base):
    """One ranked claim about one case: kind, confidence, suspects.

    ``rank`` is the position within its source stage's ordering (the pure
    ranker's order for deterministic findings; the attributor's returned
    order for model ones), so reading a diagnosis back is deterministic.
    """

    __tablename__ = "diagnosis_findings"
    __table_args__ = (
        Index("ix_diagnosis_findings_diagnosis_id_rank", "diagnosis_id", "rank"),
        CheckConstraint("confidence IN ('high','medium','low')", name="confidence_valid"),
        CheckConstraint("source IN ('deterministic','model')", name="source_valid"),
        CheckConstraint("rank >= 0", name="rank_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    diagnosis_id: Mapped[str] = mapped_column(
        ForeignKey("diagnoses.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    cluster: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[str] = mapped_column(String(8), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_check: Mapped[str | None] = mapped_column(Text, nullable=True)
    suspects: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, nullable=False, default=list)
    rank_: Mapped[int] = mapped_column("rank", Integer, nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    diagnosis: Mapped[Diagnosis] = relationship(back_populates="findings")
    evidence: Mapped[list[DiagnosisEvidence]] = relationship(
        back_populates="finding", cascade="all, delete-orphan"
    )


class DiagnosisEvidence(Base):
    """One evidence reference from a finding to a stored row.

    ``ref_type`` selects the table: ``span`` (a span of the case's trace),
    ``score`` (one of the case's score rows) or ``case`` (the case row
    itself). Resolvability is enforced at write time by the diagnosis
    service — a reference that does not resolve is rejected before insert,
    never stored (roadmap criterion 1) — so this table can be read as a
    promise: every row here pointed at a real row when it was written.
    """

    __tablename__ = "diagnosis_evidence"
    __table_args__ = (
        UniqueConstraint(
            "finding_id", "ref_type", "ref_id", name="uq_diagnosis_evidence_finding_ref"
        ),
        CheckConstraint("ref_type IN ('span','score','case')", name="ref_type_valid"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    finding_id: Mapped[str] = mapped_column(
        ForeignKey("diagnosis_findings.id", ondelete="CASCADE"), nullable=False
    )
    ref_type: Mapped[str] = mapped_column(String(8), nullable=False)
    ref_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    finding: Mapped[DiagnosisFinding] = relationship(back_populates="evidence")


class Prompt(Base):
    """A named, versioned prompt template (v0.7.0, M10).

    The prompt *body* lives on version rows and is immutable once written;
    this row is only the stable name bookkeeping (unique per project).
    System prompts shipped in code (judge rubrics, diagnosis attribution)
    keep their code-level version constants — provenance strings already
    record them — and operators mirror bodies here when they want them
    under change control.
    """

    __tablename__ = "prompts"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_prompts_project_name"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    versions: Mapped[list[PromptVersion]] = relationship(
        back_populates="prompt", cascade="all, delete-orphan", order_by="PromptVersion.version"
    )
    aliases: Mapped[list[PromptAlias]] = relationship(
        back_populates="prompt", cascade="all, delete-orphan"
    )


class PromptVersion(Base):
    """One immutable body of a prompt, numbered per prompt from 1."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("prompt_id", "version", name="uq_prompt_versions_prompt_version"),
        Index("ix_prompt_versions_prompt_id_version", "prompt_id", "version"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    prompt_id: Mapped[str] = mapped_column(
        ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    #: Generation parameters that belong with this body (temperature, ...).
    params: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    prompt: Mapped[Prompt] = relationship(back_populates="versions")


class PromptAlias(Base):
    """A movable name -> version pointer (``prod`` -> version 3).

    Moving an alias is the promotion act: clients resolve the alias, pin
    what they got, and never see a half-moved pointer.
    """

    __tablename__ = "prompt_aliases"
    __table_args__ = (
        UniqueConstraint("prompt_id", "alias", name="uq_prompt_aliases_prompt_alias"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    prompt_id: Mapped[str] = mapped_column(
        ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False
    )
    alias: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version_id: Mapped[str] = mapped_column(
        ForeignKey("prompt_versions.id", ondelete="CASCADE"), nullable=False
    )
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    prompt: Mapped[Prompt] = relationship(back_populates="aliases")
    prompt_version: Mapped[PromptVersion] = relationship()


class ConfigVersion(Base):
    """A named configuration, versioned like prompt bodies (v0.7.0, M10).

    ``kind`` groups consumers (``judge``, ``gate``, ``run``); ``payload``
    is that consumer's own JSON shape. The registry stores and versions
    payloads; interpreting them stays with the consumer.
    """

    __tablename__ = "config_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "kind", "name", "version", name="uq_config_versions_project_kind_name"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    created_at = timestamp_column(server_default=func.now(), nullable=False)


class Baseline(Base):
    """A named pointer to a run promoted as the project's reference (v0.7.0, M11).

    The regression gate compares candidates against a baseline run.
    Promotion is an explicit operator act, so the name lives in its own
    row rather than as a flag on the run: a run is a measurement (mutable
    history), a baseline is a decision (stable until deliberately moved).
    One name per project; the row dies with its run.
    """

    __tablename__ = "baselines"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_baselines_project_name"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Alert rules and webhook deliveries (v0.8.1, #7)
# ---------------------------------------------------------------------------


class AlertRule(Base):
    """A threshold rule over a project window, delivered as a signed webhook.

    The signing secret is sealed at rest (AES-GCM via ``core.crypto``, bound
    to this row's id) and never returned after creation; deliveries prove
    authenticity with ``X-Tracelab-Signature: sha256=<hmac>`` over the exact
    request bytes. One row per rule; firing history lives on deliveries, so
    idempotency per window is a unique constraint, not a hope.
    """

    __tablename__ = "alert_rules"
    __table_args__ = (
        Index("ix_alert_rules_project_id", "project_id"),
        CheckConstraint(
            "metric_kind IN ('error_rate','p95_latency','spend','score_avg')",
            name="metric_kind_valid",
        ),
        CheckConstraint("comparator IN ('gt','gte','lt','lte')", name="comparator_valid"),
        CheckConstraint("window_minutes >= 1", name="window_positive"),
        CheckConstraint(
            "metric_kind != 'score_avg' OR metric_name IS NOT NULL",
            name="score_avg_has_metric",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    metric_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    comparator: Mapped[str] = mapped_column(String(4), nullable=False)
    threshold: Mapped[float] = mapped_column(Numeric(14, 6), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    webhook_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    secret_key_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_fired_at = timestamp_column(nullable=True)
    created_at = timestamp_column(server_default=func.now(), nullable=False)
    updated_at = timestamp_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    deliveries: Mapped[list[AlertDelivery]] = relationship(
        back_populates="rule", cascade="all, delete-orphan"
    )


class AlertDelivery(Base):
    """One webhook delivery attempt-set for one rule and window.

    ``(rule_id, window_start, kind)`` is unique: evaluating a rule twice in
    the same window cannot page twice (#7 acceptance). ``kind='test'`` rows
    are operator test-fires and never consume the window's alert slot.
    """

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "rule_id", "window_start", "kind", name="uq_alert_deliveries_rule_window_kind"
        ),
        Index("ix_alert_deliveries_project_created", "project_id", "created_at"),
        CheckConstraint("kind IN ('alert','test')", name="kind_valid"),
        CheckConstraint("status IN ('delivered','failed')", name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    rule_id: Mapped[str] = mapped_column(
        ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    window_start = timestamp_column(nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(14, 6), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    fired_at = timestamp_column(server_default=func.now(), nullable=False)
    created_at = timestamp_column(server_default=func.now(), nullable=False)

    rule: Mapped[AlertRule] = relationship(back_populates="deliveries")
