"""MCP connector (v0.8.0): initialize handshake, tools/call, tool errors.

The fake server is a real socket speaking Streamable HTTP shapes: JSON
responses, an SSE-framed response with an interleaved notification, a tool
error (``isError`` — a result, not a failure), and a JSON-RPC error.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import make_dataset, start_run, wait_for
from tests.server_helpers import LocalServer, RecordedRequest, json_reply
from tracelab_server.config import reset_settings_cache
from tracelab_server.connectors import get as get_connector
from tracelab_server.connectors.base import ConfigError


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


class FakeMcp:
    """One MCP endpoint; ``mode`` picks the tools/call failure shape."""

    def __init__(self, mode: str = "json") -> None:
        self.mode = mode
        self.requests: list[tuple[dict[str, Any], dict[str, str]]] = []

    def reply(self, request: RecordedRequest) -> tuple[int, bytes, dict[str, str]]:
        payload = request.json()
        self.requests.append((payload, request.headers))
        method = payload.get("method")
        if method == "initialize":
            return json_reply(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake-mcp", "version": "1.0"},
                    },
                },
                headers={"mcp-session-id": "sess-xyz"},
            )
        if method == "notifications/initialized":
            return 202, b"", {}
        if method == "tools/call":
            params = payload.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if self.mode == "rpc_error":
                return json_reply(
                    {
                        "jsonrpc": "2.0",
                        "id": payload.get("id"),
                        "error": {"code": -32602, "message": "invalid params: prompt required"},
                    }
                )
            if self.mode == "tool_error":
                result: dict[str, Any] = {
                    "content": [{"type": "text", "text": "tool exploded: bad input"}],
                    "isError": True,
                }
            else:
                if "prompt" in args:
                    echoed = str(args["prompt"])
                else:
                    echoed = "|".join(f"{k}={v}" for k, v in sorted(args.items()))
                result = {
                    "content": [{"type": "text", "text": f"{name}:{echoed}"}],
                    "isError": False,
                }
            message = {"jsonrpc": "2.0", "id": payload.get("id"), "result": result}
            if self.mode == "sse":
                progress = {
                    "jsonrpc": "2.0",
                    "method": "notifications/progress",
                    "params": {"progress": 1},
                }
                body = (
                    f"event: message\ndata: {json.dumps(progress)}\n\n"
                    f"event: message\ndata: {json.dumps(message)}\n\n"
                )
                return 200, body.encode(), {"content-type": "text/event-stream"}
            return json_reply(message)
        return json_reply(
            {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32601, "message": f"unknown method {method}"},
            }
        )


@pytest.fixture
def mcp() -> Any:
    agent = FakeMcp()
    instance = LocalServer(agent.reply)
    yield instance, agent  # type: ignore[misc]
    instance.close()


def make_mcp_target(
    client: TestClient, auth: dict[str, str], server: LocalServer, **config_overrides: Any
) -> dict[str, Any]:
    config: dict[str, Any] = {"url": f"{server.url}/mcp", "tool": "echo"}
    config.update(config_overrides)
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "mcp-demo",
            "environment": "sandbox",
            "connectorKind": "mcp",
            "config": config,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _run_one(
    client: TestClient, auth: dict[str, str], server: LocalServer, content: str, **config: Any
) -> dict[str, Any]:
    target = make_mcp_target(client, auth, server, **config)
    dataset = make_dataset(client, auth, content=content)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "output.exact", "tools.expected"],
    )
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    return {"run": run, "cases": cases}


def test_mcp_call_end_to_end(client: TestClient, auth: dict[str, str], mcp: Any) -> None:
    server, agent = mcp
    content = (
        "\n".join(
            [
                json.dumps(
                    {"input": "hello", "expectedOutput": "echo:hello", "expectedTools": ["echo"]}
                ),
                json.dumps(
                    {
                        "input": {"tool": "add", "a": 1, "b": 2},
                        "expectedOutput": "add:a=1|b=2",
                        "expectedTools": ["add"],
                    }
                ),
            ]
        )
        + "\n"
    )
    result = _run_one(client, auth, server, content)
    run, cases = result["run"], result["cases"]

    assert run["status"] == "succeeded", run
    assert run["level"] == "L1"  # the tool call itself is the evidence
    first, second = cases
    # output is the raw MCP result object; the readable text is outputText.
    assert first["outputText"] == "echo:hello"
    assert first["output"]["content"][0]["text"] == "echo:hello"
    assert first["toolCalls"] == [{"name": "echo", "arguments": {"prompt": "hello"}}]
    # Dict input routes by input.tool; the rest becomes the arguments.
    assert second["toolCalls"] == [{"name": "add", "arguments": {"a": 1, "b": 2}}]
    scores = {s["metric"]: s["value"] for s in first["scores"]}
    assert scores["output.exact"] == 1.0
    assert scores["tools.expected"] == 1.0

    # The handshake happened before the first call, and the session header
    # was echoed on it. (Two cases run concurrently, so requests interleave;
    # assert on the position of the first tools/call, not absolute indexes.)
    methods = [payload.get("method") for payload, _headers in agent.requests]
    first_call = methods.index("tools/call")
    assert methods[0] == "initialize"
    assert "notifications/initialized" in methods[:first_call]
    init_payload = agent.requests[0][0]
    assert init_payload["params"]["protocolVersion"] == "2025-03-26"
    call_headers = agent.requests[first_call][1]
    assert call_headers.get("mcp-session-id") == "sess-xyz"
    assert call_headers.get("mcp-protocol-version") == "2025-03-26"
    assert "text/event-stream" in (call_headers.get("accept") or "")


def test_mcp_sse_framed_response(client: TestClient, auth: dict[str, str], mcp: Any) -> None:
    server, agent = mcp
    agent.mode = "sse"
    content = json.dumps({"input": "hello", "expectedOutput": "echo:hello"}) + "\n"
    result = _run_one(client, auth, server, content)
    assert result["run"]["status"] == "succeeded", result["run"]
    assert result["cases"][0]["outputText"] == "echo:hello"


def test_mcp_tool_error_is_a_result_not_a_failure(
    client: TestClient, auth: dict[str, str], mcp: Any
) -> None:
    server, agent = mcp
    agent.mode = "tool_error"
    content = json.dumps({"input": "hello"}) + "\n"
    result = _run_one(client, auth, server, content)
    assert result["run"]["status"] == "succeeded", result["run"]
    assert result["run"]["errorCases"] == 0
    case = result["cases"][0]
    assert case["status"] == "succeeded"
    assert case["outputText"] == "tool exploded: bad input"
    assert case["toolCalls"][0]["name"] == "echo"


def test_mcp_rpc_error_is_classified(client: TestClient, auth: dict[str, str], mcp: Any) -> None:
    server, agent = mcp
    agent.mode = "rpc_error"
    content = json.dumps({"input": "hello"}) + "\n"
    result = _run_one(client, auth, server, content)
    case = result["cases"][0]
    assert case["status"] == "error"
    # -32602 (invalid params) maps to client_error: a fact about the case,
    # not a reason to retry.
    assert case["errorClass"] == "client_error"
    assert "invalid params" in case["errorMessage"]


def test_mcp_config_validation() -> None:
    connector = get_connector("mcp")
    with pytest.raises(ConfigError) as caught:
        connector.validate_config({})
    assert caught.value.field == "url"
    with pytest.raises(ConfigError):
        connector.validate_config({"url": "http://x.test/mcp", "bogus": 1})
    with pytest.raises(ConfigError):
        connector.validate_config({"url": "http://x.test/mcp", "headers": {"Accept": "text/html"}})
    with pytest.raises(ConfigError):
        connector.validate_config({"url": "http://x.test/mcp", "headers": {"Mcp-Session-Id": "x"}})
    with pytest.raises(ConfigError):
        connector.validate_config({"url": "http://x.test/mcp", "tool": 42})
    # The minimal documented shape validates.
    connector.validate_config({"url": "https://x.test/mcp", "tool": "echo"})


def test_mcp_target_with_bad_config_is_a_400(
    client: TestClient, auth: dict[str, str], mcp: Any
) -> None:
    server, _agent = mcp
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "bad-mcp",
            "environment": "sandbox",
            "connectorKind": "mcp",
            "config": {"url": f"{server.url}/mcp", "surprise": True},
        },
    )
    assert response.status_code == 400, response.text
