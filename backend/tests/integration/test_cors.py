"""CORS posture (#30): restrictive default origins, every verb preflightable.

The API keys are bearer secrets, so the default ``cors_allow_origins`` must
not be a wildcard; a deployment opts into ``*`` explicitly. Cross-origin
clients must also be able to reach the mutating verbs the API actually
exposes (PUT/PATCH/DELETE), not just GET/POST.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tracelab_server.api.app import create_app
from tracelab_server.config import Settings, reset_settings_cache

ALLOWED_ORIGIN = "http://localhost:3000"
DISALLOWED_ORIGIN = "https://evil.example"


@pytest.fixture
def default_client(tenant: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """An app built with no CORS env override (the shipped defaults)."""
    monkeypatch.delenv("TRACELAB_CORS_ALLOW_ORIGINS", raising=False)
    reset_settings_cache()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield client
    reset_settings_cache()


@pytest.fixture
def wildcard_client(
    tenant: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """An app with the wildcard explicitly opted into via the environment."""
    monkeypatch.setenv("TRACELAB_CORS_ALLOW_ORIGINS", "*")
    reset_settings_cache()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield client
    reset_settings_cache()


def _preflight(client: TestClient, origin: str, method: str) -> Any:
    return client.options(
        "/v1/prompts",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


def test_default_origins_are_not_a_wildcard() -> None:
    assert Settings().cors_allow_origins != "*"
    assert ALLOWED_ORIGIN in Settings().cors_allow_origins


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_preflight_allows_mutating_verbs_from_default_origin(
    default_client: TestClient, method: str
) -> None:
    response = _preflight(default_client, ALLOWED_ORIGIN, method)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    allowed = response.headers["access-control-allow-methods"]
    for verb in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        assert verb in allowed


def test_preflight_from_disallowed_origin_gets_no_allow_origin_header(
    default_client: TestClient,
) -> None:
    response = _preflight(default_client, DISALLOWED_ORIGIN, "DELETE")
    assert "access-control-allow-origin" not in response.headers


def test_simple_request_from_disallowed_origin_gets_no_allow_origin_header(
    default_client: TestClient,
) -> None:
    response = default_client.get("/openapi.json", headers={"Origin": DISALLOWED_ORIGIN})
    assert "access-control-allow-origin" not in response.headers


def test_wildcard_is_available_by_explicit_opt_in(wildcard_client: TestClient) -> None:
    response = _preflight(wildcard_client, DISALLOWED_ORIGIN, "PATCH")
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
