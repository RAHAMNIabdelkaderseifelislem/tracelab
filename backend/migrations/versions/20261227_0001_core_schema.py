"""core schema: tenancy, telemetry and jobs

The v0.2.0 table set, and nothing else (ADR-0028). Eight tables:

    organizations -> workspaces -> projects -> api_keys
                                     +-> traces -> spans
                                     +-> scores
                                     +-> jobs

Written by hand rather than pasted from autogenerate so the reversible half is
reviewable and the JSON column renders portably. ``tracelab-db check`` proves
this file and the models agree: it runs ``alembic upgrade head``, then
``alembic check`` (a diff means the models changed without a migration), then
``alembic downgrade base`` and asserts the schema is empty again.

Revision ID: 0001_core_schema
Revises:
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_core_schema"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None

#: JSONB on PostgreSQL (indexable, operators) and JSON elsewhere. The wire
#: contract is identical; CI runs the suite on both so the difference cannot
#: rot into a surprise.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("slug", name=op.f("uq_organizations_slug")),
    )

    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_workspaces_org_id")
        ),
        sa.UniqueConstraint("org_id", "slug", name="uq_workspaces_org_id_slug"),
    )

    op.create_table(
        "projects",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_projects_org_id")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            ondelete="CASCADE",
            name=op.f("fk_projects_workspace_id"),
        ),
        sa.UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_id_slug"),
    )
    op.create_index("ix_projects_org_id", "projects", ["org_id"])

    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_api_keys_org_id")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_api_keys_project_id")
        ),
        sa.UniqueConstraint("secret_hash", name=op.f("uq_api_keys_secret_hash")),
    )
    op.create_index("ix_api_keys_prefix", "api_keys", ["prefix"])

    op.create_table(
        "traces",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=True),
        sa.Column("user_id", sa.String(128), nullable=True),
        sa.Column("tags", JSON_TYPE, nullable=False),
        sa.Column("metadata", JSON_TYPE, nullable=True),
        sa.Column("input", JSON_TYPE, nullable=True),
        sa.Column("output", JSON_TYPE, nullable=True),
        sa.Column("release", sa.String(128), nullable=True),
        sa.Column("environment", sa.String(64), nullable=True),
        sa.Column("bookmarked", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_traces_org_id")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_traces_project_id")
        ),
        sa.CheckConstraint("status IN ('ok','error')", name=op.f("ck_traces_status_valid")),
    )
    op.create_index("ix_traces_project_id_timestamp", "traces", ["project_id", "timestamp"])
    op.create_index("ix_traces_session_id", "traces", ["session_id"])

    op.create_table(
        "spans",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("parent_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Numeric(14, 3), nullable=True),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("input", JSON_TYPE, nullable=True),
        sa.Column("output", JSON_TYPE, nullable=True),
        sa.Column("usage", JSON_TYPE, nullable=True),
        sa.Column("cost_usd", sa.Numeric(16, 8), nullable=True),
        sa.Column("attributes", JSON_TYPE, nullable=True),
        sa.Column("error", JSON_TYPE, nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_spans_org_id")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_spans_project_id")
        ),
        sa.ForeignKeyConstraint(
            ["trace_id"], ["traces.id"], ondelete="CASCADE", name=op.f("fk_spans_trace_id")
        ),
        sa.CheckConstraint(
            "type IN ('llm','tool','retriever','agent','chain','embedding','event')",
            name=op.f("ck_spans_type_valid"),
        ),
        sa.CheckConstraint("status IN ('ok','error','unset')", name=op.f("ck_spans_status_valid")),
        sa.CheckConstraint(
            "cost_usd IS NULL OR cost_usd >= 0", name=op.f("ck_spans_cost_non_negative")
        ),
    )
    op.create_index("ix_spans_trace_id_start_time", "spans", ["trace_id", "start_time"])

    op.create_table(
        "scores",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("span_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("value", sa.Numeric(6, 5), nullable=False),
        sa.Column("data_type", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("evaluator_id", sa.String(128), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_scores_org_id")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=op.f("fk_scores_project_id")
        ),
        sa.ForeignKeyConstraint(
            ["trace_id"], ["traces.id"], ondelete="CASCADE", name=op.f("fk_scores_trace_id")
        ),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_scores_idempotency_key")),
        sa.CheckConstraint("value >= 0 AND value <= 1", name=op.f("ck_scores_value_in_range")),
        sa.CheckConstraint(
            "data_type IN ('numeric','boolean','categorical')",
            name=op.f("ck_scores_data_type_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('api','evaluator','human')", name=op.f("ck_scores_source_valid")
        ),
    )
    op.create_index("ix_scores_project_id_trace_id", "scores", ["project_id", "trace_id"])
    op.create_index("ix_scores_project_id_created_at", "scores", ["project_id", "created_at"])

    op.create_table(
        "jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("payload", JSON_TYPE, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(128), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], ondelete="CASCADE", name=op.f("fk_jobs_org_id")
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')",
            name=op.f("ck_jobs_status_valid"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_attempts_non_negative")),
    )
    op.create_index("ix_jobs_status_run_at", "jobs", ["status", "run_at"])


def downgrade() -> None:
    """Drop exactly what ``upgrade`` created, newest dependency first."""
    op.drop_index("ix_jobs_status_run_at", table_name="jobs")
    op.drop_table("jobs")

    op.drop_index("ix_scores_project_id_created_at", table_name="scores")
    op.drop_index("ix_scores_project_id_trace_id", table_name="scores")
    op.drop_table("scores")

    op.drop_index("ix_spans_trace_id_start_time", table_name="spans")
    op.drop_table("spans")

    op.drop_index("ix_traces_session_id", table_name="traces")
    op.drop_index("ix_traces_project_id_timestamp", table_name="traces")
    op.drop_table("traces")

    op.drop_index("ix_api_keys_prefix", table_name="api_keys")
    op.drop_table("api_keys")

    op.drop_index("ix_projects_org_id", table_name="projects")
    op.drop_table("projects")

    op.drop_table("workspaces")
    op.drop_table("organizations")
