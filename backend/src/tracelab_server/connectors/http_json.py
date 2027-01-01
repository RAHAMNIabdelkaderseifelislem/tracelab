"""Generic HTTP + JSON connector.

The transport that makes "point TraceLab at my service" true for any service: a
URL, a method, a request template and a set of JSONPaths saying where the answer,
the tool calls and the usage live in the reply.

The config is validated on write, not on the first case, and unknown keys are
refused: a misspelled ``toolCallPath`` would otherwise silently mean "this target
reveals no tool calls", and the run would report a metric as unavailable for a
reason that is a typo.
"""

from __future__ import annotations

import json
from typing import Any, Final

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
    cost_from,
    decode_json,
    http_request,
    mapped,
    optional_path,
    optional_str,
    raise_for_status,
    render,
    require_path,
    require_str,
    tool_calls_from,
    usage_from,
)
from tracelab_server.core.jsonpath import MISSING, resolve

ALLOWED_KEYS: Final = frozenset({"url", "method", "headers", "body", "response", "auth"})
RESPONSE_KEYS: Final = frozenset(
    {
        "outputPath",
        "textPath",
        "toolCallsPath",
        "usagePath",
        "costPath",
        "stepsPath",
        "spansPath",
        "contextPath",
    }
)
METHODS: Final = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


def _last_user_text(messages: list[dict[str, Any]] | None) -> str | None:
    """Content of the most recent user turn, for ``{{lastUser}}`` templates."""
    if not messages:
        return None
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else None
    return None


class HttpJsonConnector(Connector):
    kind = "http_json"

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
        headers = config.get("headers")
        if headers is not None:
            if not isinstance(headers, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
            ):
                raise ConfigError("headers", "Expected an object of string values")
            forbidden = {
                key
                for key in headers
                if key.lower() in {"host", "content-length", "transfer-encoding"}
                or key.lower() in CORRELATION_HEADERS
            }
            if forbidden:
                # Host is set by the SSRF-pinned connection; letting a template
                # override it would defeat the pinning.
                raise ConfigError("headers", f"Reserved headers {sorted(forbidden)}")
        response = config.get("response")
        if not isinstance(response, dict):
            raise ConfigError("response", "Expected an object with at least outputPath")
        try:
            unknown_response = set(response) - RESPONSE_KEYS
            if unknown_response:
                raise ConfigError("response", f"Unknown keys {sorted(unknown_response)}")
            require_path(response, "outputPath")
            for key in (
                "textPath",
                "toolCallsPath",
                "usagePath",
                "costPath",
                "stepsPath",
                "spansPath",
            ):
                optional_path(response, key)
        except ConfigError as exc:
            # The mapping lives one level down; say so, or the operator hunts for
            # ``outputPath`` at the top level of their config.
            raise ConfigError(f"response.{exc.field}", exc.message) from exc
        body = config.get("body")
        if body is not None:
            try:
                json.dumps(body)
            except (TypeError, ValueError) as exc:
                raise ConfigError("body", "Expected JSON-serialisable content") from exc
        from tracelab_server.connectors.base import validate_auth

        validate_auth(config)

    def call(self, config: dict[str, Any], request: ConnectorRequest) -> ConnectorResult:
        # Multi-turn context (v0.8.0): templates may reference {{messages}},
        # {{sessionId}} or {{lastUser}} alongside the legacy {{input}}.
        last_user = _last_user_text(request.messages)
        context = {
            "input": request.input,
            "expected": request.expected_output,
            "messages": request.messages,
            "sessionId": request.session_id,
            "lastUser": last_user,
        }
        url = render(require_str(config, "url"), context)
        method = str(config.get("method", "POST")).upper()
        headers: dict[str, str] = {
            "content-type": "application/json",
            "accept": "application/json",
        }
        headers.update(render(config.get("headers") or {}, context))
        headers.update(auth_headers(config, request.secret))
        # Set last: the engine's correlation headers are not a default a template
        # can shadow, and a target that rewrote them would silently stop its own
        # spans from joining the case.
        headers.update(request.correlation_headers())

        body = config.get("body")
        content: bytes | None = None
        if body is not None:
            rendered = render(body, context)
            content = (
                rendered.encode("utf-8")
                if isinstance(rendered, str)
                else json.dumps(rendered).encode("utf-8")
            )
        elif request.messages is not None:
            # Multi-turn with no explicit body template: send the whole
            # conversation plus its session id — the shape every chat-style
            # target already understands.
            content = json.dumps(
                {"messages": request.messages, "sessionId": request.session_id}
            ).encode("utf-8")

        with _Timer() as timer:
            response, _final_url = http_request(
                method=method,
                url=url,
                headers=headers,
                content=content,
                timeout_ms=request.timeout_ms,
                secret=request.secret,
            )
        latency_ms = timer.elapsed_ms
        raise_for_status(response, request.secret)
        document = decode_json(response, request.secret)

        response_config = config.get("response") or {}
        output = mapped(
            document,
            require_path(response_config, "outputPath"),
            field_name="output",
            secret=request.secret,
        )
        text_path = optional_str(response_config, "textPath")
        tool_calls = tool_calls_from(
            resolve(document, response_config["toolCallsPath"])
            if response_config.get("toolCallsPath")
            else None
        )
        usage = usage_from(
            resolve(document, response_config["usagePath"])
            if response_config.get("usagePath")
            else None
        )
        cost = cost_from(
            resolve(document, response_config["costPath"])
            if response_config.get("costPath")
            else None
        )
        steps_value = (
            resolve(document, response_config["stepsPath"])
            if response_config.get("stepsPath")
            else MISSING
        )
        spans_value = (
            resolve(document, response_config["spansPath"])
            if response_config.get("spansPath")
            else MISSING
        )

        context_value = (
            resolve(document, response_config["contextPath"])
            if response_config.get("contextPath")
            else MISSING
        )
        # Named apart from the template `context` above: same word, different
        # things, and mypy (rightly) refuses the shadow.
        context_documents: list[str] = []
        if isinstance(context_value, list):
            for entry in context_value:
                if isinstance(entry, str) and entry.strip():
                    context_documents.append(entry)
                elif isinstance(entry, dict):
                    # A document object is common; take its text-ish field rather
                    # than stringifying the whole object into the judge prompt.
                    text = entry.get("text") or entry.get("content") or entry.get("page_content")
                    if isinstance(text, str) and text.strip():
                        context_documents.append(text)

        level = "L0"
        if tool_calls or usage is not None or isinstance(steps_value, int) or context_documents:
            level = "L1"
        if isinstance(spans_value, list) and spans_value:
            level = "L2"

        return ConnectorResult(
            output=output,
            output_text=(as_text(resolve(document, text_path)) if text_path else as_text(output)),
            tool_calls=tool_calls,
            usage=usage,
            cost_usd=cost,
            steps=steps_value if isinstance(steps_value, int) else None,
            level=level,
            latency_ms=latency_ms,
            context=context_documents,
            # No preview on success: the body is already summarised by the
            # mapped envelope, and keeping raw replies would double storage for
            # the one thing nobody reads twice.
            body_preview=None,
        )


__all__ = ["ConnectorError", "HttpJsonConnector"]
