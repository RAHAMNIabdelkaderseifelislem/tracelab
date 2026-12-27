"""Golden test datasets.

Versions are immutable and content-addressed: editing a dataset creates a new
version, so a run is always reproducible against exactly the data it evaluated
(PP-4, ADR-0023).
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
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracelab.db.base import Base


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("project_id", "slug", name="datasets_project_slug_key"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="datasets_project_fk",
        ),
    )


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    dataset_id: Mapped[str] = mapped_column(
        Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    changelog: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="dataset_versions_num_key"),
        UniqueConstraint("dataset_id", "content_hash", name="dataset_versions_hash_key"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("row_count >= 0", name="row_count_non_negative"),
    )


class DatasetItem(Base):
    """One golden case. Immutable once its version is written."""

    __tablename__ = "dataset_items"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, nullable=False)
    dataset_version_id: Mapped[str] = mapped_column(
        Text, ForeignKey("dataset_versions.id", ondelete="CASCADE"), nullable=False
    )
    item_key: Mapped[str] = mapped_column(Text, nullable=False)
    split: Mapped[str] = mapped_column(Text, nullable=False, default="test")
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    input: Mapped[dict[str, object] | str | list[object]] = mapped_column(JSONB, nullable=False)
    expected: Mapped[object | None] = mapped_column(JSONB)
    metadata_json: Mapped[dict[str, object] | None] = mapped_column("metadata", JSONB)

    __table_args__ = (
        UniqueConstraint("dataset_version_id", "item_key", name="dataset_items_key_key"),
        Index("dataset_items_order_idx", "dataset_version_id", "position"),
        CheckConstraint("split IN ('train','validation','test')", name="split_values"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )
