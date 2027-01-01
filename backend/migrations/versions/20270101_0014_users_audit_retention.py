"""users, audit log and retention policies (v0.8.0: M16/M17)

- ``org_members`` + ``user_sessions``: people who log in with email/password
  and hold a role (viewer < annotator < admin), per ADR-0031.
- ``api_keys.role``: the same ceiling for machine keys. Existing rows become
  'admin' — they already had unrestricted access, and demoting a working
  deployment's only key would brick it. New keys minted over HTTP default to
  'viewer' instead.
- ``audit_events``: exactly one row per successful mutating /v1 request,
  attributable to a bootstrap key, an API key or a member session. No request
  bodies, no secrets — who/what/when only.
- ``retention_policies``: per-project keep-N-days windows for traces and
  runs; NULL means keep forever.
- ``targets.adversarial_authorized_*``: the ownership confirmation an
  adversarial pack demands before a run may target the system (ADR-0032).

Revision ID: 0014_users_audit_retention
Revises: 0013_timestamp_defaults
Created: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0014_users_audit_retention"
down_revision: str | None = "0013_timestamp_defaults"
branch_labels: str | None = None
depends_on: str | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "org_members",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "role", sa.String(length=16), nullable=False, server_default="viewer"
        ),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("last_login_at", _TS, nullable=True),
        sa.CheckConstraint(
            "role IN ('viewer','annotator','admin')", name="org_members_role_valid"
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_org_members_org_id", "org_members", ["org_id"])

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("member_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", _TS, nullable=False),
        sa.Column("revoked_at", _TS, nullable=True),
        sa.ForeignKeyConstraint(["member_id"], ["org_members.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_user_sessions_prefix", "user_sessions", ["token_prefix"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=True),
        sa.Column("actor_kind", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("member_id", sa.String(length=64), nullable=True),
        sa.Column("role", sa.String(length=16), nullable=True),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["org_members.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_events_org_created", "audit_events", ["org_id", "created_at"]
    )
    op.create_index(
        "ix_audit_events_project_created", "audit_events", ["project_id", "created_at"]
    )

    op.create_table(
        "retention_policies",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("traces_days", sa.Integer(), nullable=True),
        sa.Column("runs_days", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_retention_policies_project_id",
        "retention_policies",
        ["project_id"],
        unique=True,
    )

    # Existing keys keep the access they always had; new HTTP-minted keys
    # default to viewer at the service layer. Batch mode: SQLite cannot add
    # a CHECK constraint to a live table.
    with op.batch_alter_table("api_keys", recreate="always") as batch:
        batch.add_column(
            sa.Column("role", sa.String(length=16), nullable=False, server_default="admin")
        )
        batch.create_check_constraint(
            "api_keys_role_valid", "role IN ('viewer','annotator','admin')"
        )

    op.add_column(
        "targets", sa.Column("adversarial_authorized_at", _TS, nullable=True)
    )
    op.add_column(
        "targets", sa.Column("adversarial_authorized_by", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("targets", "adversarial_authorized_by")
    op.drop_column("targets", "adversarial_authorized_at")
    with op.batch_alter_table("api_keys", recreate="always") as batch:
        batch.drop_constraint("api_keys_role_valid", type_="check")
        batch.drop_column("role")
    op.drop_index("ix_retention_policies_project_id", table_name="retention_policies")
    op.drop_table("retention_policies")
    op.drop_index("ix_audit_events_project_created", table_name="audit_events")
    op.drop_index("ix_audit_events_org_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_user_sessions_prefix", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_index("ix_org_members_org_id", table_name="org_members")
    op.drop_table("org_members")
