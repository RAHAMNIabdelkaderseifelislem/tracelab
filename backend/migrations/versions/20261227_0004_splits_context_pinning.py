"""dataset splits, promotion provenance, retrieved context, metric pinning

Five additions, all of them consequences of a specific requirement rather than
schema tidying:

* ``dataset_versions.report`` — the import report. Duplicate lines are dropped
  (PR-M08-08), and a version whose item count is lower than its file must be able
  to say why years later, so the finding is stored with the version.
* ``dataset_versions.split_config`` + ``dataset_items.split`` — dev/holdout split
  assignment by seed (PR-M08-06). The seed is kept so the assignment can be
  re-derived and shown to be deterministic; the per-item value is kept so a run can
  filter with an index instead of recomputing hashes.
* ``dataset_items.expected_context`` — what a correct answer should have been
  grounded in. Retrieval metrics cannot infer it from watching the target
  (PR-M07-03).
* ``dataset_items.source_trace_id`` — provenance for a promoted production trace
  (PR-M08-07).
* ``run_cases.context`` — the documents the target said it retrieved. Empty means
  "not revealed", which is why the retrieval metrics are unavailable rather than
  zero when a target reports none.
* ``evaluator_versions`` — the pinning table behind PR-M07-01: a metric id and
  version map to a fingerprint of their implementation, so re-publishing the same
  pair with different logic is a 409 instead of a silent redefinition.

Existing rows get ``report = '{}'``, ``expected_context = '[]'``, ``split = NULL``
and ``context = '[]'``: the honest answer for "this predates the column" is "nothing
was recorded", and every one of these fields means exactly that when empty.

Revision ID: 0004_splits_context_pinning
Revises: 0003_run_case_level
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_splits_context_pinning"
down_revision: str | None = "0003_run_case_level"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("dataset_versions") as batch:
        batch.add_column(
            sa.Column("report", JSON_TYPE, nullable=False, server_default=sa.text("'{}'"))
        )
        batch.add_column(sa.Column("split_config", JSON_TYPE, nullable=True))

    with op.batch_alter_table("dataset_items") as batch:
        batch.add_column(
            sa.Column("expected_context", JSON_TYPE, nullable=False, server_default=sa.text("'[]'"))
        )
        batch.add_column(sa.Column("split", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("source_trace_id", sa.String(length=64), nullable=True))

    with op.batch_alter_table("run_cases") as batch:
        batch.add_column(
            sa.Column("context", JSON_TYPE, nullable=False, server_default=sa.text("'[]'"))
        )

    op.create_table(
        "evaluator_versions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("metric_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "pinned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "length(spec_hash) = 64", name=op.f("ck_evaluator_versions_spec_hash_sha256")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluator_versions")),
        sa.UniqueConstraint(
            "metric_id", "version", name=op.f("uq_evaluator_versions_metric_version")
        ),
    )
    op.create_index(
        op.f("ix_evaluator_versions_metric_id"), "evaluator_versions", ["metric_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_evaluator_versions_metric_id"), table_name="evaluator_versions")
    op.drop_table("evaluator_versions")

    with op.batch_alter_table("run_cases") as batch:
        batch.drop_column("context")

    with op.batch_alter_table("dataset_items") as batch:
        batch.drop_column("source_trace_id")
        batch.drop_column("split")
        batch.drop_column("expected_context")

    with op.batch_alter_table("dataset_versions") as batch:
        batch.drop_column("split_config")
        batch.drop_column("report")
