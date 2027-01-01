#!/usr/bin/env python
"""Prove the migrations upgrade, agree with the models, and downgrade.

This is the CI gate for ADR-0028 ("tables arrive per release"):

1. ``upgrade head`` on an empty database.
2. ``alembic check`` — a diff means a model changed without a migration.
3. ``downgrade base`` — the reversible half must actually reverse.
4. ``upgrade head`` again — a downgrade that leaves debris fails here.

Exits non-zero with a readable message on the first failure. Runs against
whatever ``TRACELAB_DATABASE_URL`` points at, so CI uses PostgreSQL and a
developer can point it at SQLite.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
#: Every table the migrations create, in the order the releases added them: the
#: v0.2.0 tracing core, then the v0.3.0 evaluation spine. Kept explicit rather
#: than derived from ``Base.metadata`` on purpose - a table that appears in both
#: the models and the migrations but was never intended to ship is exactly the
#: mistake this list exists to catch, and deriving it would hide that.
EXPECTED_TABLES = {
    # v0.2.0
    "organizations",
    "workspaces",
    "projects",
    "api_keys",
    "traces",
    "spans",
    "scores",
    "jobs",
    # v0.3.0
    "credentials",
    "targets",
    "target_versions",
    "datasets",
    "dataset_versions",
    "dataset_items",
    "runs",
    "run_cases",
    "case_scores",
    "evaluator_versions",
    # v0.5.0 judge calibration labels.
    "human_labels",
    # v0.6.0 stored failure diagnoses.
    "diagnoses",
    "diagnosis_findings",
    "diagnosis_evidence",
    # v0.7.0 baselines and the prompt/config registry (M10).
    "baselines",
    "prompts",
    "prompt_versions",
    "prompt_aliases",
    # v0.8.0 users/sessions, audit log, retention policies (M16/M17).
    "org_members",
    "user_sessions",
    "audit_events",
    "retention_policies",
    "config_versions",
    # v0.8.1 alert rules and webhook deliveries (#7).
    "alert_rules",
    "alert_deliveries",
}


def alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=HERE,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        raise SystemExit(f"alembic {' '.join(args)} failed")


def tables() -> set[str]:
    from sqlalchemy import inspect

    from tracelab_server.db.session import get_engine

    engine = get_engine(os.environ.get("TRACELAB_DATABASE_URL"))
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def missing_server_defaults() -> list[str]:
    """Columns the models declare with a server default but the migrated
    schema lacks.

    ``alembic check`` compares structure, not defaults — and a missing
    ``DEFAULT`` is invisible to tests built on ``create_all`` (which
    renders the model DDL, defaults included) while real migrated
    databases fail inserts with NOT NULL errors. Found by the v0.7.0
    gate demo running against a migrated server; never again.
    """
    from sqlalchemy import inspect

    import tracelab_server.db.models  # noqa: F401  (registers every table)
    from tracelab_server.db.base import Base
    from tracelab_server.db.session import get_engine

    engine = get_engine(os.environ.get("TRACELAB_DATABASE_URL"))
    try:
        inspector = inspect(engine)
        missing: list[str] = []
        for table_name, table in Base.metadata.tables.items():
            reflected = {c["name"]: c for c in inspector.get_columns(table_name)}
            for column in table.columns:
                if column.server_default is None:
                    continue
                got = reflected.get(column.name)
                if got is None or got.get("default") is None:
                    missing.append(f"{table_name}.{column.name}")
        return sorted(missing)
    finally:
        engine.dispose()


def main() -> int:
    url = os.environ.get("TRACELAB_DATABASE_URL")
    if not url:
        print("TRACELAB_DATABASE_URL must be set", file=sys.stderr)
        return 2

    existing = tables() - {"alembic_version"}
    if existing:
        # Reversibility can only be proven from empty, and a suite that already
        # ran against this database leaves tables behind. Say so, because the
        # failure looks like a schema bug otherwise.
        print(
            f"database is not empty: {sorted(existing)}\n"
            "The migration check needs an empty database: point TRACELAB_DATABASE_URL at a "
            "fresh one, or drop these tables first.",
            file=sys.stderr,
        )
        return 2

    print("1/4 upgrade head")
    alembic("upgrade", "head")
    after_upgrade = tables()
    missing = EXPECTED_TABLES - after_upgrade
    if missing:
        print(f"upgrade did not create {sorted(missing)}", file=sys.stderr)
        return 1
    unexpected = after_upgrade - EXPECTED_TABLES - {"alembic_version"}
    if unexpected:
        # A table nobody queries is a table nobody maintains (ADR-0028).
        print(f"upgrade created unlisted tables {sorted(unexpected)}", file=sys.stderr)
        return 1

    print("2/4 models match migrations")
    alembic("check")
    missing_defaults = missing_server_defaults()
    if missing_defaults:
        print(
            "migrated schema is missing server defaults the models declare:\n  "
            + "\n  ".join(missing_defaults),
            file=sys.stderr,
        )
        return 1

    print("3/4 downgrade base")
    alembic("downgrade", "base")
    leftovers = tables() - {"alembic_version"}
    if leftovers:
        print(f"downgrade left {sorted(leftovers)} behind", file=sys.stderr)
        return 1

    print("4/4 upgrade head again")
    alembic("upgrade", "head")
    if tables() != after_upgrade:
        print("second upgrade produced a different schema", file=sys.stderr)
        return 1

    print(f"ok: {len(EXPECTED_TABLES)} tables upgrade, match the models, and downgrade")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
