"""Baselines (v0.7.0, M11): promote, resolve, list, delete — project-scoped."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import echo_target, make_dataset, make_target, start_run, wait_for
from tests.server_helpers import LocalServer
from tracelab_server.config import reset_settings_cache
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import bootstrap


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def server() -> Any:
    instance = LocalServer(echo_target)
    yield instance
    instance.close()


def _completed_run(client: TestClient, auth: dict[str, str], server: LocalServer) -> str:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=detail["versions"][-1]["id"],
        metrics=["status.ok", "output.exact"],
    )
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    run = wait_for(client, auth, run_id)
    assert run["status"] == "succeeded"
    return run_id


def test_promote_get_list_delete(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    run_id = _completed_run(client, auth, server)

    created = client.post("/v1/baselines", headers=auth, json={"name": "mainline", "runId": run_id})
    assert created.status_code == 201, created.text
    baseline = created.json()
    assert baseline["id"].startswith("bsl_")
    assert baseline["name"] == "mainline"
    assert baseline["runId"] == run_id
    assert baseline["projectId"]

    duplicate = client.post(
        "/v1/baselines", headers=auth, json={"name": "mainline", "runId": run_id}
    )
    assert duplicate.status_code == 409, duplicate.text

    fetched = client.get(f"/v1/baselines/{baseline['id']}", headers=auth)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["runId"] == run_id

    listed = client.get("/v1/baselines", headers=auth).json()["items"]
    assert [b["name"] for b in listed] == ["mainline"]
    filtered = client.get("/v1/baselines?name=mainline", headers=auth).json()["items"]
    assert len(filtered) == 1
    assert client.get("/v1/baselines?name=nope", headers=auth).json()["items"] == []

    deleted = client.delete(f"/v1/baselines/{baseline['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/v1/baselines/{baseline['id']}", headers=auth).status_code == 404


def test_promote_unknown_run_is_404(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post(
        "/v1/baselines",
        headers=auth,
        json={"name": "ghost", "runId": "evr_01MISSING0000000000000000"},
    )
    assert response.status_code == 404, response.text


def test_baselines_are_project_scoped(
    client: TestClient, auth: dict[str, str], server: LocalServer, engine: Any
) -> None:
    run_id = _completed_run(client, auth, server)
    created = client.post(
        "/v1/baselines", headers=auth, json={"name": "mainline", "runId": run_id}
    ).json()

    with session_scope() as session:
        other = bootstrap(session, project_slug="other-project")
    other_auth = {"authorization": f"Bearer {other['api_key']}"}

    # Another project's key cannot see (or delete) this project's baseline.
    assert client.get(f"/v1/baselines/{created['id']}", headers=other_auth).status_code == 404
    assert client.get("/v1/baselines", headers=other_auth).json()["items"] == []
    assert client.delete(f"/v1/baselines/{created['id']}", headers=other_auth).status_code == 404

    # The same name under the other project is its own namespace.
    other_run = _completed_run(client, other_auth, server)
    promoted = client.post(
        "/v1/baselines", headers=other_auth, json={"name": "mainline", "runId": other_run}
    )
    assert promoted.status_code == 201, promoted.text
    assert promoted.json()["runId"] == other_run
