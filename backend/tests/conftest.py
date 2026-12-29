"""Test harness.

Two backends, one suite. SQLite runs everywhere (fast, hermetic); PostgreSQL
runs when ``TRACELAB_TEST_DATABASE_URL`` is set, which CI always does, because
the two engines disagree exactly where this service is interesting: JSON
operators, ``ON CONFLICT``, timestamptz precision and ``SKIP LOCKED``.
"""

from __future__ import annotations

import base64
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tracelab_server.api.app import create_app
from tracelab_server.config import reset_settings_cache
from tracelab_server.db.base import Base
from tracelab_server.db.session import create_db_engine, dispose_engines, session_scope
from tracelab_server.tenancy.service import bootstrap

BACKENDS = ["sqlite", "postgres"]

#: A sealing key for the suite: 32 bytes of 0x05, base64. It protects nothing but
#: test fixtures, and it is set here rather than in each module so a test that
#: stores a credential never depends on test *ordering*.
os.environ.setdefault("TRACELAB_SECRET_KEY", base64.b64encode(b"\x05" * 32).decode())


@pytest.fixture(params=BACKENDS)
def database_url(request: pytest.FixtureRequest) -> Iterator[str]:
    if request.param == "postgres":
        url = os.environ.get("TRACELAB_TEST_DATABASE_URL")
        if not url:
            pytest.skip("TRACELAB_TEST_DATABASE_URL not set")
        engine = create_db_engine(url)
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        engine.dispose()
        yield url
        return

    tmp = Path(tempfile.mkdtemp(prefix="tracelab-test-")) / "test.db"
    yield f"sqlite+pysqlite:///{tmp}"


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    reset_settings_cache()
    os.environ["TRACELAB_DATABASE_URL"] = database_url
    engine = create_db_engine(database_url)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()
    dispose_engines()
    os.environ.pop("TRACELAB_DATABASE_URL", None)


@pytest.fixture
def tenant(engine: Engine) -> dict[str, str]:
    with session_scope() as session:
        return bootstrap(session, project_slug="parity")


@pytest.fixture
def client(tenant: dict[str, str]) -> Iterator[TestClient]:
    os.environ["TRACELAB_BOOTSTRAP_API_KEY"] = ""
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def auth(tenant: dict[str, str]) -> dict[str, str]:
    return {"authorization": f"Bearer {tenant['api_key']}"}


@pytest.fixture
def truncate(engine: Engine) -> Any:
    def _truncate() -> None:
        with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(text(f'DELETE FROM "{table.name}"'))

    return _truncate
