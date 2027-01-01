"""Restore server defaults on timestamp columns (repair of 0009/0010)

Migrations 0009 (``human_labels``) and 0010 (``diagnoses``,
``diagnosis_findings``, ``diagnosis_evidence``) created NOT NULL
``created_at``/``updated_at`` columns without the ``DEFAULT
CURRENT_TIMESTAMP`` the models declare as ``server_default=func.now()``.
Application inserts omit those columns and rely on the default, so on
migrated databases they fail NOT NULL — while every test (``create_all``
schemas carry the model DDL, defaults included) stayed green. The
migration gate now compares server defaults model-vs-migrated, so this
class of drift fails CI instead of shipping.

Batch mode recreates tables on SQLite (which cannot ALTER COLUMN SET
DEFAULT) and degrades to plain ALTER on PostgreSQL.

Revision ID: 0013_timestamp_defaults
Revises: 0012_prompts
Created: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0013_timestamp_defaults"
down_revision: str | None = "0012_prompts"
branch_labels: str | None = None
depends_on: str | None = None

#: (table, column) pairs the models declare with server_default=func.now()
#: that 0009/0010 created bare. Verified by scripts/check_migrations.py.
_COLUMNS: list[tuple[str, str]] = [
    ("human_labels", "created_at"),
    ("human_labels", "updated_at"),
    ("diagnoses", "created_at"),
    ("diagnoses", "updated_at"),
    ("diagnosis_findings", "created_at"),
    ("diagnosis_evidence", "created_at"),
]


def upgrade() -> None:
    for table, column in _COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, server_default=sa.func.now())


def downgrade() -> None:
    for table, column in _COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, server_default=None)
