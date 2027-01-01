"""Target registry API: validation, versioning, credentials, probing."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache

HTTP_CONFIG: dict[str, Any] = {
    "url": "http://127.0.0.1:8811/run",
    "method": "POST",
    "body": {"query": "{{input}}"},
    "response": {"outputPath": "$.output", "toolCallsPath": "$.toolCalls"},
}


def _payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "name": "demo-agent",
        "environment": "sandbox",
        "connectorKind": "http_json",
        "config": HTTP_CONFIG,
    }
    payload.update(overrides)
    return payload


def _create(client: TestClient, auth: dict[str, str], **overrides: Any) -> Any:
    return client.post("/v1/targets", headers=auth, json=_payload(**overrides))


def test_connectors_endpoint_lists_what_the_server_can_call(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = client.get("/v1/connectors", headers=auth)
    assert response.status_code == 200
    kinds = {item["kind"] for item in response.json()["items"]}
    assert kinds == {"http_json", "openai_chat", "sse_stream", "mcp"}
    assert all(item["label"] and item["summary"] for item in response.json()["items"])


def test_create_target_starts_at_version_one(client: TestClient, auth: dict[str, str]) -> None:
    response = _create(client, auth)
    assert response.status_code == 201
    body = response.json()
    assert body["currentVersion"] == 1
    assert body["version"] == 1
    assert len(body["digest"]) == 64
    assert response.headers["x-tracelab-target-version"] == "1"
    assert body["connectorKind"] == "http_json"


@pytest.mark.parametrize(
    ("overrides", "path_fragment"),
    [
        ({"connectorKind": "carrier-pigeon"}, "connectorKind"),
        ({"config": {**HTTP_CONFIG, "url": "ftp://example.com/x"}}, "config.url"),
        ({"config": {**HTTP_CONFIG, "surprise": 1}}, "config.config"),
        ({"config": {"url": "http://x.test/run", "response": {}}}, "config.response"),
        (
            {"config": {**HTTP_CONFIG, "response": {"outputPath": "output"}}},
            "config.response.outputPath",
        ),
        ({"environment": "production-ish"}, "environment"),
        ({"timeoutMs": 5}, "timeoutMs"),
        (
            {"declaredComponents": [{"id": "a", "kind": "wizard", "name": "W"}]},
            "declaredComponents.0.kind",
        ),
    ],
)
def test_invalid_targets_are_rejected_on_write(
    client: TestClient, auth: dict[str, str], overrides: dict[str, Any], path_fragment: str
) -> None:
    response = _create(client, auth, **overrides)
    assert response.status_code == 400, response.text
    issues = response.json()["issues"]
    assert any(path_fragment in issue["path"] for issue in issues), issues


def test_declared_architecture_is_validated(client: TestClient, auth: dict[str, str]) -> None:
    components = [
        {"id": "router", "kind": "agent", "name": "Router"},
        {"id": "search", "kind": "tool", "name": "Search"},
    ]
    ok = _create(
        client,
        auth,
        declaredComponents=components,
        declaredEdges=[{"from": "router", "to": "search", "relation": "calls"}],
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["declaredEdges"] == [{"from": "router", "to": "search", "relation": "calls"}]

    dangling = _create(
        client,
        auth,
        declaredComponents=components,
        declaredEdges=[{"from": "router", "to": "nope"}],
    )
    assert dangling.status_code == 400
    assert "unknown component" in dangling.json()["issues"][0]["message"]


def test_editing_the_callable_shape_creates_a_version(
    client: TestClient, auth: dict[str, str]
) -> None:
    target_id = _create(client, auth).json()["id"]
    response = client.patch(
        f"/v1/targets/{target_id}",
        headers=auth,
        json={"config": {**HTTP_CONFIG, "url": "http://127.0.0.1:8811/v2/run"}},
    )
    assert response.status_code == 200
    assert response.json()["currentVersion"] == 2
    assert response.json()["newVersionCreated"] is True


def test_editing_only_a_description_does_not_create_a_version(
    client: TestClient, auth: dict[str, str]
) -> None:
    """Version numbers must keep meaning "a different way of calling this"."""
    target_id = _create(client, auth).json()["id"]
    response = client.patch(
        f"/v1/targets/{target_id}", headers=auth, json={"description": "now with more words"}
    )
    assert response.status_code == 200
    assert response.json()["currentVersion"] == 1
    assert response.json()["newVersionCreated"] is False
    assert response.json()["description"] == "now with more words"


def test_old_versions_stay_readable(client: TestClient, auth: dict[str, str]) -> None:
    """A run pinned to v1 must still resolve v1 after an edit."""
    target_id = _create(client, auth).json()["id"]
    client.patch(
        f"/v1/targets/{target_id}",
        headers=auth,
        json={"config": {**HTTP_CONFIG, "url": "http://127.0.0.1:8811/v2/run"}},
    )
    current = client.get(f"/v1/targets/{target_id}", headers=auth).json()
    assert current["currentVersion"] == 2
    assert [entry["version"] for entry in current["versions"]] == [1, 2]
    pinned = client.get(f"/v1/targets/{target_id}?version=1", headers=auth).json()
    assert pinned["digest"] == current["versions"][0]["digest"]
    assert pinned["digest"] != current["digest"]


def test_credential_can_be_attached_and_cleared(client: TestClient, auth: dict[str, str]) -> None:
    credential_id = client.post(
        "/v1/credentials",
        headers=auth,
        json={"name": "agent-key", "kind": "encrypted", "value": "sk-live-target"},
    ).json()["id"]
    created = _create(
        client, auth, config={**HTTP_CONFIG, "auth": {"type": "bearer"}}, credentialId=credential_id
    )
    assert created.status_code == 201, created.text
    assert created.json()["credentialId"] == credential_id

    cleared = client.patch(
        f"/v1/targets/{created.json()['id']}", headers=auth, json={"credentialId": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["credentialId"] is None
    # Clearing the credential is a change of callable shape.
    assert cleared.json()["currentVersion"] == 2


def test_a_target_cannot_borrow_another_projects_credential(
    client: TestClient, auth: dict[str, str], engine: Any
) -> None:
    from tracelab_server.db.session import session_scope
    from tracelab_server.tenancy.service import bootstrap

    credential_id = client.post(
        "/v1/credentials",
        headers=auth,
        json={"name": "mine", "kind": "encrypted", "value": "sk-live-mine"},
    ).json()["id"]
    with session_scope() as session:
        sibling = bootstrap(session, project_slug="sibling")
    sibling_auth = {"authorization": f"Bearer {sibling['api_key']}"}
    response = client.post(
        "/v1/targets",
        headers=sibling_auth,
        json=_payload(credentialId=credential_id),
    )
    assert response.status_code == 400
    assert response.json()["issues"][0]["path"] == "credentialId"


def test_targets_are_listed_per_project(
    client: TestClient, auth: dict[str, str], engine: Any
) -> None:
    from tracelab_server.db.session import session_scope
    from tracelab_server.tenancy.service import bootstrap

    _create(client, auth)
    with session_scope() as session:
        sibling = bootstrap(session, project_slug="sibling")
    sibling_auth = {"authorization": f"Bearer {sibling['api_key']}"}
    assert client.get("/v1/targets", headers=sibling_auth).json()["items"] == []
    assert len(client.get("/v1/targets", headers=auth).json()["items"]) == 1


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------


@pytest.fixture
def local_target(monkeypatch: pytest.MonkeyPatch):
    """A real server on loopback, with the documented development switch on."""
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    server = LocalServer(
        lambda request: json_reply(
            {"output": f"echo: {request.json().get('query')}", "toolCalls": [{"name": "echo"}]}
        )
    )
    yield server
    server.close()
    monkeypatch.delenv("TRACELAB_ALLOW_PRIVATE_TARGETS", raising=False)
    reset_settings_cache()


def _target_for(server: LocalServer) -> dict[str, Any]:
    return {
        "url": f"{server.url}/run",
        "method": "POST",
        "body": {"query": "{{input}}"},
        "response": {"outputPath": "$.output", "toolCallsPath": "$.toolCalls"},
    }


def test_probe_succeeds_and_reports_the_observed_level(
    client: TestClient, auth: dict[str, str], local_target: LocalServer
) -> None:
    target_id = _create(client, auth, config=_target_for(local_target)).json()["id"]
    response = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={"input": "hello"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["level"] == "L1"  # the reply revealed tool calls
    assert body["outputPreview"] == "echo: hello"
    assert body["latencyMs"] is not None
    # A probe creates no run and no case.
    assert client.get("/v1/targets", headers=auth).json()["items"][0]["currentVersion"] == 1


def test_probe_of_an_unreachable_target_is_a_200_with_a_failure(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The endpoint answers, the *probe* fails: that is what the button needs."""
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    target_id = _create(
        client, auth, config={**HTTP_CONFIG, "url": "http://127.0.0.1:1/run"}
    ).json()["id"]
    response = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={"input": "x"})
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["errorClass"] in {"transport_error", "timeout"}
    assert response.json()["level"] is None


def test_probe_reports_an_unset_credential_by_name(
    client: TestClient, auth: dict[str, str], local_target: LocalServer
) -> None:
    credential_id = client.post(
        "/v1/credentials",
        headers=auth,
        json={"name": "gateway", "kind": "env_ref", "envVar": "GATEWAY_TOKEN_FOR_TEST"},
    ).json()["id"]
    target_id = _create(
        client,
        auth,
        config={**_target_for(local_target), "auth": {"type": "bearer"}},
        credentialId=credential_id,
    ).json()["id"]
    body = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={}).json()
    assert body["ok"] is False
    assert body["errorClass"] == "credential_unresolved"
    assert "GATEWAY_TOKEN_FOR_TEST" in body["message"]
    assert local_target.requests == []  # no unauthenticated request was sent


def test_probe_refuses_a_private_target_when_the_switch_is_off(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = LocalServer(lambda _r: json_reply({"output": "nope"}))
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "0")
    reset_settings_cache()
    try:
        target_id = _create(client, auth, config=_target_for(server)).json()["id"]
        body = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={}).json()
        assert body["ok"] is False
        assert body["errorClass"] == "ssrf_blocked"
        assert server.requests == []
    finally:
        server.close()


def test_probe_reports_contract_mismatch_by_field(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    server = LocalServer(lambda _r: json_reply({"answer": "wrong shape"}))
    try:
        target_id = _create(client, auth, config=_target_for(server)).json()["id"]
        body = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={}).json()
        assert body["ok"] is False
        assert body["errorClass"] == "contract_mismatch"
        assert "$.output" in body["message"]
    finally:
        server.close()
