"""spans.component_id: the graph identity a span declares

The architecture graph of v0.4.0 is built from observed spans, and a graph needs
node identity. ``tracelab.component.id`` (or, for OpenTelemetry's own conventions,
the agent name) is that identity; this column stores the reading so a report can
join a span to a declared component with an index instead of parsing JSON.

NULL means the span did not say which component it came from. The graph still
includes such spans, grouped by name and flagged ``inferred``: a graph that quietly
dropped the spans it could not attribute would look more complete than the
evidence is, which is the failure mode this release exists to prevent.

Existing rows get NULL for the same reason: they were captured before anything
looked for a component id, and a backfill would have to guess.

Revision ID: 0007_span_component_id
Revises: 0006_run_case_trace_id
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0007_span_component_id"
down_revision: str | None = "0006_run_case_trace_id"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("spans") as batch:
        batch.add_column(sa.Column("component_id", sa.String(length=128), nullable=True))
        batch.create_index("ix_spans_component_id", ["component_id"])


def downgrade() -> None:
    with op.batch_alter_table("spans") as batch:
        batch.drop_index("ix_spans_component_id")
        batch.drop_column("component_id")
