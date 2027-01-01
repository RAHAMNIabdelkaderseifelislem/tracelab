"""case score uniqueness includes turn_index (v0.8.0: multi-turn detail rows)

Migration 0015 added ``case_scores.turn_index`` but left the unique
constraint on ``(run_case_id, metric)``, so a multi-turn case's per-turn
rows collided with its conversation-level row and the case finalisation
rolled back. The constraint becomes ``(run_case_id, metric, turn_index)``
under the same name. Batch mode recreates the table on SQLite (which
cannot drop a unique constraint in place) and does a plain swap shape on
PostgreSQL.

Revision ID: 0016_case_score_turn_unique
Revises: 0015_multi_turn
Created: 2027-01-01
"""

from __future__ import annotations

from alembic import op

revision: str = "0016_case_score_turn_unique"
down_revision: str | None = "0015_multi_turn"
branch_labels: str | None = None
depends_on: str | None = None


def _swap_unique(columns: list[str]) -> None:
    """Replace the case_scores unique constraint (in place on PG, batch on SQLite)."""
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint("uq_case_scores_run_case_id_metric", "case_scores", type_="unique")
        op.create_unique_constraint("uq_case_scores_run_case_id_metric", "case_scores", columns)
        return
    with op.batch_alter_table("case_scores", recreate="always") as batch:
        batch.drop_constraint("uq_case_scores_run_case_id_metric", type_="unique")
        batch.create_unique_constraint("uq_case_scores_run_case_id_metric", columns)


def upgrade() -> None:
    _swap_unique(["run_case_id", "metric", "turn_index"])


def downgrade() -> None:
    _swap_unique(["run_case_id", "metric"])
