"""POST /v1/prompts/{id}/render (v0.8.1, #38; API_DESIGN §20).

Rendering pins a version (directly, via alias, or latest), substitutes
``{{variables}}`` including dotted paths, and refuses an incomplete
variable set with ``409 missing_variable``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import bootstrap, create_api_key


@pytest.fixture
def other_project_auth() -> dict[str, str]:
    with session_scope() as session:
        other = bootstrap(session, project_slug="render-other-project")
    return {"Authorization": f"Bearer {other['api_key']}"}


@pytest.fixture
def viewer_auth(tenant: dict[str, str]) -> dict[str, str]:
    with session_scope() as session:
        secret = create_api_key(
            session,
            org_id=tenant["org_id"],
            project_id=tenant["project_id"],
            name="render-viewer",
            role="viewer",
        )
    return {"Authorization": f"Bearer {secret}"}


def _prompt_with_versions(client: TestClient, auth: dict[str, str]) -> str:
    created = client.post("/v1/prompts", headers=auth, json={"name": "support.reply"})
    assert created.status_code == 201, created.text
    prompt_id = created.json()["id"]
    v1 = client.post(
        f"/v1/prompts/{prompt_id}/versions",
        headers=auth,
        json={"body": "Hello {{user.name}}, you have {{count}} new tickets."},
    )
    assert v1.status_code == 201, v1.text
    v2 = client.post(
        f"/v1/prompts/{prompt_id}/versions",
        headers=auth,
        json={"body": "Hi {{user.name}} — {{count}} tickets, {{missing_one}} open."},
    )
    assert v2.status_code == 201, v2.text
    return prompt_id


def test_render_pinned_version_substitutes_variables(
    client: TestClient, auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    response = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=auth,
        json={"version": 1, "variables": {"user": {"name": "Ada"}, "count": 3}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == 1
    assert body["alias"] is None
    assert body["rendered"] == "Hello Ada, you have 3 new tickets."


def test_render_defaults_to_latest_and_resolves_alias(
    client: TestClient, auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    variables = {"user": {"name": "Ada"}, "count": 3, "missing_one": "one"}

    latest = client.post(
        f"/v1/prompts/{prompt_id}/render", headers=auth, json={"variables": variables}
    )
    assert latest.json()["version"] == 2
    assert latest.json()["rendered"] == "Hi Ada — 3 tickets, one open."

    alias = client.put(f"/v1/prompts/{prompt_id}/aliases/prod", headers=auth, json={"version": 1})
    assert alias.status_code == 200, alias.text
    via_alias = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=auth,
        json={"alias": "prod", "variables": variables},
    )
    assert via_alias.json()["version"] == 1
    assert via_alias.json()["alias"] == "prod"


def test_render_missing_variable_is_409_naming_the_gap(
    client: TestClient, auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    response = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=auth,
        json={"version": 2, "variables": {"user": {"name": "Ada"}}},
    )
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["error"] == "missing_variable"
    assert body["missing"] == ["count", "missing_one"]


def test_render_rejects_version_and_alias_together(
    client: TestClient, auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    response = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=auth,
        json={"version": 1, "alias": "prod", "variables": {}},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "invalid_payload"


def test_render_is_tenant_isolated(
    client: TestClient, auth: dict[str, str], other_project_auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    response = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=other_project_auth,
        json={"variables": {"user": {"name": "Ada"}, "count": 1, "missing_one": "x"}},
    )
    assert response.status_code == 404, response.text


def test_render_is_read_class_for_viewers(
    client: TestClient, auth: dict[str, str], viewer_auth: dict[str, str]
) -> None:
    prompt_id = _prompt_with_versions(client, auth)
    response = client.post(
        f"/v1/prompts/{prompt_id}/render",
        headers=viewer_auth,
        json={"version": 1, "variables": {"user": {"name": "Ada"}, "count": 0}},
    )
    assert response.status_code == 200, response.text
