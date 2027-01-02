"""Login sessions, members and API-key lifecycle (v0.8.0, M16).

Covers: login success/failure (generic error), /auth/me, logout revocation,
session expiry, member CRUD + duplicate email, key mint/list/rotate/revoke
(write-only: the secret is returned once and never read back), and role
defaults (HTTP-minted keys/members are viewer unless stated).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tracelab_server.core import passwords as passwords_module
from tracelab_server.core.passwords import iteration_count
from tracelab_server.db.models import OrgMember, UserSession
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy import service as tenancy_service


def _login(
    client: TestClient, auth: dict[str, str], email: str = "op@example.com"
) -> dict[str, Any]:
    created = client.post(
        "/v1/members",
        headers=auth,
        json={"email": email, "password": "correct-horse-9", "role": "annotator"},
    )
    assert created.status_code == 201, created.text
    logged = client.post("/v1/auth/login", json={"email": email, "password": "correct-horse-9"})
    assert logged.status_code == 200, logged.text
    return logged.json()


def test_login_me_and_logout(
    client: TestClient, auth: dict[str, str], tenant: dict[str, str]
) -> None:
    body = _login(client, auth)
    token = body["token"]
    assert token.startswith("tls_")
    assert body["member"]["email"] == "op@example.com"
    assert body["member"]["role"] == "annotator"
    assert "password" not in body["member"]
    assert "passwordHash" not in body["member"]

    headers = {"authorization": f"Bearer {token}"}
    me = client.get("/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["mode"] == "session"
    assert me.json()["role"] == "annotator"
    assert me.json()["memberId"] == body["member"]["id"]

    assert client.post("/v1/auth/logout", headers=headers).status_code == 204
    # Revoked: the same token is dead immediately.
    assert client.get("/v1/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "email,password",
    [("op@example.com", "wrong-password"), ("ghost@example.com", "correct-horse-9")],
)
def test_login_failures_are_generic_401(
    client: TestClient, auth: dict[str, str], email: str, password: str
) -> None:
    _login(client, auth)
    response = client.post("/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 401
    # One message for both unknown email and wrong password: no enumeration.
    assert response.json()["message"] == "Invalid email or password"


def test_expired_session_is_rejected(
    client: TestClient, auth: dict[str, str], tenant: dict[str, str]
) -> None:
    body = _login(client, auth)
    headers = {"authorization": f"Bearer {body['token']}"}
    assert client.get("/v1/auth/me", headers=headers).status_code == 200
    with session_scope() as session:
        row = session.scalar(select(UserSession))
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    assert client.get("/v1/auth/me", headers=headers).status_code == 401


def test_member_crud_and_duplicate_email(client: TestClient, auth: dict[str, str]) -> None:
    created = client.post(
        "/v1/members",
        headers=auth,
        json={"email": "Two@Example.com", "password": "password-123"},
    )
    assert created.status_code == 201
    member = created.json()
    assert member["email"] == "two@example.com"  # normalised
    assert member["role"] == "viewer"  # HTTP default is least privilege

    duplicate = client.post(
        "/v1/members",
        headers=auth,
        json={"email": "two@example.com", "password": "password-123"},
    )
    assert duplicate.status_code == 409

    listed = client.get("/v1/members", headers=auth)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [member["id"]]

    patched = client.patch(f"/v1/members/{member['id']}", headers=auth, json={"role": "annotator"})
    assert patched.status_code == 200
    assert patched.json()["role"] == "annotator"

    assert client.delete(f"/v1/members/{member['id']}", headers=auth).status_code == 204
    assert client.get("/v1/members", headers=auth).json()["items"] == []


def test_api_key_lifecycle_write_only(client: TestClient, auth: dict[str, str]) -> None:
    created = client.post("/v1/api-keys", headers=auth, json={"name": "ci", "role": "annotator"})
    assert created.status_code == 201, created.text
    body = created.json()
    plaintext = body["apiKey"]
    assert plaintext.startswith("tl_")
    assert body["role"] == "annotator"

    # The list view never carries the secret.
    listed = client.get("/v1/api-keys", headers=auth).json()["items"]
    assert all("apiKey" not in item and "secret" not in item for item in listed)
    # The tenant's bootstrap key is also a project key row; ours is among them.
    assert body["id"] in [item["id"] for item in listed]

    headers = {"authorization": f"Bearer {plaintext}"}
    assert client.get("/v1/runs", headers=headers).status_code == 200

    # Rotation: successor works, predecessor dies immediately.
    rotated = client.post(f"/v1/api-keys/{body['id']}/rotate", headers=auth, json={})
    assert rotated.status_code == 200
    successor = rotated.json()["apiKey"]
    assert successor != plaintext
    assert client.get("/v1/runs", headers=headers).status_code == 401
    assert (
        client.get("/v1/runs", headers={"authorization": f"Bearer {successor}"}).status_code == 200
    )

    # Revoke: dead at once, and listed as revoked rather than vanished.
    assert client.delete(f"/v1/api-keys/{rotated.json()['id']}", headers=auth).status_code == 204
    assert (
        client.get("/v1/runs", headers={"authorization": f"Bearer {successor}"}).status_code == 401
    )
    items = client.get("/v1/api-keys", headers=auth).json()["items"]
    by_id = {item["id"]: item for item in items}
    assert by_id[rotated.json()["id"]]["revokedAt"] is not None


def test_http_minted_key_defaults_to_viewer(client: TestClient, auth: dict[str, str]) -> None:
    created = client.post("/v1/api-keys", headers=auth, json={"name": "reader"})
    assert created.status_code == 201
    assert created.json()["role"] == "viewer"
    headers = {"authorization": f"Bearer {created.json()['apiKey']}"}
    assert client.get("/v1/runs", headers=headers).status_code == 200
    assert client.post("/v1/runs", headers=headers, json={}).status_code == 403


def test_deleted_member_sessions_die_with_member(client: TestClient, auth: dict[str, str]) -> None:
    body = _login(client, auth)
    headers = {"authorization": f"Bearer {body['token']}"}
    assert client.get("/v1/auth/me", headers=headers).status_code == 200
    assert client.delete(f"/v1/members/{body['member']['id']}", headers=auth).status_code == 204
    assert client.get("/v1/auth/me", headers=headers).status_code == 401
    # And the account itself is gone: login now fails generically.
    assert (
        client.post(
            "/v1/auth/login",
            json={"email": "op@example.com", "password": "correct-horse-9"},
        ).status_code
        == 401
    )


def test_unknown_email_login_still_verifies_a_password(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Timing equalisation (§3.3): the unknown-email path must pay a real
    verification (against the dummy hash), or response time enumerates
    which emails have accounts."""
    _login(client, auth)
    calls: list[str] = []
    real = tenancy_service.verify_password

    def counting(password: str, stored: str) -> bool:
        calls.append(stored)
        return real(password, stored)

    monkeypatch.setattr(tenancy_service, "verify_password", counting)
    response = client.post(
        "/v1/auth/login", json={"email": "ghost@example.com", "password": "correct-horse-9"}
    )
    assert response.status_code == 401
    assert len(calls) == 1


def test_failed_login_pays_the_timing_floor(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _login(client, auth)
    monkeypatch.setattr(tenancy_service, "verify_password", lambda _pw, _stored: False)
    started = time.monotonic()
    response = client.post(
        "/v1/auth/login", json={"email": "op@example.com", "password": "whatever-123"}
    )
    elapsed = time.monotonic() - started
    assert response.status_code == 401
    assert elapsed >= 0.24


def test_repeated_login_failures_are_rate_limited(client: TestClient, auth: dict[str, str]) -> None:
    _login(client, auth)
    for _ in range(5):
        failed = client.post(
            "/v1/auth/login", json={"email": "op@example.com", "password": "wrong-password"}
        )
        assert failed.status_code == 401
    blocked = client.post(
        "/v1/auth/login", json={"email": "op@example.com", "password": "correct-horse-9"}
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"] == "too_many_requests"
    assert int(blocked.headers["Retry-After"]) >= 1


def test_successful_login_upgrades_legacy_password_hash(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    created = client.post(
        "/v1/members",
        headers=auth,
        json={"email": "legacy@example.com", "password": "correct-horse-9", "role": "viewer"},
    )
    assert created.status_code == 201, created.text
    member_id = created.json()["id"]
    with monkeypatch.context() as patch:
        patch.setattr(passwords_module, "_ITERATIONS", 1000)
        legacy_hash = passwords_module.hash_password("correct-horse-9")
    with session_scope() as session:
        member = session.get(OrgMember, member_id)
        assert member is not None
        member.password_hash = legacy_hash
    assert iteration_count(legacy_hash) == 1000

    logged = client.post(
        "/v1/auth/login", json={"email": "legacy@example.com", "password": "correct-horse-9"}
    )
    assert logged.status_code == 200, logged.text
    with session_scope() as session:
        upgraded = session.get(OrgMember, member_id)
        assert upgraded is not None
        assert iteration_count(upgraded.password_hash) == 600_000
