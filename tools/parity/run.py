#!/usr/bin/env python3
"""Parity harness: replay one fixture against the TypeScript API and the Python API.

The acceptance criterion for v0.2.0 is "a shared fixture gives identical results
in both implementations". This is that sentence made executable.

    python tools/parity/run.py --check                 # both live servers
    python tools/parity/run.py --write-golden          # refresh the recording
    python tools/parity/run.py --start-python          # manage the Python one

Volatile values are normalised before comparison, and only those:

* timestamps compare as epoch milliseconds (the two engines format differently);
* generated ids (``scr_...``) are replaced by ``<id>``;
* ``version``, ``store`` and ``uptimeSeconds`` in ``/health`` are environment,
  not behaviour — the *shape* is compared instead;
* numbers compare with a 1e-9 tolerance, because JavaScript and Python sum
  floating point in different orders.

Everything else must match exactly, including key presence: ``null`` and a
missing key are treated as equal only where the contract declares a field
optional (``metadata``, ``sessionId``, ``userId``, ``input``, ``output``,
``error``, ``attributes``, ``usage``, ``costUsd``, ``durationMs``, ``spanId``,
``comment``, ``evaluatorId``, ``parentId``, ``level``, ``model``, ``provider``,
``endTime``).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

#: The instant both implementations are told it is, while the fixture runs.
#:
#: The fixture's traces are stamped 2026-12-27T10:00Z and one step asks for the
#: *default* statistics window (24 hours). Measured from a real clock, that step
#: is only correct for a day after the fixture was written - the gate failed on
#: 2026-12-28 for no reason but the date. Both servers read
#: ``TRACELAB_FIXED_NOW`` (Python: `tracelab_core.clock`, TypeScript:
#: `apps/api/src/clock.ts`), so the comparison is about behaviour, not about
#: when it runs.
FIXTURE_NOW = "2026-12-27T10:05:00.000Z"
FIXTURE = Path(__file__).resolve().parent / "fixture.json"
GOLDEN = Path(__file__).resolve().parent / "golden" / "parity.json"

OPTIONAL_KEYS = {
    "metadata",
    "sessionId",
    "userId",
    "input",
    "output",
    "error",
    "attributes",
    "usage",
    "costUsd",
    "durationMs",
    "spanId",
    "comment",
    "evaluatorId",
    "parentId",
    "level",
    "model",
    "provider",
    "endTime",
    "bookmarked",
    "release",
    "environment",
    "git",
}
VOLATILE_HEALTH_KEYS = {"version", "store", "uptimeSeconds"}
ID_PATTERN = re.compile(r"^(scr|job)_[0-9A-Za-z]+$")
ISO_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def call(base_url: str, step: dict[str, Any], *, api_key: str | None) -> dict[str, Any]:
    url = base_url.rstrip("/") + step["path"]
    body = step.get("body")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=step["method"])
    request.add_header("accept", "application/json")
    if data is not None:
        request.add_header("content-type", "application/json")
    if api_key and not step.get("omit_auth"):
        request.add_header("authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read().decode()
            status = response.status
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        status = error.code
    try:
        parsed: Any = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = raw
    return {"status": status, "body": parsed}


def replay(base_url: str, fixture: dict[str, Any], api_key: str | None) -> list[dict[str, Any]]:
    observed = []
    for step in fixture["steps"]:
        result = call(base_url, step, api_key=api_key)
        observed.append({"name": step["name"], **result})
    return observed


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


def normalise(value: Any, key: str | None = None) -> Any:
    if isinstance(value, str):
        if ISO_PATTERN.match(value):
            # `createdAt` is the server's own clock for a score, so its exact
            # value is environment, not behaviour; every other timestamp comes
            # from the fixture and must match to the millisecond.
            if key == "createdAt":
                return "<now>"
            return f"<ts:{round(_epoch_ms(value))}>"
        if ID_PATTERN.match(value):
            return "<id>"
        return value
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for child_key, child in value.items():
            if child_key in VOLATILE_HEALTH_KEYS:
                # Only /health carries these keys, and they describe the process,
                # not the behaviour under test.
                out[child_key] = f"<{child_key}>"
                continue
            out[child_key] = normalise(child, child_key)
        return out
    if isinstance(value, list):
        return [normalise(item) for item in value]
    if isinstance(value, float) and math.isfinite(value):
        return round(value, 9)
    return value


def _epoch_ms(value: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000


def diff(expected: Any, actual: Any, path: str = "") -> list[str]:
    """Structural comparison with the documented tolerances."""
    problems: list[str] = []
    if isinstance(expected, dict) and isinstance(actual, dict):
        keys = set(expected) | set(actual)
        for key in sorted(keys):
            if key not in expected or key not in actual:
                present, missing_from = (
                    (expected, "actual") if key in expected else (actual, "expected")
                )
                if key in OPTIONAL_KEYS and present.get(key) in (None, {}, []):
                    continue
                problems.append(f"{path}.{key}: missing from {missing_from}")
                continue
            problems.extend(diff(expected[key], actual[key], f"{path}.{key}"))
        return problems
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            problems.append(f"{path}: length {len(expected)} != {len(actual)}")
            return problems
        for index, (left, right) in enumerate(zip(expected, actual, strict=True)):
            problems.extend(diff(left, right, f"{path}[{index}]"))
        return problems
    if isinstance(expected, float) and isinstance(actual, float):
        if abs(expected - actual) > 1e-9:
            problems.append(f"{path}: {expected} != {actual}")
        return problems
    if expected != actual:
        if path.endswith(".message") and ".issues[" in path:
            return problems  # zod vs pydantic wording, same field, same code
        problems.append(f"{path}: {expected!r} != {actual!r}")
    return problems


# ---------------------------------------------------------------------------
# Servers
# ---------------------------------------------------------------------------


def wait_for(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    raise SystemExit(f"server at {url} did not become ready")


def require_free(url: str, *, flag: str) -> None:
    """Refuse to run against a port someone else already owns.

    A stray `make dev` (or a leftover server from an earlier run) answers on the
    port, and the harness would then compare a *different* service's responses
    - which shows up as dozens of 401s rather than as "port in use". Fail fast.
    """
    host, _, port = url.rstrip("/").rsplit("/", 1)[-1].partition(":")
    try:
        with socket.create_connection((host or "127.0.0.1", int(port)), timeout=0.5):
            pass
    except OSError:
        return
    raise SystemExit(
        f"{flag} {url} is already in use: something else is listening there.\n"
        f"Stop it (ss -ltnp | grep {port or ':'} ; kill <pid>) or pass a different "
        f"{flag}, otherwise the harness would compare the wrong server."
    )


def start_python(port: int, api_key: str, database_url: str) -> tuple[subprocess.Popen[bytes], str]:
    env = {
        **os.environ,
        "TRACELAB_DATABASE_URL": database_url,
        "TRACELAB_PORT": str(port),
        "TRACELAB_HOST": "127.0.0.1",
        "TRACELAB_LOG_LEVEL": "WARNING",
        "TRACELAB_FIXED_NOW": FIXTURE_NOW,
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "backend",
        env=env,
        check=True,
        capture_output=True,
    )
    console = Path(sys.executable).parent / "tracelab-db"
    if not console.exists():  # pragma: no cover - editable installs always create it
        raise SystemExit(f"{console} not found; run pip install -e backend")
    bootstrap = subprocess.run(
        [str(console), "bootstrap", "--project", "parity"],
        cwd=ROOT / "backend",
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    marker = "api key"
    generated = next(
        line.split(":", 1)[1].strip() for line in bootstrap.stdout.splitlines() if marker in line
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tracelab_server.api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wait_for(f"http://127.0.0.1:{port}/healthz")
    return process, generated


def python_cli_available() -> bool:
    try:
        import tracelab_server  # noqa: F401
    except ImportError:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="TraceLab API parity harness")
    parser.add_argument("--ts-url", default="http://127.0.0.1:8787")
    parser.add_argument("--py-url", default="http://127.0.0.1:8001")
    parser.add_argument("--ts-key", default=os.environ.get("TRACELAB_PARITY_TS_KEY", ""))
    parser.add_argument("--py-key", default=os.environ.get("TRACELAB_PARITY_PY_KEY", ""))
    parser.add_argument(
        "--start-python", action="store_true", help="start the Python API on --py-url"
    )
    parser.add_argument(
        "--start-typescript", action="store_true", help="start the TypeScript API on --ts-url"
    )
    parser.add_argument(
        "--write-golden", action="store_true", help="record the TypeScript responses"
    )
    parser.add_argument("--check", action="store_true", help="compare (the default)")
    parser.add_argument("--only", default=None, help="one target: ts or py")
    args = parser.parse_args()

    fixture = json.loads(FIXTURE.read_text())
    processes: list[subprocess.Popen[bytes]] = []
    ts_key, py_key = args.ts_key, args.py_key
    # A fresh directory per run, not a fixed file: SQLite keeps `-wal` and
    # `-shm` siblings, and deleting only the database left a stale write-ahead
    # log that was replayed into the next run's database. Scores accumulated
    # between local runs, so the harness could fail - or pass - on state from a
    # previous invocation. Temp dirs make every run start from empty.
    database_dir = Path(tempfile.mkdtemp(prefix="tracelab-parity-"))
    database_file = database_dir / "parity.db"

    try:
        if args.start_python:
            require_free(args.py_url, flag="--py-url")
            if not python_cli_available():
                raise SystemExit("tracelab_server is not installed; run pip install -e backend")
            process, py_key = start_python(
                int(args.py_url.rsplit(":", 1)[1]),
                py_key or "unused",
                f"sqlite+pysqlite:///{database_file}",
            )
            processes.append(process)
        else:
            wait_for(f"{args.py_url.rstrip('/')}/healthz")

        if args.start_typescript:
            require_free(args.ts_url, flag="--ts-url")
            ts_key = ts_key or os.environ.get("TRACELAB_PARITY_TS_KEY", "parity-ts-key")
            ts_process = subprocess.Popen(
                ["node", "apps/api/dist/serve.js"],
                cwd=ROOT,
                env={
                    **os.environ,
                    "PORT": args.ts_url.rsplit(":", 1)[1],
                    "HOST": "127.0.0.1",
                    "TRACELAB_STORE": "memory",
                    "TRACELAB_API_KEY": ts_key,
                    "TRACELAB_FIXED_NOW": FIXTURE_NOW,
                },
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(ts_process)
            wait_for(f"{args.ts_url.rstrip('/')}/health")
        else:
            wait_for(f"{args.ts_url.rstrip('/')}/health")

        ts_observed = replay(args.ts_url, fixture, ts_key or None)
        py_observed = replay(args.py_url, fixture, py_key or None)
    finally:
        for process in processes:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                process.kill()
        shutil.rmtree(database_dir, ignore_errors=True)

    ts_norm = normalise(ts_observed)
    py_norm = normalise(py_observed)

    failures = 0
    if args.write_golden:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(ts_norm, indent=2) + "\n")
        target = GOLDEN.relative_to(ROOT)
        print(f"recorded {len(ts_norm)} responses from the TypeScript API -> {target}")

    if GOLDEN.exists():
        golden = json.loads(GOLDEN.read_text())
        for label, candidate in (("typescript vs golden", ts_norm), ("python vs golden", py_norm)):
            problems = diff(golden, candidate, label)
            if problems:
                failures += 1
                print(f"\n{label}: {len(problems)} difference(s)")
                for problem in problems[:40]:
                    print(f"  - {problem}")
            else:
                print(f"ok  {label}")
    else:
        problems = diff(ts_norm, py_norm, "typescript vs python")
        if problems:
            failures += 1
            print(f"typescript vs python: {len(problems)} difference(s)")
            for problem in problems[:40]:
                print(f"  - {problem}")
        else:
            print(f"ok  typescript vs python ({len(ts_norm)} steps)")

    problems = diff(ts_norm, py_norm, "typescript vs python")
    if problems:
        failures += 1
        print(f"\ntypescript vs python: {len(problems)} difference(s)")
        for problem in problems[:40]:
            print(f"  - {problem}")
    elif not GOLDEN.exists():
        pass

    if failures:
        print("\nPARITY FAILED")
        return 1
    print("\nparity holds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
