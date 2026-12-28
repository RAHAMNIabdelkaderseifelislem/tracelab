"""Authentication, key storage and cross-project isolation."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.factories import trace
from tracelab_server.db.models import ApiKey
from tracelab_server.db.session import get_session_factory
from tracelab_server.tenancy.service import bootstrap, hash_key


def test_writes_require_a_bearer_token(client: TestClient) -> None:
    response = client.post("/v1/ingest", json={"traces": [trace("trc_a")]})
    assert response.status_code == 401
    assert response.json() == {"error": "unauthorized", "message": "Invalid or missing API key"}


def test_a_wrong_key_is_rejected(client: TestClient) -> None:
    response = client.get("/v1/traces", headers={"authorization": "Bearer tl_wrong"})
    assert response.status_code == 401


def test_health_is_open_and_reports_auth_mode(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["auth"] in {"required", "open"}
    assert client.get("/healthz").json() == {"status": "ok"}


def test_keys_are_stored_only_as_digests(engine: Engine, tenant: dict[str, str]) -> None:
    session: Session = get_session_factory()()
    try:
        stored = session.scalars(select(ApiKey)).all()
        assert len(stored) == 1
        row = stored[0]
        assert row.secret_hash == hash_key(tenant["api_key"])
        assert tenant["api_key"] not in row.secret_hash
        assert row.prefix == tenant["api_key"][:11]
        assert len(row.secret_hash) == 64
    finally:
        session.close()


def test_payload_cannot_name_another_project(
    client: TestClient, auth: dict[str, str], engine: Engine
) -> None:
    with get_session_factory()() as session:
        other = bootstrap(session, org_slug="acme", workspace_slug="main", project_slug="other")
        session.commit()

    payload = trace("trc_a")
    payload["projectId"] = "other"
    response = client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)
    assert response.status_code == 403
    assert "other" in response.json()["message"]

    # ... and the same guard applies to the query string.
    assert client.get("/v1/traces?projectId=other", headers=auth).status_code == 403
    assert other["project_slug"] == "other"


def test_traces_of_another_project_are_invisible(client: TestClient, auth: dict[str, str]) -> None:
    client.post("/v1/ingest", json={"traces": [trace("trc_a")]}, headers=auth)
    # A different project's key must not see it, even knowing the id.
    from tracelab_server.db.session import session_scope

    with session_scope() as session:
        other = bootstrap(session, org_slug="acme", workspace_slug="main", project_slug="other")
    other_auth = {"authorization": f"Bearer {other['api_key']}"}

    assert client.get("/v1/traces", headers=other_auth).json()["items"] == []
    assert client.get("/v1/traces/trc_a", headers=other_auth).status_code == 404


def test_validation_errors_use_the_issues_envelope(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = client.post("/v1/ingest", json={"traces": [{"id": "trc_a"}]}, headers=auth)
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "invalid_payload"
    paths = {issue["path"] for issue in body["issues"]}
    assert "traces.0.name" in paths
    assert "traces.0.timestamp" in paths


def test_unknown_fields_are_rejected(client: TestClient, auth: dict[str, str]) -> None:
    payload = trace("trc_a")
    payload["sessionID"] = "typo"
    response = client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)
    assert response.status_code == 400
    assert any(
        "sessionID" in issue["path"] or "extra" in issue["message"]
        for issue in response.json()["issues"]
    )


def test_a_span_may_not_move_between_traces(client: TestClient, auth: dict[str, str]) -> None:
    first = trace("trc_a")
    client.post("/v1/ingest", json={"traces": [first]}, headers=auth)
    hijack = trace("trc_b")
    hijack["spans"][0]["id"] = first["spans"][0]["id"]
    response = client.post("/v1/ingest", json={"traces": [hijack]}, headers=auth)
    assert response.status_code == 403


def test_revoked_key_stops_working(
    client: TestClient, auth: dict[str, str], engine: Engine
) -> None:
    from tracelab_core.clock import now

    with get_session_factory()() as session:
        row = session.scalars(select(ApiKey)).one()
        row.revoked_at = now()
        session.commit()
    assert client.get("/v1/traces", headers=auth).status_code == 401


def test_last_used_is_refreshed_at_most_once_a_minute(
    client: TestClient, auth: dict[str, str]
) -> None:
    """Every request used to write `last_used_at`, turning reads into writes.

    On SQLite that made the API and the worker fight over one write lock; the
    symptom was a 500 (`database is locked`) on ingest while a worker poll was in
    flight. A coarse timestamp is all this field is worth.
    """
    from tracelab_server.db.session import session_scope

    client.get("/v1/traces", headers=auth)
    with session_scope() as session:
        key = session.scalars(select(ApiKey)).first()
        assert key is not None
        first = key.last_used_at
    assert first is not None

    client.get("/v1/traces", headers=auth)
    with session_scope() as session:
        key = session.scalars(select(ApiKey)).first()
        assert key is not None and key.last_used_at == first, "not refreshed within the minute"
