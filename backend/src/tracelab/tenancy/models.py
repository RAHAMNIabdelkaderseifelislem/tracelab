"""Tenancy: organizations, workspaces, projects and API keys.

Tenancy root is the organization; workspaces group projects inside it (ADR-0026,
resolving open decision D-01). Every tenant-scoped row carries `org_id`, and
children reference their parent by a composite key including it, so a row can
never be attached to another tenant even if application code is wrong (ADR-0011).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracelab.db.base import Base

KEY_SCOPES = ("read", "write", "admin")


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("slug", name="organizations_slug_key"),
        CheckConstraint("slug ~ '^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$'", name="slug_format"),
    )


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("org_id", "slug", name="workspaces_org_slug_key"),
        Index(
            "workspaces_one_default_idx",
            "org_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str] = mapped_column(
        Text, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    capture_level: Mapped[str] = mapped_column(Text, nullable=False, default="summary")
    timezone: Mapped[str] = mapped_column(Text, nullable=False, default="UTC")
    settings: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # The anchor for every composite tenancy FK in the schema.
        UniqueConstraint("id", "org_id", name="projects_id_org_key"),
        UniqueConstraint("workspace_id", "slug", name="projects_workspace_slug_key"),
        CheckConstraint(
            "capture_level IN ('metadata','summary','full')", name="capture_level_values"
        ),
    )


class ApiKey(Base):
    """A hashed credential with optional workspace/project narrowing.

    The secret half never exists at rest: only `key_hash` (SHA-256 of the full
    key) and a searchable `prefix` (ADR-0010).
    """

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True
    )
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    prefix: Mapped[str] = mapped_column(Text, nullable=False)
    key_hash: Mapped[bytes] = mapped_column(nullable=False)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("key_hash", name="api_keys_key_hash_key"),
        Index("api_keys_org_idx", "org_id"),
    )


class BootstrapState(Base):
    """Single-row marker so `bootstrap` is idempotent across restarts."""

    __tablename__ = "bootstrap_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    org_id: Mapped[str] = mapped_column(Text, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[str] = mapped_column(Text, ForeignKey("projects.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)
