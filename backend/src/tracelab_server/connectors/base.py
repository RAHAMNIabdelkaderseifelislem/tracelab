"""The connector contract: one interface, three transports, no surprises.

A connector turns *a dataset item* into *a call against a target* and turns the
target's reply into a fixed envelope. Everything else in the run engine — scoring,
persistence, progress, cost caps — is written against this interface, so adding a
fourth transport later is a class, not a refactor.

The envelope every connector produces::

    output        the answer, as the target returned it (str, dict, list)
    output_text   a text projection for text metrics, or None
    tool_calls    [{"name": ..., "arguments": ...}] as revealed, else []
    usage         {"input": n, "output": n} if revealed, else None
    cost_usd      if revealed, else None
    steps         number of steps if revealed, else None
    level         "L0" | "L1" | "L2" — what this reply actually revealed

``level`` is the honesty mechanism (PR-M19-15): a connector that saw only an HTTP
body is L0 no matter what the target's README claims, and a run's level is the
*weakest* level across its cases.

Failure is data, not an exception escaping to the runner. Each failure carries a
stable ``error_class`` — ``transport_error``, ``timeout``, ``auth_failed``,
``server_error``, ``invalid_json``, ``empty_response``, ``contract_mismatch``,
``rate_limited``, ``ssrf_blocked``, ``credential_unresolved`` — because a report
that says "3 cases failed" is useless while "3 cases failed: contract_mismatch on
field output" is a diagnosis.

**Secrets never reach a log, a trace, an error message or the database.** They are
injected as a header at call time, and every string this module produces has been
through :func:`scrub`, which removes any occurrence of the live secret before it is
stored. The tests assert that by scanning stored rows for the literal value.
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urljoin

import httpx

from tracelab_server.config import get_settings
from tracelab_server.core import ssrf
from tracelab_server.core.jsonpath import MISSING, JsonPathError, resolve, validate

#: Body preview kept for evidence when a call fails. Bounded because the point is
#: to show the operator what came back, not to store the whole response.
PREVIEW_CHARS: Final = 512

#: Largest response body buffered from a target or webhook receiver. The
#: request-side cap (8 MiB, SECURITY_MODEL §6.2) gets a mirror on the way
#: out: without it, a target answering with gigabytes OOMs the worker
#: before any caller sees a byte. Legitimate replies are model outputs and
#: webhook acknowledgements — orders of magnitude below this.
MAX_RESPONSE_BYTES: Final = 8 * 1024 * 1024

#: How many redirects a connector will re-validate before giving up.
MAX_REDIRECTS: Final = 3


class ConfigError(ValueError):
    """A target's connector config is invalid. Raised on write, never on call."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


class ConnectorError(Exception):
    """A call failed in a classified, reportable way."""

    def __init__(
        self,
        error_class: str,
        message: str,
        *,
        status: int | None = None,
        body_preview: str | None = None,
    ) -> None:
        self.error_class = error_class
        self.message = message
        self.status = status
        self.body_preview = body_preview
        super().__init__(message)


#: Headers the run engine owns. A target config may not set them: overriding
#: ``traceparent`` would break the only exact link between a case and its spans.
CORRELATION_HEADERS: Final = (
    "traceparent",
    "tracelab-run-id",
    "tracelab-case-id",
    "tracelab-session-id",
)


@dataclass
class ConnectorRequest:
    """One case, as the connector sees it."""

    input: Any
    expected_output: Any = None
    secret: str | None = None
    timeout_ms: int = 30_000
    #: The item's tags, for connectors that route on them (e.g. a mock-model knob).
    tags: list[str] = field(default_factory=list)
    #: W3C ``traceparent`` for this attempt. A target that propagates context will
    #: hang its spans off this trace, which is how a case and its evidence find
    #: each other. Absent means "not run by the engine" (a probe, a cached call).
    traceparent: str | None = None
    #: Names the case for a target that wants to label its own telemetry without
    #: parsing the trace id out of the header.
    run_id: str | None = None
    case_id: str | None = None
    #: v0.8.0 multi-turn: the conversation so far, oldest first, as
    #: ``{"role": ..., "content": ...}`` dicts. None on a single-turn case —
    #: connectors then behave exactly as they did before multi-turn existed.
    messages: list[dict[str, Any]] | None = None
    #: The conversation's session identifier, stable across its turns, for
    #: targets that keep server-side conversation state keyed by session.
    session_id: str | None = None

    def correlation_headers(self) -> dict[str, str]:
        """The headers that tie a call to the case that caused it.

        Kept in one place so every transport sends the same three, and so none of
        them can be half-implemented: a connector that sends ``traceparent`` but
        not the case id still correlates, while one that sends neither silently
        turns an instrumented target into an ``L0`` one.
        """
        headers: dict[str, str] = {}
        if self.traceparent:
            headers["traceparent"] = self.traceparent
        if self.run_id:
            headers["tracelab-run-id"] = self.run_id
        if self.case_id:
            headers["tracelab-case-id"] = self.case_id
        if self.session_id:
            # Multi-turn (v0.8.0): stable across the conversation's turns, for
            # targets that keep server-side state keyed by session. Absent on
            # single-turn requests, so legacy targets see the same headers.
            headers["tracelab-session-id"] = self.session_id
        return headers


@dataclass
class ConnectorResult:
    """One call, as the run engine sees it."""

    output: Any
    output_text: str | None
    tool_calls: list[dict[str, Any]]
    usage: dict[str, Any] | None
    cost_usd: float | None
    steps: int | None
    level: str
    latency_ms: float
    body_preview: str | None = None
    #: Documents the target said it retrieved, when its reply reveals them. Empty
    #: means "not revealed", not "retrieved nothing" — which is why the retrieval
    #: metrics treat it as an absence of evidence.
    context: list[str] = field(default_factory=list)

    def to_case_fields(self) -> dict[str, Any]:
        return {
            "output": self.output,
            "output_text": self.output_text,
            "tool_calls": self.tool_calls,
            "usage": self.usage,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "context": self.context,
        }


class Connector(ABC):
    """What every transport implements."""

    kind: str = ""

    @abstractmethod
    def validate_config(self, config: dict[str, Any]) -> None:
        """Raise :class:`ConfigError` if ``config`` cannot work.

        Called when a target is created or updated, so the first dataset case is
        not the first time anyone finds out the request template is wrong.
        """

    @abstractmethod
    def call(self, config: dict[str, Any], request: ConnectorRequest) -> ConnectorResult:
        """Perform one call, or raise :class:`ConnectorError`."""


# ---------------------------------------------------------------------------
# Shared validation helpers
# ---------------------------------------------------------------------------


def require_str(config: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = config.get(key)
    if not isinstance(value, str) or (not value and not allow_empty):
        raise ConfigError(key, "Expected a non-empty string")
    return value


def optional_str(config: dict[str, Any], key: str) -> str | None:
    value = config.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(key, "Expected a string")
    return value


def require_path(config: dict[str, Any], key: str) -> str:
    """A JSONPath, validated now rather than at case 37."""
    value = require_str(config, key)
    try:
        validate(value)
    except JsonPathError as exc:
        raise ConfigError(key, str(exc)) from exc
    return value


def optional_path(config: dict[str, Any], key: str) -> str | None:
    value = optional_str(config, key)
    if value is None:
        return None
    try:
        validate(value)
    except JsonPathError as exc:
        raise ConfigError(key, str(exc)) from exc
    return value


def validate_auth(config: dict[str, Any]) -> None:
    """``auth`` describes *where* the secret goes, never the secret itself."""
    auth = config.get("auth")
    if auth is None:
        return
    if not isinstance(auth, dict):
        raise ConfigError("auth", "Expected an object")
    unknown = set(auth) - {"type", "header", "prefix"}
    if unknown:
        raise ConfigError("auth", f"Unknown keys {sorted(unknown)}")
    if auth.get("type") not in {"bearer", "header"}:
        raise ConfigError("auth.type", "Expected 'bearer' or 'header'")
    header = auth.get("header") or "Authorization"
    if not isinstance(header, str) or not header:
        raise ConfigError("auth.header", "Expected a header name")
    prefix = auth.get("prefix", "Bearer " if auth.get("type") == "bearer" else "")
    if not isinstance(prefix, str):
        raise ConfigError("auth.prefix", "Expected a string")


def auth_headers(config: dict[str, Any], secret: str | None) -> dict[str, str]:
    """The credential header, or nothing when the target needs no credential."""
    auth = config.get("auth")
    if not auth or secret is None:
        return {}
    header = auth.get("header") or "Authorization"
    prefix = auth.get("prefix", "Bearer " if auth.get("type") == "bearer" else "")
    return {header: f"{prefix}{secret}"}


def scrub(text: str, secret: str | None) -> str:
    """Remove a live secret from anything about to be stored or logged.

    Last line of defence, not the mechanism: the mechanism is that the secret is
    only ever placed in a header. This catches the case where a target echoes it
    back in an error body — which real targets do.
    """
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def preview(body: bytes | str, secret: str | None) -> str:
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    # Scrub BEFORE truncating: truncating first keeps a secret fragment
    # whenever the secret straddles the preview boundary.
    return scrub(text, secret)[:PREVIEW_CHARS]


# ---------------------------------------------------------------------------
# Templating
# ---------------------------------------------------------------------------


def _lookup(context: dict[str, Any], dotted: str) -> Any:
    """``input.foo.0.bar`` → a value inside the case input, or ``MISSING``."""
    current: Any = context
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return MISSING
    return current


def render(template: Any, context: dict[str, Any]) -> Any:
    """Substitute ``{{expr}}`` in a template.

    Two forms, and the distinction matters for the request shape:

    * the string is *exactly* ``"{{input}}"`` — the value is substituted as-is, so
      an object stays an object and ``{"messages": "{{input}}"}`` would send a
      string where the target expects a list is the user's own doing, visible in
      the config rather than silently coerced here;
    * anything else — text interpolation, with JSON encoding for non-strings so a
      nested object is not rendered as ``{'a': 1}`` (Python repr, invalid JSON).
    """
    if isinstance(template, str):
        stripped = template.strip()
        if stripped.startswith("{{") and stripped.endswith("}}"):
            expr = stripped[2:-2].strip()
            value = _lookup(context, expr)
            if value is MISSING:
                raise ConnectorError(
                    "contract_mismatch", f"request template references {expr!r}, absent in input"
                )
            return value
        out = template
        while "{{" in out and "}}" in out:
            start = out.index("{{")
            end = out.index("}}", start)
            expr = out[start + 2 : end].strip()
            value = _lookup(context, expr)
            if value is MISSING:
                raise ConnectorError(
                    "contract_mismatch", f"request template references {expr!r}, absent in input"
                )
            rendered = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
            out = out[:start] + rendered + out[end + 2 :]
        return out
    if isinstance(template, dict):
        return {key: render(value, context) for key, value in template.items()}
    if isinstance(template, list):
        return [render(value, context) for value in template]
    return template


# ---------------------------------------------------------------------------
# HTTP, pinned to a validated address
# ---------------------------------------------------------------------------


def _guard_settings() -> tuple[bool, list[str]]:
    settings = get_settings()
    return settings.allow_private_targets, ssrf.allowlist_from(settings.target_allowlist)


def http_request(
    *,
    method: str,
    url: str,
    headers: dict[str, str],
    content: bytes | None,
    timeout_ms: int,
    secret: str | None = None,
) -> tuple[httpx.Response, str]:
    """Send one request to a **validated** address, following no redirects blindly.

    The address is resolved and classified once, and the socket is opened to that
    exact address: ``Host`` carries the real name, and ``sni_hostname`` carries it
    for TLS so the certificate is still checked against the name the operator
    typed. A second DNS answer therefore cannot move the connection — the
    rebinding window is closed rather than narrowed.

    Returns ``(response, final_url)``. Redirects are re-validated one hop at a
    time; a hop the guard refuses raises ``ssrf_blocked`` instead of being
    followed to a metadata endpoint.
    """
    allow_private, allowlist = _guard_settings()
    current_url = url
    for hop in range(MAX_REDIRECTS + 1):
        try:
            candidates = ssrf.resolve_all(
                current_url, allow_private=allow_private, allowlist=allowlist
            )
        except ssrf.SsrfError as exc:
            raise ConnectorError(
                "ssrf_blocked",
                f"refused {exc.reason}: {exc.detail or current_url}",
            ) from exc

        response = send_to_candidates(
            candidates=candidates,
            method=method,
            headers=headers,
            content=content,
            timeout_ms=timeout_ms,
            secret=secret,
        )

        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                raise ConnectorError(
                    "contract_mismatch",
                    "redirect without a Location header",
                    status=response.status_code,
                )
            if hop == MAX_REDIRECTS:
                raise ConnectorError(
                    "transport_error",
                    f"more than {MAX_REDIRECTS} redirects",
                    status=response.status_code,
                )
            next_url = urljoin(current_url, location)
            # Validate before following: this is the line that stops a public
            # endpoint from proxying the request to 169.254.169.254.
            try:
                ssrf.resolve_all(next_url, allow_private=allow_private, allowlist=allowlist)
            except ssrf.SsrfError as exc:
                raise ConnectorError("ssrf_blocked", f"refused redirect to {exc.reason}") from exc
            current_url = next_url
            continue
        return response, current_url
    raise ConnectorError("transport_error", "redirect loop")  # pragma: no cover


def send_to_candidates(
    *,
    candidates: list[ssrf.ResolvedTarget],
    method: str,
    headers: dict[str, str],
    content: bytes | None,
    timeout_ms: int,
    secret: str | None,
    user_agent: str = "tracelab-target-connector/0.3",
) -> httpx.Response:
    """Dial the validated addresses in order until one answers.

    A host that publishes both an AAAA and an A record — ``localhost`` is the
    everyday case — must not fail because the first family happens to be
    unreachable. Every candidate has already passed the guard; this is purely
    transport fallback, and the error reported when all of them fail is the last
    one, because that is the one the operator can act on.

    Shared by connector targets and alert webhooks: in both cases the guard
    resolves and validates the name once, and this is the only place a socket
    is opened, so the validated address is the address dialled — DNS is never
    consulted a second time where a rebinding resolver could substitute its
    own answer.
    """
    last_error: Exception | None = None
    for target in candidates:
        request_headers = dict(headers)
        request_headers["Host"] = target.host_header
        try:
            with httpx.Client(
                timeout=timeout_ms / 1000,
                follow_redirects=False,
                headers={"user-agent": user_agent},
            ) as client:
                extensions: dict[str, str] = {}
                if target.scheme == "https":
                    # Present the operator's name in SNI, so the certificate is
                    # verified against the name while the socket is pinned to an
                    # address the resolver cannot change underneath us.
                    extensions["sni_hostname"] = target.host
                # Bounded read: send() would buffer the whole body, so a
                # target answering with gigabytes OOMs this process before
                # any caller sees a byte. Stream and stop at the cap; an
                # over-cap answer is definitive (the remaining candidates
                # would say the same), so it raises straight out instead of
                # falling through to the next address.
                with client.stream(
                    method,
                    target.connect_url,
                    headers=request_headers,
                    content=content,
                    extensions=extensions,
                ) as response:
                    body = bytearray()
                    for chunk in response.iter_bytes(65_536):
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise ConnectorError(
                                "transport_error",
                                f"target response exceeded {MAX_RESPONSE_BYTES} bytes",
                                status=response.status_code,
                            )
                    return httpx.Response(
                        status_code=response.status_code,
                        headers=response.headers,
                        content=bytes(body),
                    )
        except httpx.TimeoutException as exc:
            last_error = exc
        except httpx.HTTPError as exc:
            last_error = exc
    if isinstance(last_error, httpx.TimeoutException):
        raise ConnectorError("timeout", f"target did not answer within {timeout_ms}ms")
    raise ConnectorError(
        "transport_error",
        scrub(f"could not reach target: {last_error}", secret),
    )


def raise_for_status(response: httpx.Response, secret: str | None) -> None:
    """Translate an HTTP status into a classified failure."""
    status = response.status_code
    if status < 400:
        return
    body = preview(response.content, secret)
    if status in {401, 403}:
        raise ConnectorError(
            "auth_failed",
            f"target rejected the credential ({status})",
            status=status,
            body_preview=body,
        )
    if status == 429:
        raise ConnectorError(
            "rate_limited", "target asked to slow down (429)", status=status, body_preview=body
        )
    if status >= 500:
        raise ConnectorError(
            "server_error", f"target returned {status}", status=status, body_preview=body
        )
    raise ConnectorError(
        "client_error", f"target returned {status}", status=status, body_preview=body
    )


def decode_json(response: httpx.Response, secret: str | None) -> Any:
    if not response.content:
        raise ConnectorError("empty_response", "target returned an empty body")
    try:
        return json.loads(response.content)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConnectorError(
            "invalid_json",
            "target returned a body that is not JSON",
            status=response.status_code,
            body_preview=preview(response.content, secret),
        ) from exc


def mapped(document: Any, path: str, *, field_name: str, secret: str | None = None) -> Any:
    """Resolve a mapping path, or fail with the field that was missing."""
    value = resolve(document, path)
    if value is MISSING:
        raise ConnectorError(
            "contract_mismatch",
            f"response has no {field_name} at {path}",
            # Same scrubbing as every other preview: a target that echoes
            # the credential into its body must not store it here either.
            body_preview=preview(json.dumps(document), secret),
        )
    return value


def as_text(value: Any) -> str | None:
    if value is None or value is MISSING:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True)


def tool_calls_from(value: Any) -> list[dict[str, Any]]:
    """Normalise whatever the target calls a tool call into ``[{name, arguments}]``."""
    if value is None or value is MISSING:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        return []
    calls: list[dict[str, Any]] = []
    for entry in value:
        if isinstance(entry, str):
            calls.append({"name": entry, "arguments": None})
            continue
        if not isinstance(entry, dict):
            continue
        function = entry.get("function") if isinstance(entry.get("function"), dict) else entry
        name = function.get("name") if isinstance(function, dict) else None
        if not isinstance(name, str):
            continue
        arguments = function.get("arguments") if isinstance(function, dict) else None
        if isinstance(arguments, str):
            # A gateway may send JSON arguments as a string; a target that sends
            # free text keeps it as text rather than failing the case.
            with suppress(json.JSONDecodeError):
                arguments = json.loads(arguments)
        calls.append({"name": name, "arguments": arguments})
    return calls


def usage_from(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    input_tokens = value.get("input", value.get("prompt_tokens"))
    output_tokens = value.get("output", value.get("completion_tokens"))
    usage: dict[str, Any] = {}
    if isinstance(input_tokens, int):
        usage["input"] = input_tokens
    if isinstance(output_tokens, int):
        usage["output"] = output_tokens
    if usage:
        usage["total"] = sum(usage.values())
    return usage or None


def cost_from(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class _Timer:
    """Wall-clock latency in milliseconds, monotonic."""

    def __enter__(self) -> _Timer:
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1000.0


@contextmanager
def stream_request(
    *,
    method: str,
    url: str,
    headers: dict[str, str],
    content: bytes | None,
    timeout_ms: int,
    secret: str | None = None,
) -> Iterator[httpx.Response]:
    """Open a streaming response against a validated, pinned address.

    Streaming needs the socket kept open while the body is consumed, which the
    buffered :func:`http_request` cannot express, so the same guard is applied
    here and the client's lifetime is the context's.

    Redirects are **not** followed for a stream: an ``text/event-stream`` endpoint
    that answers ``302`` is a configuration mistake, and following it would mean
    re-pinning mid-stream for a body that has not been read yet. The redirect is
    still validated before it is refused, so the error names the real problem.
    """
    allow_private, allowlist = _guard_settings()
    try:
        candidates = ssrf.resolve_all(url, allow_private=allow_private, allowlist=allowlist)
    except ssrf.SsrfError as exc:
        raise ConnectorError("ssrf_blocked", f"refused {exc.reason}: {exc.detail or url}") from exc

    client = httpx.Client(timeout=timeout_ms / 1000, follow_redirects=False)
    try:
        response = None
        last_error: Exception | None = None
        for target in candidates:
            request_headers = dict(headers)
            request_headers["Host"] = target.host_header
            request = client.build_request(
                method, target.connect_url, headers=request_headers, content=content
            )
            if target.scheme == "https":
                request.extensions["sni_hostname"] = target.host
            try:
                response = client.send(request, stream=True)
                break
            except httpx.TimeoutException as exc:
                last_error = exc
            except httpx.HTTPError as exc:
                last_error = exc
        if response is None:
            if isinstance(last_error, httpx.TimeoutException):
                raise ConnectorError("timeout", f"target did not answer within {timeout_ms}ms")
            raise ConnectorError(
                "transport_error", scrub(f"could not reach target: {last_error}", secret)
            )
        try:
            if response.is_redirect:
                location = response.headers.get("location", "")
                try:
                    ssrf.resolve_and_check(
                        urljoin(url, location), allow_private=allow_private, allowlist=allowlist
                    )
                except (ssrf.SsrfError, ValueError) as exc:
                    raise ConnectorError(
                        "ssrf_blocked", "refused redirect on a streaming target"
                    ) from exc
                raise ConnectorError(
                    "contract_mismatch",
                    "streaming target redirected; use the final URL in the target config",
                    status=response.status_code,
                )
            yield response
        finally:
            response.close()
    finally:
        client.close()
