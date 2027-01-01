"""Model Context Protocol (MCP) connector — Streamable HTTP transport.

Points TraceLab at an MCP tool server: one ``tools/call`` per case, behind
the standard ``initialize`` handshake. The config names the tool and,
optionally, how the case's input becomes the call's arguments:

* ``input.tool`` on a dict input wins, else ``tool`` (config,
  template-rendered) is the default every case on this target calls;
* ``arguments`` (config template, must render to an object), else a dict
  input *is* the arguments (minus a ``tool`` key used for routing), else
  ``{"prompt": <last user text or string input>}``.

A tool that *fails* is not a transport failure: ``result.isError`` comes
back as a normal result whose text is the tool's error, because "the tool
refused" is exactly the evidence tool-misuse and adversarial cases are
scored on. Only protocol-level failures — HTTP status, a JSON-RPC ``error``
object, an unparseable body — become ``ConnectorError``s, with JSON-RPC
codes mapped onto the house classes (server-range codes are retryable,
method-not-found is a contract mismatch, bad params a client error).

Responses may be plain JSON or SSE-framed (``data:`` events), as the
Streamable HTTP transport allows both; notifications interleaved in the
stream are skipped by id.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any, Final

from tracelab_server import VERSION
from tracelab_server.connectors.base import (
    CORRELATION_HEADERS,
    ConfigError,
    Connector,
    ConnectorError,
    ConnectorRequest,
    ConnectorResult,
    _Timer,
    as_text,
    auth_headers,
    http_request,
    preview,
    raise_for_status,
    render,
    require_str,
    scrub,
    validate_auth,
)

ALLOWED_KEYS: Final = frozenset({"url", "tool", "arguments", "headers", "auth", "protocolVersion"})

#: The advertised revision when the target config does not name one. The
#: server's ``initialize`` result may negotiate a different version; we echo
#: *its* choice in ``MCP-Protocol-Version`` rather than insisting on ours.
DEFAULT_PROTOCOL_VERSION: Final = "2025-03-26"

#: Streamable HTTP requires the client to accept both response shapes.
ACCEPT: Final = "application/json, text/event-stream"


def _last_user_text(messages: list[dict[str, Any]] | None) -> str | None:
    """Content of the most recent user turn (same helper as http_json)."""
    if not messages:
        return None
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else None
    return None


def _rpc_error(error: Any, method: str, secret: str | None) -> ConnectorError:
    """Map a JSON-RPC error object onto the house error classes."""
    code = error.get("code") if isinstance(error, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    detail = message if isinstance(message, str) and message else "no message"
    text = scrub(f"MCP {method} failed ({code}): {detail}", secret)
    if isinstance(code, int) and (-32099 <= code <= -32000 or code == -32603):
        return ConnectorError("server_error", text)
    if code == -32601:
        return ConnectorError(
            "contract_mismatch",
            f"target does not implement {method} — is this an MCP endpoint? ({text})",
        )
    if code == -32602:
        return ConnectorError("client_error", text)
    if code in (-32700, -32600):
        return ConnectorError("contract_mismatch", text)
    return ConnectorError("client_error", text)


def _messages_from(response: Any, secret: str | None) -> list[dict[str, Any]]:
    """All JSON-RPC messages in one HTTP response, JSON or SSE-framed."""
    content: bytes = response.content
    if not content:
        raise ConnectorError("empty_response", "target returned an empty body")
    content_type = (response.headers.get("content-type") or "").lower()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConnectorError(
            "invalid_json",
            "target returned a body that is not JSON",
            status=response.status_code,
            body_preview=preview(content, secret),
        ) from exc
    if "text/event-stream" in content_type:
        messages: list[dict[str, Any]] = []
        data_lines: list[str] = []

        def flush() -> None:
            if not data_lines:
                return
            try:
                parsed = json.loads("\n".join(data_lines))
            except json.JSONDecodeError:
                parsed = None  # a ping/comment event; not a response
            if isinstance(parsed, dict):
                messages.append(parsed)
            data_lines.clear()

        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif not line.strip():
                flush()
        flush()
        return messages
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConnectorError(
            "invalid_json",
            "target returned a body that is not JSON",
            status=response.status_code,
            body_preview=preview(content, secret),
        ) from exc
    if isinstance(parsed, list):
        return [entry for entry in parsed if isinstance(entry, dict)]
    return [parsed] if isinstance(parsed, dict) else []


def _response_for(messages: list[dict[str, Any]], rpc_id: int, method: str) -> dict[str, Any]:
    for message in messages:
        if message.get("id") == rpc_id:
            return message
    raise ConnectorError(
        "contract_mismatch",
        f"no JSON-RPC response to {method} (id {rpc_id}) in the reply",
    )


class McpConnector(Connector):
    kind = "mcp"

    def validate_config(self, config: dict[str, Any]) -> None:
        unknown = set(config) - ALLOWED_KEYS
        if unknown:
            raise ConfigError("config", f"Unknown keys {sorted(unknown)}")
        url = require_str(config, "url")
        if not url.lower().startswith(("http://", "https://")):
            raise ConfigError("url", "Expected an http:// or https:// URL")
        tool = config.get("tool")
        if tool is not None and not (isinstance(tool, str) and tool):
            raise ConfigError("tool", "Expected a non-empty tool name (templates allowed)")
        protocol = config.get("protocolVersion")
        if protocol is not None and not (isinstance(protocol, str) and protocol):
            raise ConfigError("protocolVersion", "Expected a non-empty string")
        headers = config.get("headers")
        if headers is not None:
            if not isinstance(headers, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
            ):
                raise ConfigError("headers", "Expected an object of string values")
            forbidden = {
                key
                for key in headers
                if key.lower() in {"host", "content-length", "transfer-encoding", "accept"}
                or key.lower() in CORRELATION_HEADERS
                or key.lower() == "mcp-session-id"
            }
            if forbidden:
                raise ConfigError("headers", f"Reserved headers {sorted(forbidden)}")
        arguments = config.get("arguments")
        if arguments is not None:
            try:
                json.dumps(arguments)
            except (TypeError, ValueError) as exc:
                raise ConfigError("arguments", "Expected JSON-serialisable content") from exc
        validate_auth(config)

    def call(self, config: dict[str, Any], request: ConnectorRequest) -> ConnectorResult:
        last_user = _last_user_text(request.messages)
        context = {
            "input": request.input,
            "expected": request.expected_output,
            "messages": request.messages,
            "sessionId": request.session_id,
            "lastUser": last_user,
        }
        url = render(require_str(config, "url"), context)
        if not isinstance(url, str) or not url:
            raise ConnectorError("contract_mismatch", "MCP url template did not render to a URL")
        tool = self._tool_name(config, request, context)
        arguments = self._arguments(config, request, context, last_user)
        protocol_version = config.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        if not isinstance(protocol_version, str):
            protocol_version = str(protocol_version)

        def base_headers() -> dict[str, str]:
            headers: dict[str, str] = {"content-type": "application/json"}
            headers.update(render(config.get("headers") or {}, context))
            headers.update(auth_headers(config, request.secret))
            # Forced after the template: the transport 406s without both
            # response shapes named, whatever the template said.
            headers["accept"] = ACCEPT
            headers.update(request.correlation_headers())
            return headers

        def post(payload: dict[str, Any], extra: dict[str, str]) -> Any:
            headers = base_headers()
            headers.update(extra)
            response, _final_url = http_request(
                method="POST",
                url=url,
                headers=headers,
                content=json.dumps(payload).encode("utf-8"),
                timeout_ms=request.timeout_ms,
                secret=request.secret,
            )
            return response

        with _Timer() as timer:
            # 1. initialize — negotiates the protocol revision and may hand
            # back a session id the rest of the conversation must echo.
            init_response = post(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": protocol_version,
                        "capabilities": {},
                        "clientInfo": {"name": "tracelab", "version": VERSION},
                    },
                },
                {},
            )
            raise_for_status(init_response, request.secret)
            init_message = _response_for(
                _messages_from(init_response, request.secret), 1, "initialize"
            )
            if "error" in init_message:
                raise _rpc_error(init_message["error"], "initialize", request.secret)
            init_result = init_message.get("result") or {}
            negotiated = (
                init_result.get("protocolVersion") if isinstance(init_result, dict) else None
            )
            if isinstance(negotiated, str) and negotiated:
                protocol_version = negotiated
            session_headers: dict[str, str] = {"MCP-Protocol-Version": protocol_version}
            session_id = init_response.headers.get("mcp-session-id")
            if session_id:
                session_headers["Mcp-Session-Id"] = session_id

            # 2. notifications/initialized — required by the spec, but its
            # failure is never the interesting one: if the endpoint is down,
            # tools/call will say so with a better error.
            with contextlib.suppress(ConnectorError):
                post({"jsonrpc": "2.0", "method": "notifications/initialized"}, session_headers)

            # 3. tools/call — the one logical call this connector exists for.
            call_response = post(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                },
                session_headers,
            )
            raise_for_status(call_response, request.secret)
            call_message = _response_for(
                _messages_from(call_response, request.secret), 2, "tools/call"
            )
            if "error" in call_message:
                raise _rpc_error(call_message["error"], "tools/call", request.secret)
        latency_ms = timer.elapsed_ms

        result = call_message.get("result")
        if not isinstance(result, dict):
            raise ConnectorError(
                "contract_mismatch",
                "tools/call result is not an object",
                body_preview=preview(json.dumps(call_message), request.secret),
            )
        text_parts: list[str] = []
        content = result.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = block.get("text")
                    if isinstance(text, str):
                        text_parts.append(text)
        output_text: str | None = "\n".join(text_parts) if text_parts else None
        if output_text is None:
            # Structured-only results (or a tool error with no text block):
            # the JSON is the output, lossy beats absent for scoring.
            structured = result.get("structuredContent")
            output_text = as_text(structured if structured is not None else result)
        return ConnectorResult(
            output=result,
            output_text=output_text,
            # We made exactly this call; saying so is L1 evidence, and the
            # honest record an adversarial case is scored against.
            tool_calls=[{"name": tool, "arguments": arguments}],
            usage=None,
            cost_usd=None,
            steps=None,
            # A tool result with isError is still a result (see module doc).
            level="L1",
            latency_ms=latency_ms,
            context=[],
            body_preview=None,
        )

    @staticmethod
    def _tool_name(
        config: dict[str, Any], request: ConnectorRequest, context: dict[str, Any]
    ) -> str:
        # Per-case routing beats the target default: a dataset exercising
        # several tools on one server names the tool on the case, and every
        # other case gets config.tool.
        if isinstance(request.input, dict):
            name = request.input.get("tool")
            if isinstance(name, str) and name.strip():
                return name
        raw = config.get("tool")
        if raw is not None:
            rendered = render(raw, context)
            if isinstance(rendered, str) and rendered.strip():
                return rendered
            raise ConnectorError("contract_mismatch", "MCP tool name rendered empty")
        raise ConnectorError(
            "contract_mismatch",
            "no MCP tool named: set config.tool or input.tool on the case",
        )

    @staticmethod
    def _arguments(
        config: dict[str, Any],
        request: ConnectorRequest,
        context: dict[str, Any],
        last_user: str | None,
    ) -> dict[str, Any]:
        if "arguments" in config:
            rendered = render(config["arguments"], context)
            if isinstance(rendered, str):
                try:
                    rendered = json.loads(rendered)
                except json.JSONDecodeError as exc:
                    raise ConnectorError(
                        "contract_mismatch",
                        "MCP arguments template did not render to an object",
                    ) from exc
            if not isinstance(rendered, dict):
                raise ConnectorError(
                    "contract_mismatch",
                    "MCP arguments template did not render to an object",
                )
            return rendered
        payload = request.input
        if isinstance(payload, dict):
            return {key: value for key, value in payload.items() if key != "tool"}
        if isinstance(payload, str):
            return {"prompt": payload}
        if last_user is not None:
            return {"prompt": last_user}
        return {"prompt": as_text(payload) or ""}


__all__ = ["ConnectorError", "McpConnector"]
