"""targets, datasets and runs

The v0.3.0 evaluation spine: nine tables, added in dependency order so the
foreign keys resolve on both engines.

    credentials                        (sealed secrets, or env-var references)
    targets -> target_versions
    datasets -> dataset_versions -> dataset_items
    runs -> run_cases -> case_scores

Two constraints carry product meaning and are asserted by tests rather than
trusted to review:

* ``credentials.kind_shape`` makes ``encrypted`` and ``env_ref`` mutually
  exclusive, so a row can never be half a ciphertext and half a variable name.
* ``case_scores.unavailable_has_reason`` requires a reason whenever a score is
  NULL - a metric that could not run must never be stored as a zero.

Generated with autogenerate against a SQLite database at revision 0001, then
reviewed: the server defaults were re-rendered as ``sa.func.now()`` so
PostgreSQL gets ``now()`` and not a reflection artefact, and the reversible half
was checked by ``tracelab-db check`` (upgrade -> check -> downgrade -> upgrade).

Revision ID: 0002_evaluation_spine
Revises: 0001_core_schema
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_evaluation_spine"
down_revision: str | None = "0001_core_schema"
branch_labels: str | None = None
depends_on: str | None = None

#: JSONB on PostgreSQL (indexable, operators) and JSON elsewhere - the same
#: variant the models declare, so ``alembic check`` sees no diff on either engine.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "credentials",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("env_var", sa.String(length=128), nullable=True),
        sa.Column("ciphertext", sa.Text(), nullable=True),
        sa.Column("nonce", sa.String(length=64), nullable=True),
        sa.Column("key_id", sa.String(length=32), nullable=True),
        sa.Column("fingerprint", sa.String(length=32), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "CASE WHEN kind = 'encrypted' "
            "THEN ciphertext IS NOT NULL AND nonce IS NOT NULL "
            "AND key_id IS NOT NULL AND env_var IS NULL "
            "ELSE env_var IS NOT NULL AND ciphertext IS NULL "
            "AND nonce IS NULL END",
            name=op.f("ck_credentials_kind_shape"),
        ),
        sa.CheckConstraint(
            "kind IN ('encrypted','env_ref')", name=op.f("ck_credentials_kind_valid")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_credentials_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_credentials_project_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credentials")),
        sa.UniqueConstraint("project_id", "name", name="uq_credentials_project_id_name"),
    )
    with op.batch_alter_table("credentials", schema=None) as batch_op:
        batch_op.create_index("ix_credentials_org_id", ["org_id"], unique=False)

    op.create_table(
        "datasets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "current_version > 0", name=op.f("ck_datasets_current_version_positive")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_datasets_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name=op.f("fk_datasets_project_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
    )
    with op.batch_alter_table("datasets", schema=None) as batch_op:
        batch_op.create_index("ix_datasets_project_id", ["project_id"], unique=False)

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("source_format", sa.String(length=16), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "source_format IN ('jsonl','csv','api')",
            name=op.f("ck_dataset_versions_source_format_valid"),
        ),
        sa.CheckConstraint(
            "item_count >= 0", name=op.f("ck_dataset_versions_item_count_non_negative")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_dataset_versions_version_positive")),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_dataset_versions_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_versions")),
        sa.UniqueConstraint("dataset_id", "version", name="uq_dataset_versions_dataset_id_version"),
    )
    op.create_table(
        "targets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("connector_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "config",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column("credential_id", sa.String(length=64), nullable=True),
        sa.Column("rate_limit_per_minute", sa.Integer(), nullable=True),
        sa.Column("timeout_ms", sa.Integer(), nullable=False),
        sa.Column("budget_usd", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column(
            "declared_components",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "declared_edges",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "connector_kind IN ('http_json','openai_chat','sse_stream')",
            name=op.f("ck_targets_connector_kind_valid"),
        ),
        sa.CheckConstraint(
            "environment IN ('sandbox','dev','staging','production')",
            name=op.f("ck_targets_environment_valid"),
        ),
        sa.CheckConstraint(
            "budget_usd IS NULL OR budget_usd >= 0", name=op.f("ck_targets_budget_non_negative")
        ),
        sa.CheckConstraint("current_version > 0", name=op.f("ck_targets_current_version_positive")),
        sa.CheckConstraint(
            "rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0",
            name=op.f("ck_targets_rate_limit_positive"),
        ),
        sa.CheckConstraint("timeout_ms > 0", name=op.f("ck_targets_timeout_positive")),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            ["credentials.id"],
            name=op.f("fk_targets_credential_id"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_targets_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name=op.f("fk_targets_project_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_targets")),
        sa.UniqueConstraint("project_id", "name", name="uq_targets_project_id_name"),
    )
    with op.batch_alter_table("targets", schema=None) as batch_op:
        batch_op.create_index("ix_targets_project_id", ["project_id"], unique=False)

    op.create_table(
        "dataset_items",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_version_id", sa.String(length=64), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=True),
        sa.Column(
            "input",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "expected_output",
            JSON_TYPE,
            nullable=True,
        ),
        sa.Column(
            "expected_tools",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "expected_facts",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "tags",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("line_no > 0", name=op.f("ck_dataset_items_line_no_positive")),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name=op.f("fk_dataset_items_dataset_version_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_dataset_items_org_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_dataset_items_project_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_items")),
        sa.UniqueConstraint("dataset_version_id", "line_no", name="uq_dataset_items_version_line"),
    )
    op.create_table(
        "target_versions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column(
            "config",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column("connector_kind", sa.String(length=32), nullable=False),
        sa.Column("credential_id", sa.String(length=64), nullable=True),
        sa.Column("timeout_ms", sa.Integer(), nullable=False),
        sa.Column(
            "declared_components",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "declared_edges",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_target_versions_version_positive")),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["targets.id"],
            name=op.f("fk_target_versions_target_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_target_versions")),
        sa.UniqueConstraint("target_id", "version", name="uq_target_versions_target_id_version"),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("target_version_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_version_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "config",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "metrics",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("retries", sa.Integer(), nullable=False),
        sa.Column("cost_cap_usd", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column("confirmed_side_effects", sa.Boolean(), nullable=False),
        sa.Column("level", sa.String(length=4), nullable=False),
        sa.Column("total_cases", sa.Integer(), nullable=False),
        sa.Column("completed_cases", sa.Integer(), nullable=False),
        sa.Column("failed_cases", sa.Integer(), nullable=False),
        sa.Column("error_cases", sa.Integer(), nullable=False),
        sa.Column("total_cost_usd", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','capped')",
            name=op.f("ck_runs_status_valid"),
        ),
        sa.CheckConstraint(
            "completed_cases >= 0 AND failed_cases >= 0 AND error_cases >= 0",
            name=op.f("ck_runs_counters_non_negative"),
        ),
        sa.CheckConstraint("concurrency > 0", name=op.f("ck_runs_concurrency_positive")),
        sa.CheckConstraint(
            "cost_cap_usd IS NULL OR cost_cap_usd >= 0", name=op.f("ck_runs_cost_cap_non_negative")
        ),
        sa.CheckConstraint("retries >= 0", name=op.f("ck_runs_retries_non_negative")),
        sa.CheckConstraint("total_cases >= 0", name=op.f("ck_runs_total_cases_non_negative")),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name=op.f("fk_runs_dataset_version_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_runs_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name=op.f("fk_runs_project_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_version_id"],
            ["target_versions.id"],
            name=op.f("fk_runs_target_version_id"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_runs")),
    )
    with op.batch_alter_table("runs", schema=None) as batch_op:
        batch_op.create_index(
            "ix_runs_project_id_created_at", ["project_id", "created_at"], unique=False
        )
        batch_op.create_index("ix_runs_status", ["status"], unique=False)

    op.create_table(
        "run_cases",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_item_id", sa.String(length=64), nullable=True),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column(
            "input",
            JSON_TYPE,
            nullable=True,
        ),
        sa.Column(
            "expected_output",
            JSON_TYPE,
            nullable=True,
        ),
        sa.Column(
            "output",
            JSON_TYPE,
            nullable=True,
        ),
        sa.Column("output_text", sa.Text(), nullable=True),
        sa.Column(
            "tool_calls",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "usage",
            JSON_TYPE,
            nullable=True,
        ),
        sa.Column("latency_ms", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=16, scale=8), nullable=True),
        sa.Column("error_class", sa.String(length=48), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed','error','skipped','cancelled')",
            name=op.f("ck_run_cases_status_valid"),
        ),
        sa.CheckConstraint("attempt >= 0", name=op.f("ck_run_cases_attempt_non_negative")),
        sa.CheckConstraint(
            "cost_usd IS NULL OR cost_usd >= 0", name=op.f("ck_run_cases_cost_non_negative")
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0", name=op.f("ck_run_cases_latency_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["dataset_item_id"],
            ["dataset_items.id"],
            name=op.f("fk_run_cases_dataset_item_id"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_run_cases_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_run_cases_project_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_run_cases_run_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_run_cases")),
        sa.UniqueConstraint("run_id", "line_no", name="uq_run_cases_run_id_line_no"),
    )
    with op.batch_alter_table("run_cases", schema=None) as batch_op:
        batch_op.create_index("ix_run_cases_run_id", ["run_id"], unique=False)

    op.create_table(
        "case_scores",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("run_case_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("metric_version", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("aggregation", sa.String(length=16), nullable=False),
        sa.Column("value", sa.Numeric(precision=6, scale=5), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("threshold", sa.Numeric(precision=6, scale=5), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("unavailable_reason", sa.Text(), nullable=True),
        sa.Column(
            "provenance",
            JSON_TYPE,
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "aggregation IN ('binary','mean','majority')",
            name=op.f("ck_case_scores_aggregation_valid"),
        ),
        sa.CheckConstraint(
            "kind IN ('deterministic','model_graded')", name=op.f("ck_case_scores_kind_valid")
        ),
        sa.CheckConstraint(
            "(value IS NULL) = (unavailable_reason IS NOT NULL)",
            name=op.f("ck_case_scores_unavailable_has_reason"),
        ),
        sa.CheckConstraint(
            "value IS NULL OR (value >= 0 AND value <= 1)",
            name=op.f("ck_case_scores_value_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_case_scores_org_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_case_scores_project_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_case_id"],
            ["run_cases.id"],
            name=op.f("fk_case_scores_run_case_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_case_scores_run_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_scores")),
        sa.UniqueConstraint("run_case_id", "metric", name="uq_case_scores_run_case_id_metric"),
    )
    with op.batch_alter_table("case_scores", schema=None) as batch_op:
        batch_op.create_index("ix_case_scores_run_id_metric", ["run_id", "metric"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("case_scores", schema=None) as batch_op:
        batch_op.drop_index("ix_case_scores_run_id_metric")

    op.drop_table("case_scores")
    with op.batch_alter_table("run_cases", schema=None) as batch_op:
        batch_op.drop_index("ix_run_cases_run_id")

    op.drop_table("run_cases")
    with op.batch_alter_table("runs", schema=None) as batch_op:
        batch_op.drop_index("ix_runs_status")
        batch_op.drop_index("ix_runs_project_id_created_at")

    op.drop_table("runs")
    op.drop_table("target_versions")
    op.drop_table("dataset_items")
    with op.batch_alter_table("targets", schema=None) as batch_op:
        batch_op.drop_index("ix_targets_project_id")

    op.drop_table("targets")
    op.drop_table("dataset_versions")
    with op.batch_alter_table("datasets", schema=None) as batch_op:
        batch_op.drop_index("ix_datasets_project_id")

    op.drop_table("datasets")
    with op.batch_alter_table("credentials", schema=None) as batch_op:
        batch_op.drop_index("ix_credentials_org_id")

    op.drop_table("credentials")
