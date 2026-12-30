"""OTLP ingestion: five new span kinds, and the record of how we read a span

Two changes, both forced by PR-M19-10/PR-M19-15:

* ``spans.type`` gains ``memory``, ``guardrail`` and ``handoff``. The vocabulary in
  v0.1–v0.3 covered the four things a traced chain does most of the time; an
  instrumented agent also stores memory lookups, guardrail decisions and agent
  handoffs, and a span that cannot say which of those it was is not worth
  collecting. The CHECK constraint is replaced rather than dropped: the point of
  the constraint is that an unknown kind fails at write time instead of becoming a
  UI colour nobody defined.
* ``spans.attributes_meta`` — how the span's attributes were *read*: the semantic
  mapping version, which attribute names that version recognised, which it did not,
  and the OTLP details that are not ours to invent (scope name/version, call kind,
  links, dropped-counts). It is a separate column from ``attributes`` because the
  attribute map is the client's data, and a record of our reading must not be
  indistinguishable from it.

Existing rows get ``attributes_meta = NULL``. That is the honest answer: those
spans were not read by this mapping, and a backfill would invent a version number
for a reading that never happened.

Revision ID: 0005_otlp_span_kinds
Revises: 0004_splits_context_pinning
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_otlp_span_kinds"
down_revision: str | None = "0004_splits_context_pinning"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

KINDS_BEFORE = "type IN ('llm','tool','retriever','agent','chain','embedding','event')"
KINDS_AFTER = (
    "type IN ('llm','tool','retriever','agent','chain','embedding','event',"
    "'memory','guardrail','handoff')"
)


def upgrade() -> None:
    # ``recreate="always"`` is what makes the CHECK constraint change work on
    # SQLite, which cannot alter one in place; on PostgreSQL the batch emits the
    # plain ALTERs. Both paths end with the same constraint text, which
    # ``tracelab-db check`` verifies by upgrading, comparing and downgrading.
    with op.batch_alter_table("spans", recreate="always") as batch:
        batch.add_column(sa.Column("attributes_meta", JSON_TYPE, nullable=True))
        batch.drop_constraint("type_valid", type_="check")
        batch.create_check_constraint("type_valid", KINDS_AFTER)


def downgrade() -> None:
    # Spans of the new kinds cannot be stored once the constraint is back, so the
    # downgrade refuses rather than deleting them: silently dropping observability
    # data to satisfy a schema is not a migration, it is a data-loss bug.
    connection = op.get_bind()
    count = connection.execute(
        sa.text("SELECT COUNT(*) FROM spans WHERE type IN ('memory','guardrail','handoff')")
    ).scalar_one()
    if count:
        raise RuntimeError(
            f"{count} span(s) use kinds introduced in v0.4.0 "
            "(memory, guardrail, handoff); delete or re-type them before downgrading"
        )
    with op.batch_alter_table("spans", recreate="always") as batch:
        batch.drop_constraint("type_valid", type_="check")
        batch.create_check_constraint("type_valid", KINDS_BEFORE)
        batch.drop_column("attributes_meta")
