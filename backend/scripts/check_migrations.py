"""Prove the migrations are reversible in the environment that will run them.

CI and a developer's terminal run the same script:

    TRACELAB_TEST_DATABASE_URL=postgresql+psycopg://... python scripts/check_migrations.py

It creates a throwaway database, upgrades to head, downgrades one revision,
upgrades again, and fails unless the table count returns to where it started and
there is exactly one head. A downgrade that "succeeds" while leaving tables
behind is the failure mode this is here to catch.
"""

from __future__ import annotations

import os
import subprocess
import sys

import psycopg

SERVER_URL = os.environ.get(
    "TRACELAB_TEST_DATABASE_URL", "postgresql+psycopg://tracelab:tracelab@127.0.0.1:5432/postgres"
)
SCRATCH_DB = "tracelab_migrate"


def admin_dsn() -> str:
    return SERVER_URL.replace("postgresql+psycopg", "postgresql")


def scratch_dsn() -> str:
    base, _, _ = admin_dsn().rpartition("/")
    return f"{base}/{SCRATCH_DB}"


def reset_database() -> None:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')


def table_count() -> int:
    with psycopg.connect(scratch_dsn()) as conn:
        row = conn.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchone()
        assert row is not None
        return int(row[0])


def alembic(*args: str) -> str:
    env = {**os.environ, "TRACELAB_DATABASE_URL": scratch_dsn()}
    result = subprocess.run(
        ["alembic", *args], capture_output=True, text=True, env=env, check=False
    )
    if result.returncode != 0:
        print(result.stdout, file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        raise SystemExit(f"alembic {' '.join(args)} failed")
    return result.stdout


def main() -> int:
    reset_database()

    alembic("upgrade", "head")
    upgraded = table_count()
    print(f"tables after upgrade head: {upgraded}")

    alembic("downgrade", "-1")
    downgraded = table_count()
    print(f"tables after downgrade -1: {downgraded}")

    alembic("upgrade", "head")
    reupgraded = table_count()
    print(f"tables after re-upgrade:   {reupgraded}")

    heads = [line for line in alembic("heads").strip().splitlines() if line.strip()]
    print(f"heads: {len(heads)} -> {heads[0].split()[0] if heads else 'none'}")

    problems = []
    if downgraded >= upgraded:
        problems.append(f"downgrade removed nothing ({downgraded} >= {upgraded})")
    if reupgraded != upgraded:
        problems.append(f"re-upgrade did not restore the schema ({reupgraded} != {upgraded})")
    if len(heads) != 1:
        problems.append(f"expected exactly one head, found {len(heads)}")

    for problem in problems:
        print(f"  ! {problem}", file=sys.stderr)
    if problems:
        return 1
    print("migrations: reversible, single head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
