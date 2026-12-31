"""diagnoses, diagnosis_findings, diagnosis_evidence: stored failure diagnoses

v0.6.0 (M13). When a case fails, the diagnosis engine names the likeliest
cause with evidence that resolves to stored rows — or says inconclusive.
Findings are normalised so each evidence reference is its own row
(``diagnosis_evidence``), which is what makes "every finding carries at
least one resolvable reference" checkable at write time instead of being a
hope about a JSON blob. One diagnosis per case; a deterministic refresh
rewrites deterministic findings, a model attribution replaces model ones,
and rejected model claims are kept on the diagnosis row for audit.

Revision ID: 0010_diagnoses
Revises: 0009_human_labels
Created: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_diagnoses"
down_revision: str | None = "0009_human_labels"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "diagnoses",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("run_case_id", sa.String(length=64), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("localisation", sa.String(length=16), nullable=False),
        sa.Column("level", sa.String(length=4), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("missing_evidence", JSON_TYPE, nullable=False),
        sa.Column("rejected_claims", JSON_TYPE, nullable=False),
        sa.Column("provenance", JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("verdict IN ('diagnosed','inconclusive')", name="verdict_valid"),
        sa.CheckConstraint(
            "localisation IN ('internal','partial','none')", name="localisation_valid"
        ),
        sa.CheckConstraint("source IN ('deterministic','model')", name="source_valid"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_case_id"], ["run_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_case_id", name="uq_diagnoses_run_case"),
    )
    op.create_index("ix_diagnoses_run_id", "diagnoses", ["run_id"], unique=False)
    op.create_table(
        "diagnosis_findings",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("diagnosis_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("cluster", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.String(length=8), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("suggested_check", sa.Text(), nullable=True),
        sa.Column("suspects", JSON_TYPE, nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("confidence IN ('high','medium','low')", name="confidence_valid"),
        sa.CheckConstraint("source IN ('deterministic','model')", name="source_valid"),
        sa.CheckConstraint("rank >= 0", name="rank_non_negative"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["diagnosis_id"], ["diagnoses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_diagnosis_findings_diagnosis_id_rank",
        "diagnosis_findings",
        ["diagnosis_id", "rank"],
        unique=False,
    )
    op.create_table(
        "diagnosis_evidence",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("finding_id", sa.String(length=64), nullable=False),
        sa.Column("ref_type", sa.String(length=8), nullable=False),
        sa.Column("ref_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ref_type IN ('span','score','case')", name="ref_type_valid"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["finding_id"], ["diagnosis_findings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "finding_id", "ref_type", "ref_id", name="uq_diagnosis_evidence_finding_ref"
        ),
    )


def downgrade() -> None:
    op.drop_table("diagnosis_evidence")
    op.drop_index("ix_diagnosis_findings_diagnosis_id_rank", table_name="diagnosis_findings")
    op.drop_table("diagnosis_findings")
    op.drop_index("ix_diagnoses_run_id", table_name="diagnoses")
    op.drop_table("diagnoses")
