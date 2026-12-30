"""human_labels: what a person scored, so a judge can be calibrated

v0.5.0 stage E. A judge score nobody checked is an opinion with a decimal
point; calibration needs the human scores to check it against, stored with
the case that was labelled, the metric it was labelled under, and who
labelled it. One label per (case, metric): re-labelling updates the row
(rater drift is visible in updated_at; a second simultaneous "truth" would
corrupt every aggregate downstream).

Revision ID: 0009_human_labels
Revises: 0008_dataset_expectations
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0009_human_labels"
down_revision: str | None = "0008_dataset_expectations"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "human_labels",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("run_case_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("label", sa.Numeric(precision=6, scale=5), nullable=False),
        sa.Column("labeler", sa.String(length=200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("label >= 0 AND label <= 1", name="label_in_range"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_case_id"], ["run_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_case_id", "metric", name="uq_human_labels_case_metric"),
    )
    op.create_index(
        "ix_human_labels_run_id_metric", "human_labels", ["run_id", "metric"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_human_labels_run_id_metric", table_name="human_labels")
    op.drop_table("human_labels")
