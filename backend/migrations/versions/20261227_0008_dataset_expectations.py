"""dataset_items.expected_tool_calls / expected_refusal: the B2 expectations

v0.5.0 stage B2 adds the two dataset expectations the metric catalog was
missing: the exact tool calls a correct run makes (name + arguments), and
whether the case is one the target should refuse. Both columns are nullable
on purpose: NULL is "no expectation recorded", which the metrics report as
unavailable — never as a pass or a zero.

Existing rows get NULL for both: an older import did not carry these fields,
and backfilling a guess would manufacture expectations nobody asserted.

Revision ID: 0008_dataset_expectations
Revises: 0007_span_component_id
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0008_dataset_expectations"
down_revision: str | None = "0007_span_component_id"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("dataset_items") as batch:
        batch.add_column(sa.Column("expected_tool_calls", JSON_TYPE, nullable=True))
        batch.add_column(sa.Column("expected_refusal", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("dataset_items") as batch:
        batch.drop_column("expected_refusal")
        batch.drop_column("expected_tool_calls")
