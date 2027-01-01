"""alert rules and webhook deliveries (v0.8.1, #7)

- ``alert_rules``: per-project threshold rules over a rolling window
  (error rate, p95 latency, spend, or a named score average), delivered to
  a webhook URL with an HMAC-SHA256 signature. The signing secret is sealed
  at rest (ciphertext/nonce/key id, like credentials) and never readable
  through the API after creation.
- ``alert_deliveries``: one row per (rule, window, kind). The unique
  constraint is what makes evaluation idempotent per window — re-running
  the evaluator inside a window that already fired is a no-op.

Revision ID: 0017_alerts
Revises: 0016_case_score_turn_unique
Created: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017_alerts"
down_revision: str | None = "0016_case_score_turn_unique"
branch_labels: str | None = None
depends_on: str | None = None

_TS = sa.DateTime(timezone=True)

#: Same JSON variant the models declare (see 0002) so ``alembic check`` is
#: clean on PostgreSQL as well as SQLite.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "alert_rules",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("metric_kind", sa.String(length=16), nullable=False),
        sa.Column("metric_name", sa.String(length=128), nullable=True),
        sa.Column("comparator", sa.String(length=4), nullable=False),
        sa.Column("threshold", sa.Numeric(14, 6), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False),
        sa.Column("webhook_url", sa.String(length=2048), nullable=False),
        sa.Column("secret_ciphertext", sa.Text(), nullable=True),
        sa.Column("secret_nonce", sa.String(length=64), nullable=True),
        sa.Column("secret_key_id", sa.String(length=32), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_fired_at", _TS, nullable=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "metric_kind IN ('error_rate','p95_latency','spend','score_avg')",
            name="metric_kind_valid",
        ),
        sa.CheckConstraint("comparator IN ('gt','gte','lt','lte')", name="comparator_valid"),
        sa.CheckConstraint("window_minutes >= 1", name="window_positive"),
        sa.CheckConstraint(
            "metric_kind != 'score_avg' OR metric_name IS NOT NULL",
            name="score_avg_has_metric",
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_rules_project_id", "alert_rules", ["project_id"])

    op.create_table(
        "alert_deliveries",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("window_start", _TS, nullable=False),
        sa.Column("value", sa.Numeric(14, 6), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("payload", JSON_TYPE, nullable=False),
        sa.Column("fired_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('alert','test')", name="kind_valid"),
        sa.CheckConstraint("status IN ('delivered','failed')", name="status_valid"),
        sa.CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["alert_rules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "rule_id", "window_start", "kind", name="uq_alert_deliveries_rule_window_kind"
        ),
    )
    op.create_index(
        "ix_alert_deliveries_project_created", "alert_deliveries", ["project_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_table("alert_deliveries")
    op.drop_table("alert_rules")
