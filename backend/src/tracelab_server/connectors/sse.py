"""Server-sent-events connector.

For targets that stream: most chat gateways, every agent framework with a
``stream=True`` mode, and any ``text/event-stream`` endpoint. Two shapes are
supported, because the ecosystem uses both:

* **delta stream** — each event carries a piece of text (``$.delta.text``); the
  connector concatenates them into ``output``.
* **envelope stream** — events carry progress and the last one carries the whole
  answer; ``outputPath`` names it, and it wins over the concatenation.

Usage, cost, tool calls and spans are read from the **last** event that has them,
which is where gateways put them: a stream typically sends deltas first and a
final ``{"usage": …}``. ``[DONE]`` ends the stream, and a stream that ends without
it is not an error — many servers just close the connection.

A stream that produced no text and no envelope is ``empty_response``, not a pass:
silence from a target is a failure to answer, and scoring it as an empty correct
answer would be a lie about the target's quality.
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
    optional_path,
    optional_str,
    raise_for_status,
    render,
    require_str,
    stream_request,
    tool_calls_from,
    usage_from,
    validate_auth,
)
from tracelab_server.core.jsonpath import MISSING, resolve

ALLOWED_KEYS: Final = frozenset(
    {"url", "method", "headers", "body", "textPath", "outputPath", "doneMarker", "response", "auth"}
)
RESPONSE_KEYS: Final = frozenset(
    {"toolCallsPath", "usagePath", "costPath", "stepsPath", "spansPath"}
)
METHODS: Final = frozenset({"GET", "POST"})


class SseStreamConnector(Connector):
    kind = "sse_stream"

    def validate_config(self, config: dict[str, Any]) -> None:
        unknown = set(config) - ALLOWED_KEYS
        if unknown:
            raise ConfigError("config", f"Unknown keys {sorted(unknown)}")
        url = require_str(config, "url")
        if not url.lower().startswith(("http://", "https://")):
            raise ConfigError("url", "Expected an http:// or https:// URL")
        method = config.get("method", "POST")
        if not isinstance(method, str) or method.upper() not in METHODS:
            raise ConfigError("method", f"Expected one of {sorted(METHODS)}")
        text_path = optional_str(config, "textPath")
        output_path = optional_str(config, "outputPath")
        if not text_path and not output_path:
            raise ConfigError("textPath", "A stream needs textPath, outputPath, or both")
        for key in ("textPath", "outputPath"):
            optional_path(config, key)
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
        headers = config.get("headers")
        if headers is not None and (
            not isinstance(headers, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())
        ):
            raise ConfigError("headers", "Expected an object of string values")
        validate_auth(config)

    def call(self, config: dict[str, Any], request: ConnectorRequest) -> ConnectorResult:
        context = {"input": request.input, "expected": request.expected_output}
        url = render(require_str(config, "url"), context)
        method = str(config.get("method", "POST")).upper()
        headers = {"content-type": "application/json", "accept": "text/event-stream"}
        headers.update(render(config.get("headers") or {}, context))
        headers.update(auth_headers(config, request.secret))

        body = config.get("body")
        content: bytes | None = None
        if body is not None:
            rendered = render(body, context)
            content = (
                rendered.encode("utf-8")
                if isinstance(rendered, str)
                else json.dumps(rendered).encode("utf-8")
            )

        text_path = optional_str(config, "textPath")
        output_path = optional_str(config, "outputPath")
        done_marker = config.get("doneMarker", "[DONE]")
        response_config = config.get("response") or {}

        pieces: list[str] = []
        last_envelope: Any = MISSING
        events = 0
        usage: dict[str, Any] | None = None
        cost: float | None = None
        tool_calls: list[dict[str, Any]] = []
        steps: int | None = None
        spans: Any = MISSING

        with (
            _Timer() as timer,
            stream_request(
                method=method,
                url=url,
                headers=headers,
                content=content,
                timeout_ms=request.timeout_ms,
                secret=request.secret,
            ) as response,
        ):
            raise_for_status(response, request.secret)
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" not in content_type and "application/json" not in content_type:
                raise ConnectorError(
                    "contract_mismatch",
                    f"expected text/event-stream, got {content_type or 'no content type'}",
                )
            for line in response.iter_lines():
                line = line.strip()
                if not line or line.startswith(":"):
                    continue  # comment / keep-alive
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == done_marker:
                    break
                if not payload:
                    continue
                events += 1
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    # A plain text delta is legitimate in older servers.
                    if text_path is None:
                        pieces.append(payload)
                    continue
                if text_path:
                    chunk = resolve(event, text_path)
                    if chunk is not MISSING and chunk is not None:
                        pieces.append(chunk if isinstance(chunk, str) else str(chunk))
                if output_path:
                    candidate = resolve(event, output_path)
                    if candidate is not MISSING and candidate is not None:
                        last_envelope = candidate
                if response_config.get("usagePath"):
                    value = resolve(event, response_config["usagePath"])
                    if value is not MISSING:
                        usage = usage_from(value) or usage
                if response_config.get("costPath"):
                    value = resolve(event, response_config["costPath"])
                    if value is not MISSING:
                        cost = cost_from(value) or cost
                if response_config.get("toolCallsPath"):
                    value = resolve(event, response_config["toolCallsPath"])
                    if value is not MISSING:
                        tool_calls = tool_calls_from(value) or tool_calls
                if response_config.get("stepsPath"):
                    value = resolve(event, response_config["stepsPath"])
                    if isinstance(value, int):
                        steps = value
                if response_config.get("spansPath"):
                    value = resolve(event, response_config["spansPath"])
                    if value is not MISSING:
                        spans = value
        latency_ms = timer.elapsed_ms

        if events == 0:
            raise ConnectorError("empty_response", "target sent no events")
        if last_envelope is not MISSING:
            output: Any = last_envelope
        elif pieces:
            output = "".join(pieces)
        else:
            raise ConnectorError("empty_response", "stream produced no text and no output envelope")

        level = "L1" if (tool_calls or usage is not None or steps is not None) else "L0"
        if isinstance(spans, list) and spans:
            level = "L2"
        return ConnectorResult(
            output=output,
            output_text=as_text(output),
            tool_calls=tool_calls,
            usage=usage,
            cost_usd=cost,
            steps=steps,
            level=level,
            latency_ms=latency_ms,
            body_preview=None,
        )


__all__ = ["SseStreamConnector"]
