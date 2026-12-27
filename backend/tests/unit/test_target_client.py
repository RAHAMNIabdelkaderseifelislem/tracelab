"""Error classification over a mocked transport (ADR-0017 test strategy)."""

from __future__ import annotations

import json

import httpx
import pytest

from tracelab.targets import client as target_client


def spec(**overrides: object) -> target_client.TargetSpec:
    base = {"endpoint_url": "http://target.test/run", "auth_mode": "none"}
    base.update(overrides)
    return target_client.TargetSpec(**base)  # type: ignore[arg-type]


def call(handler, **spec_overrides: object) -> target_client.TargetCall:
    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http:
        return target_client.call_target(spec(**spec_overrides), {"input": {}}, client=http)


def test_ok_response_is_l0_without_metadata() -> None:
    result = call(lambda request: httpx.Response(200, json={"output": "hi"}))
    assert result.kind == target_client.KIND_OK
    assert result.output == "hi"
    assert result.level == "L0"


def test_metadata_promotes_to_l1() -> None:
    result = call(
        lambda request: httpx.Response(
            200, json={"output": "hi", "usage": {"totalTokens": 5}, "toolCalls": []}
        )
    )
    assert result.level == "L1"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, "auth_failed"),
        (403, "auth_failed"),
        (429, "rate_limited"),
        (400, "client_rejected"),
        (422, "client_rejected"),
        (500, "server_error"),
        (503, "server_error"),
    ],
)
def test_http_status_classification(status: int, kind: str) -> None:
    result = call(lambda request: httpx.Response(status, json={"error": "x"}))
    assert result.kind == kind
    assert result.http_status == status


def test_non_json_body_is_invalid_json_not_a_crash() -> None:
    result = call(lambda request: httpx.Response(200, text="<html>not json</html>"))
    assert result.kind == target_client.KIND_INVALID_JSON
    assert "html" in (result.body_preview or "")


def test_timeout_is_data_not_an_exception() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    result = call(handler)
    assert result.kind == target_client.KIND_TIMEOUT
    assert result.http_status is None


def test_connection_error_is_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    result = call(handler)
    assert result.kind == target_client.KIND_TRANSPORT


def test_target_reported_error_is_surfaced() -> None:
    result = call(
        lambda request: httpx.Response(
            200, json={"output": None, "error": {"message": "model refused"}}
        )
    )
    assert result.kind == target_client.KIND_TARGET_ERROR
    assert "model refused" in (result.error or {}).get("message", "")


def test_unset_secret_is_reported_by_name_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACME_TOKEN", raising=False)
    result = call(
        lambda request: httpx.Response(200, json={"output": "x"}),
        auth_mode="bearer",
        secret_ref="ACME_TOKEN",
    )
    assert result.kind == target_client.KIND_AUTH
    assert result.missing_secret == "ACME_TOKEN"
    # The error must name the variable, never a value.
    assert "ACME_TOKEN" in json.dumps(result.error)


def test_bearer_credential_is_sent_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACME_TOKEN", "secret-value")
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"output": "x"})

    call(handler, auth_mode="bearer", secret_ref="ACME_TOKEN")
    assert seen["auth"] == "Bearer secret-value"
