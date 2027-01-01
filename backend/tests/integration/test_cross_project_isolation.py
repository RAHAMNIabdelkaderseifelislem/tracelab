"""Cross-project isolation on the v0.7.0 surfaces (skeptical-review probes, kept).

Each probe asserts the tenant boundary on the new v0.7.0 surfaces.
Written as failing-unless-proven tests: a 200/cross-read here is a
security finding, not a test bug.
"""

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
def _dev_network(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def server():
    instance = LocalServer(echo_target)
    yield instance
    instance.close()


@pytest.fixture
def other_auth() -> dict[str, str]:
    with session_scope() as session:
        other = bootstrap(session, project_slug="review-other-project")
    return {"Authorization": f"Bearer {other['api_key']}"}


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _completed_run(client: TestClient, auth: dict[str, str], server: LocalServer) -> str:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    run = wait_for(
        client,
        auth,
        start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
        ).json()["id"],
    )
    assert run["status"] == "succeeded"
    return str(run["id"])


def test_comparison_cannot_cross_projects(
    client: TestClient, auth: dict[str, str], other_auth: dict[str, str], server: LocalServer
) -> None:
    mine = _completed_run(client, auth, server)
    theirs = _completed_run(client, other_auth, server)

    # Their run as my baseline: must not resolve.
    r1 = client.get(f"/v1/runs/{mine}/comparison", headers=auth, params={"baseline": theirs})
    assert r1.status_code == 404, r1.text

    # Their run as my candidate: must not resolve.
    r2 = client.get(f"/v1/runs/{theirs}/comparison", headers=auth, params={"baseline": mine})
    assert r2.status_code == 404, r2.text

    # Sanity: same-project comparison works.
    r3 = client.get(f"/v1/runs/{mine}/comparison", headers=auth, params={"baseline": mine})
    assert r3.status_code == 200, r3.text


def test_promote_cannot_point_at_another_projects_run(
    client: TestClient, auth: dict[str, str], other_auth: dict[str, str], server: LocalServer
) -> None:
    theirs = _completed_run(client, other_auth, server)
    response = client.post("/v1/baselines", headers=auth, json={"name": "stolen", "runId": theirs})
    assert response.status_code == 404, response.text


def test_configs_are_project_scoped(
    client: TestClient, auth: dict[str, str], other_auth: dict[str, str]
) -> None:
    created = client.post(
        "/v1/configs",
        headers=auth,
        json={"kind": "gate", "name": "main", "payload": {"maxDrop": 0.05}},
    )
    assert created.status_code == 201, created.text
    config_id = created.json()["id"]

    assert client.get(f"/v1/configs/{config_id}", headers=other_auth).status_code == 404
    latest = client.get(
        "/v1/configs/latest", headers=other_auth, params={"kind": "gate", "name": "main"}
    )
    assert latest.status_code == 404
    listing = client.get("/v1/configs", headers=other_auth)
    assert listing.json()["items"] == []


def test_prompt_alias_resolution_is_project_scoped(
    client: TestClient, auth: dict[str, str], other_auth: dict[str, str]
) -> None:
    prompt = client.post("/v1/prompts", headers=auth, json={"name": "scoped"}).json()
    client.post(f"/v1/prompts/{prompt['id']}/versions", headers=auth, json={"body": "hello"})
    client.put(f"/v1/prompts/{prompt['id']}/aliases/prod", headers=auth, json={"version": 1})

    resolved = client.get(f"/v1/prompts/{prompt['id']}/aliases/prod", headers=other_auth)
    assert resolved.status_code == 404, resolved.text
