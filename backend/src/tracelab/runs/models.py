"""Runs: executing a golden dataset against a target, and the evidence produced.

Three tables carry the product's core promise:

* `runs`          what was executed, at which observability level
* `run_cases`     one row per golden case: output, error, latency, evidence
* `run_scores`    one row per selected metric, where a value is either measured
                  or explicitly unavailable (never zero - PP-10)
* `case_findings` the ranked components most likely at fault, per failing case
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracelab.db.base import Base

CASE_STATUSES = ("pass", "fail", "error", "unknown")
RUN_STATUSES = (
    "queued",
    "running",
    "completed",
    "completed_with_errors",
    "failed",
    "cancelled",
)


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str] = mapped_column(
        Text, ForeignKey("targets.id", ondelete="CASCADE"), nullable=False
    )
    dataset_version_id: Mapped[str] = mapped_column(
        Text, ForeignKey("dataset_versions.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    observability_level: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    config: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unknown_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mean_score: Mapped[float | None] = mapped_column(Numeric(6, 5))
    summary: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("runs_project_time_idx", "project_id", "created_at"),
        CheckConstraint(
            "status IN ('queued','running','completed','completed_with_errors','failed',"
            "'cancelled')",
            name="status_values",
        ),
        CheckConstraint(
            "observability_level IS NULL OR observability_level IN ('L0','L1','L2')",
            name="level_values",
        ),
        CheckConstraint(
            "completed_cases >= 0 AND completed_cases <= case_count", name="case_counts_sane"
        ),
        CheckConstraint(
            "mean_score IS NULL OR (mean_score >= 0 AND mean_score <= 1)", name="mean_score_range"
        ),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="runs_project_fk",
        ),
    )


class RunCase(Base):
    """One golden case executed against the target."""

    __tablename__ = "run_cases"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    dataset_item_id: Mapped[str] = mapped_column(
        Text, ForeignKey("dataset_items.id", ondelete="RESTRICT"), nullable=False
    )
    case_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False, default="L0")
    output: Mapped[object | None] = mapped_column(JSONB)
    raw_response: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    latency_ms: Mapped[float | None] = mapped_column(Numeric(12, 3))
    http_status: Mapped[int | None] = mapped_column(Integer)
    evidence: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("run_id", "case_key", name="run_cases_run_case_key"),
        Index("run_cases_run_status_idx", "run_id", "status"),
        CheckConstraint("status IN ('pass','fail','error','unknown')", name="status_values"),
        CheckConstraint("level IN ('L0','L1','L2')", name="level_values"),
    )


class RunScore(Base):
    """A metric result. `value` is NULL exactly when the metric is unavailable,
    and then `unavailable_reason` explains why - never a zero, never a pass."""

    __tablename__ = "run_scores"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    run_case_id: Mapped[str] = mapped_column(
        Text, ForeignKey("run_cases.id", ondelete="CASCADE"), nullable=False
    )
    metric_id: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(6, 5))
    passed: Mapped[bool | None] = mapped_column()
    reason: Mapped[str | None] = mapped_column(Text)
    unavailable_reason: Mapped[str | None] = mapped_column(Text)
    required_level: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("run_case_id", "metric_id", name="run_scores_case_metric_key"),
        CheckConstraint("value IS NULL OR (value >= 0 AND value <= 1)", name="value_range"),
        # The invariant that makes "unknown" honest.
        CheckConstraint(
            "(value IS NULL AND unavailable_reason IS NOT NULL) OR "
            "(value IS NOT NULL AND unavailable_reason IS NULL)",
            name="unknown_has_reason",
        ),
    )


class CaseFinding(Base):
    """A ranked hypothesis about what is at fault for one failing case.

    `component` is a vocabulary entry (target, auth, contract, output, latency,
    case input, network) or a declared architecture component at L1+. Evidence
    entries are typed references so the UI can link them.
    """

    __tablename__ = "case_findings"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    run_case_id: Mapped[str] = mapped_column(
        Text, ForeignKey("run_cases.id", ondelete="CASCADE"), nullable=False
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    component: Mapped[str] = mapped_column(Text, nullable=False)
    component_kind: Mapped[str] = mapped_column(Text, nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[object]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("run_case_id", "rank", name="case_findings_rank_key"),
        CheckConstraint("rank >= 1", name="rank_positive"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        Index("case_findings_case_idx", "run_case_id", "rank"),
    )
