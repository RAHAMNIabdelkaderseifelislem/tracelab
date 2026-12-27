"""Test harness.

Two real things, deliberately:

* a **real PostgreSQL database** created per test session and migrated with the
  real Alembic migrations (no SQLite stand-in: the schema uses JSONB, arrays,
  partial indexes and composite foreign keys);
* a **real HTTP server** as the target, so the executor's classification is
  exercised over an actual socket rather than a mock.

`TRACELAB_TEST_DATABASE_URL` must point at a server where the test user may
create databases. When it is unset the integration tests are skipped, never
silently passed.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from tracelab.config import Settings

BACKEND_ROOT = Path(__file__).resolve().parent.parent
ADMIN_URL = os.environ.get("TRACELAB_TEST_DATABASE_URL", "")


def _admin_engine():  # type: ignore[no-untyped-def]
    return create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    if not ADMIN_URL:
        pytest.skip("TRACELAB_TEST_DATABASE_URL is not set; integration tests skipped")
    name = f"tracelab_test_{secrets.token_hex(4)}"
    admin = _admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    base, _, _ = ADMIN_URL.rpartition("/")
    url = f"{base}/{name}"
    try:
        env = {**os.environ, "TRACELAB_DATABASE_URL": url, "PYTHONPATH": "src"}
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=BACKEND_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"alembic upgrade failed:\n{result.stderr}")
        yield url
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def session_factory(database_url: str):  # type: ignore[no-untyped-def]
    engine = create_engine(database_url, future=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    yield factory
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables(session_factory):  # type: ignore[no-untyped-def]
    """Empty every table before each test.

    The schema is migrated once per session (it is the expensive part); each
    test nevertheless starts from an empty tenant tree, so tests cannot pass or
    fail because of the order they ran in. TRUNCATE steps around the append-only
    triggers on `audit_logs` and `dataset_items`, which only guard rows.
    """
    with session_factory() as session:
        names = [
            row[0]
            for row in session.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version'"
                )
            )
        ]
        if names:
            session.execute(text(f"TRUNCATE TABLE {', '.join(names)} RESTART IDENTITY CASCADE"))
            session.commit()
    yield


@pytest.fixture
def api_key() -> str:
    return "tl_live_test.0000000000000000000000000000000000000000"


@pytest.fixture
def app(session_factory, api_key: str, database_url: str):  # type: ignore[no-untyped-def]
    from tracelab.api.app import create_app
    from tracelab.tenancy.service import bootstrap

    settings = Settings(
        database_url=database_url,
        run_concurrency=2,
        target_timeout_seconds=5.0,
        bootstrap_api_key=api_key,
    )
    application = create_app(settings, session_factory=session_factory)
    with session_factory() as session:
        bootstrap(session, api_key_plain=api_key)
        session.commit()
    return application


@pytest.fixture
def client(app, api_key: str):  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    with TestClient(app, headers={"authorization": f"Bearer {api_key}"}) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# A real HTTP target
# ---------------------------------------------------------------------------


@dataclass
class FakeTarget:
    """A real HTTP server standing in for a user's agentic system."""

    responder: Callable[[dict[str, Any]], tuple[int, dict[str, Any] | str]]
    requests: list[dict[str, Any]] = field(default_factory=list)
    _server: ThreadingHTTPServer | None = None

    def start(self) -> FakeTarget:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    payload = {"_invalid": raw.decode("utf-8", "replace")}
                outer.requests.append(
                    {"payload": payload, "auth": self.headers.get("authorization")}
                )
                status, body = outer.responder(payload)
                encoded = (body if isinstance(body, str) else json.dumps(body)).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *args: Any) -> None:  # keep test output clean
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        return self

    @property
    def url(self) -> str:
        assert self._server is not None, "call start() first"
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/run"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


@pytest.fixture
def echo_target() -> Iterator[FakeTarget]:
    """An L0 target: correct answers, no metadata."""

    def responder(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        question = payload.get("input", {}).get("question", "")
        answers = {"capital of France": "Paris", "capital of Mali": "Bamako"}
        return 200, {"output": answers.get(str(question), f"unknown: {question}")}

    server = FakeTarget(responder).start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def l1_target() -> Iterator[FakeTarget]:
    """An L1 target: same answers, plus usage and tool-call metadata."""

    def responder(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        question = str(payload.get("input", {}).get("question", ""))
        answers = {"capital of France": "Paris", "capital of Mali": "Bamako"}
        return 200, {
            "output": answers.get(question, f"unknown: {question}"),
            "usage": {"inputTokens": 12, "outputTokens": 3, "totalTokens": 15},
            "toolCalls": [{"name": "lookup_country", "status": "ok", "durationMs": 4}],
            "steps": [{"name": "plan", "type": "llm", "durationMs": 20}],
        }

    server = FakeTarget(responder).start()
    try:
        yield server
    finally:
        server.stop()
