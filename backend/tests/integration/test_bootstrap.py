"""First run must be obvious: one command, one key, and a doctor that says what is missing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tracelab.api.app import create_app
from tracelab.cli import main
from tracelab.config import Settings
from tracelab.db import session as db_session
from tracelab.targets.models import Target


@pytest.fixture(autouse=True)
def fresh_engine(database_url: str, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Point the module-level engine/settings cache at the test database."""
    monkeypatch.setenv("TRACELAB_DATABASE_URL", database_url)
    db_session._engine = None
    db_session._SessionFactory = None
    yield
    db_session._engine = None
    db_session._SessionFactory = None


def test_doctor_reports_an_unmigrated_but_empty_state(database_url: str) -> None:
    # Migrated, but no tenant tree yet: doctor must fail and say what to run.
    assert main(["doctor"]) == 1


def test_bootstrap_prints_a_key_once_then_refuses(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["bootstrap"]) == 0
    out = capsys.readouterr().out
    assert "shown once" in out
    assert "api key:" in out
    # The key line exists but is never printed again by a second run.
    assert main(["bootstrap"]) == 1
    err = capsys.readouterr().err
    assert "already bootstrapped" in err


def test_doctor_passes_after_bootstrap(capsys: pytest.CaptureFixture[str]) -> None:
    main(["bootstrap"])
    capsys.readouterr()
    assert main(["doctor"]) == 0
    assert "1 active key(s)" in capsys.readouterr().out


def test_startup_bootstraps_when_a_key_is_configured(session_factory, database_url: str) -> None:
    api_key = "tl_live_startup.0000000000000000000000000000000000000000"
    app = create_app(
        Settings(database_url=database_url, bootstrap_api_key=api_key),
        session_factory=session_factory,
    )
    with TestClient(app, headers={"authorization": f"Bearer {api_key}"}) as client:
        assert client.get("/v1/targets").status_code == 200
        created = client.post(
            "/v1/targets",
            json={
                "name": "t",
                "endpointUrl": "http://127.0.0.1:9/run",
                "architecture": {"description": "x"},
            },
        )
        assert created.status_code == 201


def test_startup_without_a_key_leaves_the_api_closed(session_factory, database_url: str) -> None:
    app = create_app(Settings(database_url=database_url), session_factory=session_factory)
    with TestClient(app) as client:
        # It starts, it is ready, and it admits nobody: honest, not open.
        assert client.get("/readyz").status_code == 200
        assert client.get("/v1/targets").status_code == 401
    with session_factory() as session:
        assert session.execute(select(Target)).scalars().all() == []
