"""record the observability level of every case

``runs.level`` is the weakest case level, which is the number a report shows. But
scoring needs the level *per case* before it can be summarised: ``tools.expected``
must be unavailable for a case whose reply revealed nothing but a body, and must be
zero for a case at L1 that genuinely called no tool. Without this column the two
are indistinguishable, and the metric would have to either lie (score a blind
target as never calling tools) or abstain always (never catch a dropped tool call).

Existing rows default to ``L0``, which is the conservative answer: it says "no
evidence was recorded", which is true for rows written before the column existed.

Revision ID: 0003_run_case_level
Revises: 0002_evaluation_spine
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0003_run_case_level"
down_revision: str | None = "0002_evaluation_spine"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("run_cases") as batch:
        batch.add_column(
            sa.Column("level", sa.String(length=2), nullable=False, server_default="L0")
        )


def downgrade() -> None:
    with op.batch_alter_table("run_cases") as batch:
        batch.drop_column("level")
