"""Prompt/config registry end to end (v0.7.0, M10)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import bootstrap


@pytest.fixture
def other_project_auth() -> dict[str, str]:
    """A second project in the same bootstrap org, for isolation checks."""
    with session_scope() as session:
        other = bootstrap(session, project_slug="prompts-other-project")
    return {"Authorization": f"Bearer {other['api_key']}"}


def test_prompt_lifecycle(client: TestClient, auth: dict[str, str]) -> None:
    created = client.post(
        "/v1/prompts", headers=auth, json={"name": "support.router", "description": "routing"}
    )
    assert created.status_code == 201, created.text
    prompt_id = created.json()["id"]
    assert prompt_id.startswith("prm_")

    duplicate = client.post("/v1/prompts", headers=auth, json={"name": "support.router"})
    assert duplicate.status_code == 409

    v1 = client.post(
        f"/v1/prompts/{prompt_id}/versions",
        headers=auth,
        json={"body": "Route billing to the billing queue.", "params": {"temperature": 0}},
    )
    assert v1.status_code == 201, v1.text
    assert v1.json()["version"] == 1
    assert v1.json()["id"].startswith("prmv_")

    v2 = client.post(
        f"/v1/prompts/{prompt_id}/versions",
        headers=auth,
        json={"body": "Route billing to billing, outages to on-call."},
    )
    assert v2.json()["version"] == 2
    assert v2.json()["params"] == {}

    versions = client.get(f"/v1/prompts/{prompt_id}/versions", headers=auth)
    assert [row["version"] for row in versions.json()["items"]] == [1, 2]

    fetched = client.get(f"/v1/prompts/{prompt_id}/versions/1", headers=auth)
    assert fetched.status_code == 200
    assert "billing queue" in fetched.json()["body"]  # v1 is immutable history

    missing = client.get(f"/v1/prompts/{prompt_id}/versions/9", headers=auth)
    assert missing.status_code == 404

    # Alias moves are promotions; resolving returns the pinned body.
    alias = client.put(f"/v1/prompts/{prompt_id}/aliases/prod", headers=auth, json={"version": 1})
    assert alias.status_code == 200, alias.text
    assert alias.json()["version"] == 1

    moved = client.put(f"/v1/prompts/{prompt_id}/aliases/prod", headers=auth, json={"version": 2})
    assert moved.json()["version"] == 2
    assert moved.json()["id"] == alias.json()["id"]  # same row, moved pointer

    resolved = client.get(f"/v1/prompts/{prompt_id}/aliases/prod", headers=auth)
    assert resolved.status_code == 200
    assert resolved.json()["version"] == 2
    assert resolved.json()["alias"] == "prod"

    bad_target = client.put(
        f"/v1/prompts/{prompt_id}/aliases/staging", headers=auth, json={"version": 99}
    )
    assert bad_target.status_code == 404

    unknown_alias = client.get(f"/v1/prompts/{prompt_id}/aliases/nope", headers=auth)
    assert unknown_alias.status_code == 404


def test_config_versions(client: TestClient, auth: dict[str, str]) -> None:
    first = client.post(
        "/v1/configs",
        headers=auth,
        json={"kind": "judge", "name": "correctness", "payload": {"model": "m1", "temperature": 0}},
    )
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    assert first.json()["id"].startswith("cfgv_")

    second = client.post(
        "/v1/configs",
        headers=auth,
        json={"kind": "judge", "name": "correctness", "payload": {"model": "m2"}},
    )
    assert second.json()["version"] == 2

    latest = client.get(
        "/v1/configs/latest", headers=auth, params={"kind": "judge", "name": "correctness"}
    )
    assert latest.status_code == 200
    assert latest.json()["version"] == 2
    assert latest.json()["payload"] == {"model": "m2"}

    listing = client.get("/v1/configs", headers=auth, params={"kind": "judge"})
    assert [row["version"] for row in listing.json()["items"]] == [1, 2]

    missing = client.get(
        "/v1/configs/latest", headers=auth, params={"kind": "gate", "name": "nope"}
    )
    assert missing.status_code == 404


def test_registry_is_project_scoped(
    client: TestClient, auth: dict[str, str], other_project_auth: dict[str, str]
) -> None:
    created = client.post("/v1/prompts", headers=auth, json={"name": "scoped"})
    prompt_id = created.json()["id"]

    other_view = client.get(f"/v1/prompts/{prompt_id}", headers=other_project_auth)
    assert other_view.status_code == 404

    other_list = client.get("/v1/prompts", headers=other_project_auth)
    assert other_list.json()["items"] == []

    # Same name in another project is a different prompt, not a conflict.
    other_created = client.post("/v1/prompts", headers=other_project_auth, json={"name": "scoped"})
    assert other_created.status_code == 201, other_created.text
    assert other_created.json()["id"] != prompt_id

    deleted = client.delete(f"/v1/prompts/{prompt_id}", headers=auth)
    assert deleted.status_code == 204
    assert client.get(f"/v1/prompts/{prompt_id}", headers=auth).status_code == 404


def test_prompt_validation(client: TestClient, auth: dict[str, str]) -> None:
    empty_body = client.post("/v1/prompts", headers=auth, json={"name": "to-delete"})
    prompt_id = empty_body.json()["id"]
    response = client.post(f"/v1/prompts/{prompt_id}/versions", headers=auth, json={"body": ""})
    # The app maps request-validation failures to 400 (invalid_payload).
    assert response.status_code == 400
