"""multi-turn cases + mcp connector kind (v0.8.0: M19)

- ``run_cases.session_id`` / ``run_cases.turns``: the conversation a case ran
  under and the transcript the engine drove. Both NULL on single-turn cases
  (every pre-0.8 run), so the legacy path is byte-identical.
- ``case_scores.turn_index``: NULL = conversation-level score (what gates and
  comparisons read); 0-based index for per-turn scores beside it.
- ``targets.connector_kind`` gains ``'mcp'`` (Model Context Protocol tool
  servers). SQLite cannot alter a CHECK in place, so batch mode recreates
  the table there; PostgreSQL gets a plain constraint swap via batch too.

Revision ID: 0015_multi_turn
Revises: 0014_users_audit_retention
Created: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0015_multi_turn"
down_revision: str | None = "0014_users_audit_retention"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("run_cases", sa.Column("session_id", sa.String(length=200), nullable=True))
    op.add_column("run_cases", sa.Column("turns", sa.JSON(), nullable=True))
    op.add_column("case_scores", sa.Column("turn_index", sa.Integer(), nullable=True))
    with op.batch_alter_table("targets", recreate="always") as batch:
        batch.drop_constraint("connector_kind_valid", type_="check")
        batch.create_check_constraint(
            "connector_kind_valid",
            "connector_kind IN ('http_json','openai_chat','sse_stream','mcp')",
        )


def downgrade() -> None:
    with op.batch_alter_table("targets", recreate="always") as batch:
        batch.drop_constraint("connector_kind_valid", type_="check")
        batch.create_check_constraint(
            "connector_kind_valid",
            "connector_kind IN ('http_json','openai_chat','sse_stream')",
        )
    op.drop_column("case_scores", "turn_index")
    op.drop_column("run_cases", "turns")
    op.drop_column("run_cases", "session_id")
