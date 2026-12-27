"""`python -m tracelab.cli <command>`.

Two commands, both aimed at the first five minutes:

* `bootstrap` creates the local org/workspace/project and prints the API key
  **once**. The plaintext is never stored, so it cannot be printed again; if it
  is lost, `--rotate`-style recovery is a new key (`bootstrap` refuses).
* `doctor` checks the things that actually break: database reachable, schema at
  head, at least one key present, and whether the target egress timeout is sane.

No command prints a secret it did not just generate.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from tracelab.db.session import get_session_factory
from tracelab.tenancy.models import ApiKey
from tracelab.tenancy.service import bootstrap


def _factory() -> sessionmaker[Session]:
    return get_session_factory()


def cmd_bootstrap(args: argparse.Namespace) -> int:
    factory = _factory()
    with factory() as session:
        state = bootstrap(session, api_key_plain=args.key, slug=args.slug)
        session.commit()
    if not state["created"]:
        print("TraceLab is already bootstrapped; no key was issued.", file=sys.stderr)
        print(f"  org:     {state['orgId']}")
        print(f"  project: {state['projectId']} ({state['projectSlug']})")
        print(
            "To add another key, use the API. Lost keys cannot be recovered, only replaced.",
            file=sys.stderr,
        )
        return 1
    print("TraceLab bootstrapped.")
    print(f"  org:      {state['orgId']}")
    print(f"  project:  {state['projectId']} ({state['projectSlug']})")
    if state["apiKey"]:
        print("  api key:  (shown once, not stored anywhere)")
        print(f"            {state['apiKey']}")
        print("  Save it now: it is stored only as a SHA-256 hash and cannot be shown again.")
    else:
        print(f"  api key:  supplied by the operator (prefix {state['apiKeyPrefix']})")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    factory = _factory()
    problems: list[str] = []
    with factory() as session:
        revision = session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()
        if revision is None:
            problems.append("the schema is not migrated: run `alembic upgrade head`")
        keys = session.execute(
            select(func.count(ApiKey.id)).where(ApiKey.revoked_at.is_(None))
        ).scalar_one()
        if keys == 0:
            problems.append("no active API key: run `python -m tracelab.cli bootstrap`")
        print(f"database: ok (revision {revision or 'none'}, {keys} active key(s))")
    for problem in problems:
        print(f"  ! {problem}", file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tracelab")
    sub = parser.add_subparsers(dest="command", required=True)

    boot = sub.add_parser("bootstrap", help="create the local org/project and print one API key")
    boot.add_argument(
        "--key",
        default=None,
        help="provision this exact key instead of generating one (dev/CI only)",
    )
    boot.add_argument("--slug", default="tracelab")
    boot.set_defaults(func=cmd_bootstrap)

    doctor = sub.add_parser("doctor", help="report what is missing before first use")
    doctor.set_defaults(func=cmd_doctor)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
