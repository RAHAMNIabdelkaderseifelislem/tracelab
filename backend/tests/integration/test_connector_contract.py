"""Connector contract: envelope mapping, failure classes, SSRF, secret hygiene.

These tests call a **real** local server over a **real** socket. That is the only
way to test the two properties that matter most here:

* the connection goes to the address the guard validated, not to whatever DNS says
  a second time;
* TLS still verifies against the hostname while the socket is pinned to an address,
  which is what makes pinning usable at all.
"""

from __future__ import annotations

import base64
import json
import os

import pytest

from tests.server_helpers import LocalServer, json_reply, self_signed_context, temp_dir
from tracelab_server.config import reset_settings_cache
from tracelab_server.connectors import base as connector_base
from tracelab_server.connectors.base import ConnectorError, ConnectorRequest
from tracelab_server.connectors.http_json import HttpJsonConnector
from tracelab_server.connectors.openai_chat import OpenAIChatConnector
from tracelab_server.connectors.sse import SseStreamConnector

CONFIG = {
    "url": "{url}/run",
    "method": "POST",
    "body": {"query": "{{input}}"},
    "response": {
        "outputPath": "$.output",
        "textPath": "$.output.text",
        "toolCallsPath": "$.toolCalls",
        "usagePath": "$.usage",
        "costPath": "$.costUsd",
        "stepsPath": "$.steps",
    },
}


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Local targets are allowed for this module only.

    This is the documented development escape hatch, set the same way an operator
    would set it: the tests exercise the switch, they do not bypass it.
    """
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    monkeypatch.setenv("TRACELAB_SECRET_KEY", base64.b64encode(b"\x04" * 32).decode())
    reset_settings_cache()
    yield
    reset_settings_cache()


def _config(url: str, **overrides: object) -> dict[str, object]:
    config = json.loads(json.dumps(CONFIG).replace("{url}", url))
    config.update(overrides)
    return config


def test_envelope_is_mapped_and_the_level_reflects_what_was_revealed() -> None:
    server = LocalServer(
        lambda _request: json_reply(
            {
                "output": {"text": "paris is the capital"},
                "toolCalls": [{"name": "search", "arguments": {"q": "capital of france"}}],
                "usage": {"input": 11, "output": 7},
                "costUsd": 0.00042,
                "steps": 3,
            }
        )
    )
    try:
        result = HttpJsonConnector().call(
            _config(server.url), ConnectorRequest(input="capital of france?")
        )
    finally:
        server.close()

    assert result.output == {"text": "paris is the capital"}
    assert result.output_text == "paris is the capital"
    assert result.tool_calls == [{"name": "search", "arguments": {"q": "capital of france"}}]
    assert result.usage == {"input": 11, "output": 7, "total": 18}
    assert result.cost_usd == pytest.approx(0.00042)
    assert result.steps == 3
    # Evidence of metadata is L1; only spans raise it to L2.
    assert result.level == "L1"
    assert server.requests[0].json() == {"query": "capital of france?"}


def test_no_metadata_claims_l0() -> None:
    server = LocalServer(lambda _r: json_reply({"output": "just text"}))
    try:
        result = HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert result.level == "L0"
    assert result.tool_calls == []
    assert result.usage is None


def test_spans_raise_the_level_to_l2() -> None:
    server = LocalServer(
        lambda _r: json_reply({"output": "ok", "spans": [{"name": "retrieve", "durationMs": 4}]})
    )
    try:
        config = _config(server.url)
        config["response"]["spansPath"] = "$.spans"  # type: ignore[index]
        result = HttpJsonConnector().call(config, ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert result.level == "L2"


@pytest.mark.parametrize(
    ("status", "payload", "expected"),
    [
        (401, {"error": "nope"}, "auth_failed"),
        (403, {"error": "nope"}, "auth_failed"),
        (429, {"error": "slow down"}, "rate_limited"),
        (500, {"error": "boom"}, "server_error"),
        (503, {"error": "boom"}, "server_error"),
        (404, {"error": "gone"}, "client_error"),
    ],
)
def test_http_status_is_a_classified_failure(status: int, payload: dict, expected: str) -> None:
    server = LocalServer(lambda _r: json_reply(payload, status=status))
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert caught.value.error_class == expected
    assert caught.value.status == status


def test_a_missing_mapped_field_names_the_field() -> None:
    server = LocalServer(lambda _r: json_reply({"answer": "wrong key"}))
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert caught.value.error_class == "contract_mismatch"
    assert "$.output" in caught.value.message


def test_invalid_json_and_empty_body_are_distinguished() -> None:
    bad = LocalServer(lambda _r: (200, b"<html>not json</html>", {"content-type": "text/html"}))
    empty = LocalServer(lambda _r: (200, b"", {"content-type": "application/json"}))
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(bad.url), ConnectorRequest(input="hi"))
        assert caught.value.error_class == "invalid_json"
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(empty.url), ConnectorRequest(input="hi"))
        assert caught.value.error_class == "empty_response"
    finally:
        bad.close()
        empty.close()


def test_an_unreachable_port_is_transport_error_not_a_crash() -> None:
    with pytest.raises(ConnectorError) as caught:
        HttpJsonConnector().call(
            _config("http://127.0.0.1:1"), ConnectorRequest(input="hi", timeout_ms=1500)
        )
    assert caught.value.error_class in {"transport_error", "timeout"}


def test_private_addresses_are_refused_when_the_switch_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same config that works above must be refused by default."""
    server = LocalServer(lambda _r: json_reply({"output": "should not happen"}))
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "0")
    reset_settings_cache()
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
        assert caught.value.error_class == "ssrf_blocked"
        assert server.requests == []  # nothing was dialled at all
    finally:
        server.close()


def test_redirect_to_metadata_is_refused_and_not_followed() -> None:
    server = LocalServer(
        lambda _r: (302, b"", {"location": "http://169.254.169.254/latest/meta-data/"})
    )
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert caught.value.error_class == "ssrf_blocked"
    assert "link_local" in caught.value.message


def test_redirect_to_a_public_host_is_revalidated_then_followed() -> None:
    """A legitimate redirect still works: the guard is not a blanket refusal."""
    final = LocalServer(lambda _r: json_reply({"output": "arrived"}))
    hop = LocalServer(lambda _r: (307, b"", {"location": f"http://127.0.0.1:{final.port}/final"}))
    try:
        result = HttpJsonConnector().call(_config(hop.url), ConnectorRequest(input="hi"))
        assert result.output == "arrived"
        assert final.requests and final.requests[0].path == "/final"
    finally:
        hop.close()
        final.close()


def test_a_secret_echoed_back_by_the_target_is_scrubbed() -> None:
    """Targets echo credentials in error pages. That must not reach storage."""
    secret = "sk-live-very-secret-value"
    server = LocalServer(
        lambda request: json_reply(
            {"error": f"bad token {request.headers.get('authorization', '')}"}, status=400
        )
    )
    config = _config(server.url)
    config["auth"] = {"type": "bearer"}
    try:
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(config, ConnectorRequest(input="hi", secret=secret))
    finally:
        server.close()
    assert secret not in json.dumps(caught.value.body_preview)
    assert "[REDACTED]" in (caught.value.body_preview or "")


def test_the_secret_reaches_the_target_only_as_a_header() -> None:
    secret = "sk-live-abc"
    server = LocalServer(lambda _r: json_reply({"output": "ok"}))
    config = _config(server.url)
    config["auth"] = {"type": "header", "header": "x-api-key", "prefix": ""}
    try:
        HttpJsonConnector().call(config, ConnectorRequest(input="hi", secret=secret))
    finally:
        server.close()
    recorded = server.requests[0]
    assert recorded.headers["x-api-key"] == secret
    assert secret not in recorded.body.decode()
    # Host is the pinned connection's own header, never the template's.
    assert recorded.headers["host"].startswith("127.0.0.1")


def test_openai_chat_connector_reads_a_chat_completion() -> None:
    server = LocalServer(
        lambda _r: json_reply(
            {
                "choices": [
                    {
                        "message": {
                            "content": "the capital is paris",
                            "tool_calls": [
                                {"function": {"name": "lookup", "arguments": '{"x": 1}'}}
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 5},
            }
        )
    )
    config = {
        "url": server.url,
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "{{input}}"}],
        "params": {"temperature": 0.0},
        "auth": {"type": "bearer"},
    }
    try:
        result = OpenAIChatConnector().call(
            config, ConnectorRequest(input="capital of france?", secret="sk-test")
        )
    finally:
        server.close()
    assert result.output == "the capital is paris"
    assert result.tool_calls == [{"name": "lookup", "arguments": {"x": 1}}]
    assert result.usage == {"input": 9, "output": 5, "total": 14}
    assert result.level == "L1"
    sent = server.requests[0].json()
    assert sent["model"] == "gpt-4o-mini"
    assert sent["temperature"] == 0.0
    assert "sk-test" not in json.dumps(sent)


def test_sse_connector_concatenates_deltas_and_reads_the_final_usage() -> None:
    events = [
        'data: {"delta": {"text": "hello "}}',
        'data: {"delta": {"text": "world"}}',
        'data: {"usage": {"input": 3, "output": 2}}',
        "data: [DONE]",
        "",
    ]

    def reply(_request: object) -> tuple[int, bytes, dict[str, str]]:
        return 200, "\n".join(events).encode(), {"content-type": "text/event-stream"}

    server = LocalServer(reply)
    config = {
        "url": f"{server.url}/stream",
        "textPath": "$.delta.text",
        "response": {"usagePath": "$.usage"},
    }
    try:
        result = SseStreamConnector().call(config, ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert result.output == "hello world"
    assert result.usage == {"input": 3, "output": 2, "total": 5}
    assert result.level == "L1"


def test_sse_stream_with_no_text_is_an_empty_response() -> None:
    server = LocalServer(
        lambda _r: (200, b"data: [DONE]\n\n", {"content-type": "text/event-stream"})
    )
    config = {"url": f"{server.url}/stream", "textPath": "$.delta.text"}
    try:
        with pytest.raises(ConnectorError) as caught:
            SseStreamConnector().call(config, ConnectorRequest(input="hi"))
    finally:
        server.close()
    assert caught.value.error_class == "empty_response"


def test_tls_verifies_the_name_while_the_socket_is_pinned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The load-bearing test for the DNS-rebinding defence.

    The certificate names ``localhost`` only — no IP SAN. The connector resolves
    ``localhost`` to ``127.0.0.1``, connects *to that address*, and presents the
    name in SNI. If the name were not presented, verification would be against
    ``127.0.0.1`` and this would fail with a certificate error; if the pinning were
    dropped, the request would go wherever DNS said a second time.
    """
    directory = temp_dir()
    context, cert_path = self_signed_context(directory)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert_path))
    server = LocalServer(lambda _r: json_reply({"output": "pinned"}), tls=context)
    config = _config(server.localhost_url)
    try:
        result = HttpJsonConnector().call(config, ConnectorRequest(input="hi", timeout_ms=5000))
    finally:
        server.close()
    assert result.output == "pinned"
    # The server saw the name it was addressed by, not the pinned address.
    assert server.requests[0].headers["host"].startswith("localhost")
    for root, _dirs, files in os.walk(directory):
        for name in files:
            os.unlink(os.path.join(root, name))


def test_response_bodies_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """An over-cap body is a classified transport error, not an OOM (§9.6).

    The cap is shrunk through the module constant; the boundary itself is
    inclusive — a body of exactly the cap still reaches the decoder (and
    fails there as invalid JSON, proving the transport accepted it).
    """
    server = LocalServer(lambda _r: (200, b"x" * 4096, {"content-type": "text/plain"}))
    try:
        monkeypatch.setattr(connector_base, "MAX_RESPONSE_BYTES", 1024)
        with pytest.raises(ConnectorError) as caught:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
        assert caught.value.error_class == "transport_error"
        assert "exceeded" in caught.value.message

        monkeypatch.setattr(connector_base, "MAX_RESPONSE_BYTES", 4096)
        with pytest.raises(ConnectorError) as caught_at_cap:
            HttpJsonConnector().call(_config(server.url), ConnectorRequest(input="hi"))
        assert caught_at_cap.value.error_class == "invalid_json"
    finally:
        server.close()
