"""baselines: named pointers to promoted reference runs

v0.7.0 (M11). The regression gate compares a candidate run against a
baseline run; promotion is an explicit operator act, so the name lives in
its own row (one per project) rather than as a flag on the run, which is
a measurement and must stay immutable history.

Revision ID: 0011_baselines
Revises: 0010_diagnoses
Created: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0011_baselines"
down_revision: str | None = "0010_diagnoses"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "baselines",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_baselines_project_name"),
    )


def downgrade() -> None:
    op.drop_table("baselines")
