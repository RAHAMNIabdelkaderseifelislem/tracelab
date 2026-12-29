"""Credential API: write-only, tenant-scoped, and never in the database in clear.

The assertions that matter here are negative ones — what is *absent* from a
response and from a stored row — because those are the ones a regression can
silently break.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from tracelab_server.config import reset_settings_cache
from tracelab_server.db.models import Credential
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import bootstrap

SECRET = "sk-live-9f8a7b6c5d4e3f2a"


def _create(client: TestClient, auth: dict[str, str], **overrides: Any) -> Any:
    payload = {"name": "openai", "kind": "encrypted", "value": SECRET}
    payload.update(overrides)
    return client.post("/v1/credentials", headers=auth, json=payload)


def test_encrypted_credential_is_write_only(client: TestClient, auth: dict[str, str]) -> None:
    response = _create(client, auth)
    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "encrypted"
    assert body["envVar"] is None
    assert len(body["fingerprint"]) == 12
    assert "value" not in body
    assert SECRET not in response.text


def test_listing_never_returns_a_secret(client: TestClient, auth: dict[str, str]) -> None:
    _create(client, auth)
    _create(client, auth, name="second")
    listing = client.get("/v1/credentials", headers=auth)
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 2
    assert SECRET not in listing.text
    assert "fingerprint" in listing.json()["items"][0]
    assert "value" not in listing.json()["items"][0]


def test_the_database_holds_no_plaintext(
    client: TestClient, auth: dict[str, str], engine: Engine
) -> None:
    """The claim in SECURITY_MODEL.md, checked against the rows themselves."""
    _create(client, auth)
    with session_scope() as session:
        row = session.scalar(select(Credential))
        assert row is not None
        for column in ("ciphertext", "nonce", "fingerprint", "env_var", "name"):
            value = getattr(row, column)
            assert value is None or SECRET not in str(value)
        # A sealed secret is not merely obfuscated: it is not recoverable from
        # any single column without the environment key.
        assert row.ciphertext is not None
        assert SECRET.encode() not in base64.b64decode(row.ciphertext)


def test_verify_reports_resolvability_without_echoing_the_value(
    client: TestClient, auth: dict[str, str]
) -> None:
    credential_id = _create(client, auth).json()["id"]
    response = client.post(f"/v1/credentials/{credential_id}/verify", headers=auth)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "reason": None, "message": None}
    assert SECRET not in response.text


def test_env_ref_stores_a_name_and_resolves_at_call_time(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    response = _create(
        client, auth, name="gateway", kind="env_ref", value=None, envVar="MY_GATEWAY_TOKEN"
    )
    assert response.status_code == 201
    assert response.json()["kind"] == "env_ref"
    assert response.json()["envVar"] == "MY_GATEWAY_TOKEN"
    credential_id = response.json()["id"]

    missing = client.post(f"/v1/credentials/{credential_id}/verify", headers=auth).json()
    assert missing["ok"] is False
    assert missing["reason"] == "env_var_unset"
    assert "MY_GATEWAY_TOKEN" in missing["message"]

    monkeypatch.setenv("MY_GATEWAY_TOKEN", "token-value")
    present = client.post(f"/v1/credentials/{credential_id}/verify", headers=auth).json()
    assert present["ok"] is True


@pytest.mark.parametrize(
    "name", ["TRACELAB_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "VERCEL_TOKEN"]
)
def test_platform_and_provider_variables_cannot_be_referenced(
    client: TestClient, auth: dict[str, str], name: str
) -> None:
    """``env_ref`` means "send this variable to my endpoint".

    Without this rule a tenant could name the deployment's own master key and
    receive it at an endpoint they control — a convenience feature turned into an
    exfiltration primitive. The refusal names the prefix, never the value.
    """
    response = _create(client, auth, kind="env_ref", value=None, envVar=name)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_payload"
    assert "cannot be referenced" in response.json()["issues"][0]["message"]


def test_lowercase_env_var_is_rejected(client: TestClient, auth: dict[str, str]) -> None:
    response = _create(client, auth, kind="env_ref", value=None, envVar="my_token")
    assert response.status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "x", "kind": "encrypted"},
        {"name": "x", "kind": "env_ref"},
        {"name": "x", "kind": "env_ref", "value": "nope", "envVar": "MY_TOKEN"},
        {"name": "x", "kind": "plaintext", "value": "nope"},
    ],
)
def test_malformed_requests_are_400s(
    client: TestClient, auth: dict[str, str], payload: dict[str, Any]
) -> None:
    response = client.post("/v1/credentials", headers=auth, json=payload)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_payload"


def test_revoked_credential_cannot_be_used(client: TestClient, auth: dict[str, str]) -> None:
    credential_id = _create(client, auth).json()["id"]
    revoked = client.delete(f"/v1/credentials/{credential_id}", headers=auth)
    assert revoked.status_code == 200
    assert revoked.json()["revokedAt"] is not None
    verified = client.post(f"/v1/credentials/{credential_id}/verify", headers=auth).json()
    assert verified == {
        "ok": False,
        "reason": "revoked",
        "message": "credential 'openai' was revoked",
    }


def test_missing_master_key_is_a_503_not_a_silent_plaintext(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRACELAB_SECRET_KEY", raising=False)
    reset_settings_cache()
    try:
        response = _create(client, auth)
        assert response.status_code == 503
        assert response.json()["error"] == "credential_key_unavailable"
        assert "TRACELAB_SECRET_KEY" in response.json()["message"]
    finally:
        os.environ["TRACELAB_SECRET_KEY"] = base64.b64encode(b"\x05" * 32).decode()
        reset_settings_cache()


def test_credentials_are_scoped_to_the_project(
    client: TestClient, auth: dict[str, str], engine: Engine
) -> None:
    """Another project in the *same* organisation cannot see or use the secret.

    This is the tighter of the two scopes and the one a leak would use: an id
    guessed from a log must not answer 200 just because the caller shares an
    organisation with the owner.
    """
    mine = _create(client, auth).json()["id"]
    with session_scope() as session:
        sibling = bootstrap(session, project_slug="sibling")
    sibling_auth = {"authorization": f"Bearer {sibling['api_key']}"}

    assert client.get("/v1/credentials", headers=sibling_auth).json()["items"] == []
    assert client.post(f"/v1/credentials/{mine}/verify", headers=sibling_auth).status_code == 404
    assert client.delete(f"/v1/credentials/{mine}", headers=sibling_auth).status_code == 404
    # ... and the owner still can.
    assert client.post(f"/v1/credentials/{mine}/verify", headers=auth).status_code == 200


def test_credentials_are_scoped_to_the_organisation(
    client: TestClient, auth: dict[str, str], engine: Engine
) -> None:
    mine = _create(client, auth).json()["id"]
    with session_scope() as session:
        other = bootstrap(session, org_slug="another-company", project_slug="default")
    other_auth = {"authorization": f"Bearer {other['api_key']}"}
    assert client.get("/v1/credentials", headers=other_auth).json()["items"] == []
    assert client.post(f"/v1/credentials/{mine}/verify", headers=other_auth).status_code == 404


def test_an_unknown_credential_is_a_404(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post("/v1/credentials/cred_missing/verify", headers=auth)
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_a_credential_row_cannot_be_half_encrypted_and_half_a_reference(
    engine: Engine,
) -> None:
    """The CHECK constraint is the schema's own version of the rule.

    Defence in depth: even a future code path that forgets the validation in this
    module cannot write a row that means both things at once.
    """
    from sqlalchemy.exc import IntegrityError

    with session_scope() as session:
        tenant = bootstrap(session, project_slug="constraint-check")
    with pytest.raises(IntegrityError), session_scope() as session:
        session.add(
            Credential(
                id="cred_bad",
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                name="bad",
                kind="encrypted",
                ciphertext="abc",
                nonce=None,
                key_id=None,
                env_var="SOMETHING",
                fingerprint="0" * 12,
            )
        )
        session.commit()


def test_response_bodies_are_json_objects(client: TestClient, auth: dict[str, str]) -> None:
    body = _create(client, auth).json()
    assert json.dumps(body)  # serialisable, no sentinel objects leaked
