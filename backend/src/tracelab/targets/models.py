"""Target registry: the system under test, and its probe history."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracelab.db.base import Base


class Target(Base):
    """An agentic system TraceLab can call.

    `secret_ref` names an environment variable; the credential itself is never
    stored (SECURITY_MODEL.md section 6). `architecture` holds the user's
    description of the system (components and their roles) which the failure
    ranker uses as a *vocabulary* - never as evidence on its own.
    """

    __tablename__ = "targets"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="http")
    endpoint_url: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False, default="POST")
    auth_mode: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    auth_header: Mapped[str] = mapped_column(Text, nullable=False, default="Authorization")
    secret_ref: Mapped[str | None] = mapped_column(Text)
    architecture: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    response_config: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    declared_level: Mapped[str | None] = mapped_column(Text)
    observed_level: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("project_id", "name", name="targets_project_name_key"),
        CheckConstraint("kind IN ('http')", name="kind_values"),
        CheckConstraint("method IN ('POST','GET','PUT')", name="method_values"),
        CheckConstraint("auth_mode IN ('none','bearer','header')", name="auth_mode_values"),
        CheckConstraint(
            "declared_level IS NULL OR declared_level IN ('L0','L1','L2')",
            name="declared_level_values",
        ),
        CheckConstraint(
            "observed_level IS NULL OR observed_level IN ('L0','L1','L2')",
            name="observed_level_values",
        ),
        CheckConstraint("endpoint_url ~* '^https?://'", name="endpoint_scheme"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="targets_project_fk",
        ),
    )


class TargetProbe(Base):
    """One connectivity probe. History, not mutable state, so a run can say
    whether the target was known-good at the time."""

    __tablename__ = "target_probes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str] = mapped_column(
        Text, ForeignKey("targets.id", ondelete="CASCADE"), nullable=False
    )
    ok: Mapped[bool] = mapped_column(nullable=False)
    http_status: Mapped[int | None] = mapped_column()
    latency_ms: Mapped[float | None] = mapped_column()
    level: Mapped[str | None] = mapped_column(Text)
    error: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    evidence: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("target_probes_target_time_idx", "target_id", "created_at"),)
