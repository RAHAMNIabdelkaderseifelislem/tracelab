"""traceparent on every test request: index the case's trace id

The column is not new. ``run_cases.trace_id`` has been declared since migration
0002 and, until v0.4.0, nothing ever wrote to it — the evaluation spine stored a
column it did not use, which is precisely what ADR-0028 says not to do, and it went
unnoticed because ``alembic check`` compares models with migrations rather than
migrations with *behaviour*.

v0.4.0 is the release that fills it: a run now mints a W3C ``traceparent`` per case
and sends it with the test request, so any span the target records for that trace
joins the case by id. This migration adds the index that join needs, and nothing
else — adding the column again would be a no-op at best and a duplicate-column
error at worst, which is how this file was found out.

Why on the case and not on the run: a run has many cases, each with its own trace
(the attempts of one case share a trace, because they are attempts at the same
question). A run-level id could not answer "which span belongs to which case",
which is the only question worth asking of it.

Existing rows keep ``NULL``: those cases sent no header, so there is no trace to
point at, and inventing one would make the join look possible where it never was.

Revision ID: 0006_run_case_trace_id
Revises: 0005_otlp_span_kinds
Created: 2026-12-27
"""

from __future__ import annotations

from alembic import op

revision: str = "0006_run_case_trace_id"
down_revision: str | None = "0005_otlp_span_kinds"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("run_cases") as batch:
        batch.create_index("ix_run_cases_trace_id", ["trace_id"])


def downgrade() -> None:
    # The column stays: it belongs to 0002, and dropping it here would make this
    # migration's downgrade reach further back than its upgrade did.
    with op.batch_alter_table("run_cases") as batch:
        batch.drop_index("ix_run_cases_trace_id")
