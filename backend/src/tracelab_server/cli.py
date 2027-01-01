"""Console entry points: ``tracelab`` (gate), ``tracelab-api``, ``tracelab-worker``,
``tracelab-db``.

``tracelab gate`` is the CI regression gate (v0.7.0): it judges a
candidate run against a baseline and exits 0/1/2 (3 on gate error).

``tracelab-db`` owns everything that touches the schema:

    tracelab-db upgrade          apply migrations
    tracelab-db downgrade -1     step back one revision
    tracelab-db bootstrap        provision org/workspace/project and print a key
    tracelab-db ensure           provision them without minting a key (idempotent)
    tracelab-db check            upgrade -> check -> downgrade -> upgrade
    tracelab-db psql             print the resolved connection target (no secrets)

Bootstrap prints the API key **once** on stdout. Nothing else in this service
ever prints a credential.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from pathlib import Path

from tracelab_server import VERSION

#: Where `check_migrations.py` lives in a source checkout; absent in a wheel.
ROOT = Path(__file__).resolve().parent.parent.parent


def _alembic_root() -> Path:
    """The directory holding ``alembic.ini``.

    Three layouts have to work: an editable install (``backend/``), a wheel
    installed into a venv or the container (``tracelab_server/alembic.ini``), and
    an operator pointing somewhere explicit. The first version of this used a
    single ``__file__``-relative guess, which worked from the source tree and
    failed in the image with "No 'script_location' key found in configuration".
    """
    package = Path(__file__).resolve().parent
    candidates = []
    override = os.environ.get("TRACELAB_ALEMBIC_ROOT")
    if override:
        candidates.append(Path(override))
    candidates += [package, package.parents[1] if len(package.parents) > 1 else package]
    for candidate in candidates:
        if (candidate / "alembic.ini").is_file():
            return candidate
    raise SystemExit(
        "alembic.ini not found; set TRACELAB_ALEMBIC_ROOT to the directory that holds it"
    )


def _configure_logging() -> None:
    level = os.environ.get("TRACELAB_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def api() -> None:
    """Run the HTTP API under uvicorn."""
    import uvicorn

    _configure_logging()
    host = os.environ.get("TRACELAB_HOST", "0.0.0.0")
    port = int(os.environ.get("TRACELAB_PORT", "8000"))
    uvicorn.run(
        "tracelab_server.api.app:app",
        host=host,
        port=port,
        log_level=os.environ.get("TRACELAB_LOG_LEVEL", "info").lower(),
    )


def worker() -> None:
    """Run the background worker until interrupted."""
    from tracelab_server.jobs.worker import run_forever

    _configure_logging()
    run_forever()


def _alembic(*args: str) -> None:
    root = _alembic_root()
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(root / "alembic.ini"), *args],
        cwd=root,
        check=False,
    )
    raise SystemExit(result.returncode)


def db() -> None:
    parser = argparse.ArgumentParser(prog="tracelab-db", description="Schema and tenancy commands")
    parser.add_argument(
        "command",
        choices=["upgrade", "downgrade", "bootstrap", "ensure", "check", "current", "revision"],
    )
    parser.add_argument("target", nargs="?", default="head")
    parser.add_argument("--org", default="local")
    parser.add_argument("--workspace", default="default")
    parser.add_argument("--project", default="default")
    parser.add_argument("--key-name", default="bootstrap")
    args = parser.parse_args()
    _configure_logging()

    if args.command == "upgrade":
        _alembic("upgrade", args.target)
    elif args.command == "downgrade":
        _alembic("downgrade", args.target)
    elif args.command == "current":
        _alembic("current")
    elif args.command == "revision":
        _alembic("revision", "--autogenerate", "-m", args.target)
    elif args.command == "ensure":
        # Used by one-command starts: provision the tenancy, mint no key, print
        # no credential. Safe to re-run on every boot.
        from tracelab_server.db.session import session_scope
        from tracelab_server.tenancy.service import ensure_tenancy

        with session_scope() as session:
            _, _, project = ensure_tenancy(
                session,
                org_slug=args.org,
                workspace_slug=args.workspace,
                project_slug=args.project,
            )
            print(f"project ready: {project.slug} ({project.id})")
    elif args.command == "check":
        script = ROOT / "scripts" / "check_migrations.py"
        if not script.is_file():
            raise SystemExit(
                "check_migrations.py lives in the source tree; run it directly: "
                "python backend/scripts/check_migrations.py"
            )
        raise SystemExit(subprocess.run([sys.executable, str(script)], check=False).returncode)
    else:
        from tracelab_server.db.session import session_scope
        from tracelab_server.tenancy.service import bootstrap

        with session_scope() as session:
            info = bootstrap(
                session,
                org_slug=args.org,
                workspace_slug=args.workspace,
                project_slug=args.project,
                key_name=args.key_name,
            )
        print(f"TraceLab {VERSION}")
        print(f"  organisation : {info['org_id']}")
        print(f"  workspace    : {info['workspace_id']}")
        print(f"  project      : {info['project_id']} (slug: {info['project_slug']!r})")
        print(f"  api key      : {info['api_key']}")
        print()
        print("This key is shown once. Store it in TRACELAB_API_KEY for the dashboard.")


_MAIN_HELP = """\
usage: tracelab <command> [options]

commands:
  gate    judge a candidate run against a baseline (exit 0 pass / 1 regression
          / 2 inconclusive / 3 gate error)

Server commands keep their own entry points: tracelab-api, tracelab-worker,
tracelab-db."""


def main() -> None:
    """``tracelab`` dispatcher. Subcommands grow here; server processes keep
    their dedicated entry points above."""
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(_MAIN_HELP)
        raise SystemExit(0 if argv else 2)
    command, rest = argv[0], argv[1:]
    if command == "gate":
        from tracelab_server.gate.cli import main as gate_main

        raise SystemExit(gate_main(rest))
    print(f"tracelab: unknown command {command!r}\n\n{_MAIN_HELP}", file=sys.stderr)
    raise SystemExit(2)


if __name__ == "__main__":  # pragma: no cover
    main()
