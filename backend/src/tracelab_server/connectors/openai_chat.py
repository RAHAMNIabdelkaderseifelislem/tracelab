"""OpenAI-compatible chat connector.

"OpenAI-compatible" is the widest aperture in the market: OpenAI itself, Azure
OpenAI, Together, Groq, Fireworks, OpenRouter, vLLM, Ollama and LM Studio all
answer ``POST {base}/chat/completions`` with the same envelope. One connector
therefore covers a hosted frontier model and a model running on the operator's
laptop, which is what makes the demo and the production path the same code.

The credential is sent as ``Authorization: Bearer …`` (or ``api-key`` for Azure,
via ``auth.header``) and is never part of the request body, so it cannot end up in
a stored payload even if the body is kept for evidence.
"""

from __future__ import annotations

import json
from typing import Any, Final

from tracelab_server.connectors.base import (
    ConfigError,
    Connector,
    ConnectorError,
    ConnectorRequest,
    ConnectorResult,
    _Timer,
    as_text,
    auth_headers,
    cost_from,
    decode_json,
    http_request,
    mapped,
    optional_path,
    optional_str,
    raise_for_status,
    render,
    require_str,
    tool_calls_from,
    usage_from,
    validate_auth,
)

ALLOWED_KEYS: Final = frozenset(
    {"url", "path", "model", "messages", "params", "response", "auth", "stream"}
)
RESPONSE_KEYS: Final = frozenset(
    {"textPath", "toolCallsPath", "usagePath", "costPath", "spansPath"}
)


class OpenAIChatConnector(Connector):
    kind = "openai_chat"

    def validate_config(self, config: dict[str, Any]) -> None:
        unknown = set(config) - ALLOWED_KEYS
        if unknown:
            raise ConfigError("config", f"Unknown keys {sorted(unknown)}")
        url = require_str(config, "url")
        if not url.lower().startswith(("http://", "https://")):
            raise ConfigError("url", "Expected an http:// or https:// base URL")
        require_str(config, "model")
        messages = config.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ConfigError("messages", "Expected at least one message template")
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise ConfigError(f"messages[{index}]", "Expected an object")
            if message.get("role") not in {"system", "user", "assistant"}:
                raise ConfigError(f"messages[{index}].role", "Expected system, user or assistant")
            if "content" not in message:
                raise ConfigError(f"messages[{index}].content", "Required")
        params = config.get("params")
        if params is not None:
            if not isinstance(params, dict):
                raise ConfigError("params", "Expected an object")
            reserved = set(params) & {"model", "messages", "stream"}
            if reserved:
                # These three are built from the connector's own fields; letting
                # params override them makes the stored config a lie.
                raise ConfigError("params", f"Reserved keys {sorted(reserved)}")
        path = config.get("path", "/chat/completions")
        if not isinstance(path, str) or not path.startswith("/"):
            raise ConfigError("path", "Expected a path starting with '/'")
        response = config.get("response") or {}
        if not isinstance(response, dict):
            raise ConfigError("response", "Expected an object")
        try:
            unknown_response = set(response) - RESPONSE_KEYS
            if unknown_response:
                raise ConfigError("response", f"Unknown keys {sorted(unknown_response)}")
            for key in RESPONSE_KEYS:
                optional_path(response, key)
        except ConfigError as exc:
            raise ConfigError(f"response.{exc.field}", exc.message) from exc
        stream = config.get("stream", False)
        if not isinstance(stream, bool):
            raise ConfigError("stream", "Expected a boolean")
        validate_auth(config)

    def call(self, config: dict[str, Any], request: ConnectorRequest) -> ConnectorResult:
        base = require_str(config, "url").rstrip("/")
        path = config.get("path", "/chat/completions")
        url = f"{base}{path}"
        # Multi-turn (v0.8.0): a messages template of exactly "{{messages}}"
        # forwards the whole conversation; {{lastUser}} reaches just the
        # latest user turn. Single-turn configs are untouched.
        last_user = None
        for message in reversed(request.messages or []):
            if isinstance(message, dict) and message.get("role") == "user":
                last_user = (
                    message.get("content") if isinstance(message.get("content"), str) else None
                )
                break
        context = {
            "input": request.input,
            "expected": request.expected_output,
            "messages": request.messages,
            "sessionId": request.session_id,
            "lastUser": last_user,
        }
        messages = render(config["messages"], context)

        body: dict[str, Any] = {
            "model": config["model"],
            "messages": messages,
            "stream": bool(config.get("stream", False)),
        }
        body.update(config.get("params") or {})

        headers = {"content-type": "application/json", "accept": "application/json"}
        headers.update(auth_headers(config, request.secret))
        headers.update(request.correlation_headers())

        with _Timer() as timer:
            response, _final_url = http_request(
                method="POST",
                url=url,
                headers=headers,
                content=json.dumps(body).encode("utf-8"),
                timeout_ms=request.timeout_ms,
                secret=request.secret,
            )
        latency_ms = timer.elapsed_ms
        raise_for_status(response, request.secret)

        if config.get("stream"):
            raise ConnectorError(
                "contract_mismatch",
                "stream=true needs the sse_stream connector; this one reads a single JSON body",
            )
        document = decode_json(response, request.secret)
        response_config = config.get("response") or {}

        text_path = response_config.get("textPath", "$.choices[0].message.content")
        tool_path = response_config.get("toolCallsPath", "$.choices[0].message.tool_calls")
        usage_path = response_config.get("usagePath", "$.usage")
        cost_path = optional_str(response_config, "costPath")

        output = mapped(document, text_path, field_name="message content", secret=request.secret)
        tool_calls = tool_calls_from(_optional_resolve(document, tool_path))
        usage = usage_from(_optional_resolve(document, usage_path))
        cost = cost_from(_optional_resolve(document, cost_path)) if cost_path else None
        spans = _optional_resolve(document, optional_str(response_config, "spansPath") or "")

        level = "L1"  # a chat completion always reveals usage or at least structure
        if isinstance(spans, list) and spans:
            level = "L2"
        return ConnectorResult(
            output=output,
            output_text=as_text(output),
            tool_calls=tool_calls,
            usage=usage,
            cost_usd=cost,
            steps=None,
            level=level,
            latency_ms=latency_ms,
            body_preview=None,
        )


def _optional_resolve(document: Any, path: str | None) -> Any:
    from tracelab_server.core.jsonpath import MISSING, resolve

    if not path:
        return MISSING
    return resolve(document, path)
