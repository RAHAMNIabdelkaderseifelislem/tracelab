"""HTTP client for a registered target.

This is the only place that performs egress to a user's system, so it is also the
place where errors are classified: the classification is the primary evidence the
failure ranker works from, and a wrong class would produce a confidently wrong
diagnosis.

Credentials are read from the environment via `secret_ref` at call time and never
stored, logged or returned (SECURITY_MODEL.md section 6).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

# Error kinds, in the vocabulary the ranker understands.
KIND_OK = "ok"
KIND_TIMEOUT = "timeout"
KIND_TRANSPORT = "transport_error"
KIND_AUTH = "auth_failed"
KIND_RATE_LIMITED = "rate_limited"
KIND_CLIENT_REJECTED = "client_rejected"
KIND_SERVER_ERROR = "server_error"
KIND_INVALID_JSON = "invalid_json"
KIND_EMPTY_RESPONSE = "empty_response"
KIND_TARGET_ERROR = "target_error"

#: Metadata keys that decide whether a response carries L1 evidence.
L1_KEYS = ("usage", "toolCalls", "steps")

MAX_BODY_CHARS = 20_000


@dataclass(frozen=True)
class TargetSpec:
    """The parts of a `Target` row the client needs. Kept separate so the client
    can be unit-tested without a database."""

    endpoint_url: str
    method: str = "POST"
    auth_mode: str = "none"
    auth_header: str = "Authorization"
    secret_ref: str | None = None
    response_config: dict[str, Any] = field(default_factory=dict)

    @property
    def output_path(self) -> str:
        value = self.response_config.get("outputPath")
        return value if isinstance(value, str) and value else "output"


@dataclass(frozen=True)
class TargetCall:
    http_status: int | None
    latency_ms: float | None
    kind: str
    output: Any = None
    envelope: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    level: str = "L0"
    body_preview: str | None = None
    missing_secret: str | None = None


def resolve_credential(spec: TargetSpec) -> tuple[str | None, str | None]:
    """Return (credential, missing_secret_name).

    A named-but-unset secret is a configuration error we surface explicitly rather
    than silently calling the target unauthenticated.
    """
    if spec.auth_mode == "none":
        return None, None
    ref = spec.secret_ref
    if not ref:
        return None, "TRACELAB_TARGET_SECRET_UNSET"
    value = os.environ.get(ref)
    if not value:
        return None, ref
    return value, None


def build_headers(spec: TargetSpec, credential: str | None) -> dict[str, str]:
    headers = {"content-type": "application/json", "accept": "application/json"}
    if credential and spec.auth_mode == "bearer":
        headers[spec.auth_header] = f"Bearer {credential}"
    elif credential and spec.auth_mode == "header":
        headers[spec.auth_header] = credential
    return headers


def classify_status(status: int) -> str:
    if 200 <= status < 300:
        return KIND_OK
    if status in (401, 403):
        return KIND_AUTH
    if status == 429:
        return KIND_RATE_LIMITED
    if 400 <= status < 500:
        return KIND_CLIENT_REJECTED
    return KIND_SERVER_ERROR


def detect_level(envelope: dict[str, Any]) -> str:
    """The level is measured from what came back, never from what was claimed."""
    if any(key in envelope for key in L1_KEYS):
        return "L1"
    return "L0"


def _preview(text: str) -> str:
    if len(text) <= MAX_BODY_CHARS:
        return text
    return text[:MAX_BODY_CHARS] + f"\n... [truncated, {len(text) - MAX_BODY_CHARS} chars omitted]"


def call_target(
    spec: TargetSpec,
    payload: dict[str, Any],
    *,
    timeout_seconds: float = 15.0,
    client: httpx.Client | None = None,
) -> TargetCall:
    """Call the target once and classify the outcome.

    Never raises for target-side problems: a timeout or a 500 is data, and it is
    exactly the data the rest of the pipeline needs.
    """
    credential, missing = resolve_credential(spec)
    if missing:
        return TargetCall(
            http_status=None,
            latency_ms=None,
            kind=KIND_AUTH,
            error={
                "kind": KIND_AUTH,
                "message": f"credential for this target is not configured: {missing} is unset",
                "missingSecret": missing,
            },
            missing_secret=missing,
        )

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_seconds, follow_redirects=False)
    started = time.perf_counter()
    try:
        response = http.request(
            spec.method,
            spec.endpoint_url,
            json=payload,
            headers=build_headers(spec, credential),
            timeout=timeout_seconds,
        )
        latency_ms = (time.perf_counter() - started) * 1000.0
    except httpx.TimeoutException as exc:
        latency_ms = (time.perf_counter() - started) * 1000.0
        return TargetCall(
            http_status=None,
            latency_ms=round(latency_ms, 3),
            kind=KIND_TIMEOUT,
            error={
                "kind": KIND_TIMEOUT,
                "message": f"no response within {timeout_seconds}s",
                "detail": type(exc).__name__,
            },
        )
    except httpx.HTTPError as exc:
        latency_ms = (time.perf_counter() - started) * 1000.0
        return TargetCall(
            http_status=None,
            latency_ms=round(latency_ms, 3),
            kind=KIND_TRANSPORT,
            error={
                "kind": KIND_TRANSPORT,
                "message": f"could not reach the target: {type(exc).__name__}",
                "detail": str(exc)[:500],
            },
        )
    finally:
        if owns_client:
            http.close()

    latency_ms = round(latency_ms, 3)
    text = response.text or ""
    kind = classify_status(response.status_code)

    body: Any = None
    parsed = True
    if text.strip():
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError):
            parsed = False
    else:
        parsed = False

    if kind != KIND_OK:
        return TargetCall(
            http_status=response.status_code,
            latency_ms=latency_ms,
            kind=kind,
            body_preview=_preview(text),
            error={
                "kind": kind,
                "message": f"target returned HTTP {response.status_code}",
                "bodyPreview": _preview(text),
            },
        )

    if not parsed or not isinstance(body, dict):
        return TargetCall(
            http_status=response.status_code,
            latency_ms=latency_ms,
            kind=KIND_INVALID_JSON,
            body_preview=_preview(text),
            error={
                "kind": KIND_INVALID_JSON,
                "message": "target returned a 2xx response that is not a JSON object",
                "bodyPreview": _preview(text),
            },
        )

    envelope = body
    output = envelope.get(spec.output_path, envelope)
    level = detect_level(envelope)

    target_error = envelope.get("error")
    if target_error:
        message = (
            target_error.get("message") if isinstance(target_error, dict) else str(target_error)
        )
        return TargetCall(
            http_status=response.status_code,
            latency_ms=latency_ms,
            kind=KIND_TARGET_ERROR,
            output=output,
            envelope=envelope,
            level=level,
            body_preview=_preview(text),
            error={"kind": KIND_TARGET_ERROR, "message": f"target reported an error: {message}"},
        )

    return TargetCall(
        http_status=response.status_code,
        latency_ms=latency_ms,
        kind=KIND_OK,
        output=output,
        envelope=envelope,
        level=level,
        body_preview=_preview(text),
    )


def probe(
    spec: TargetSpec, *, timeout_seconds: float = 10.0, client: httpx.Client | None = None
) -> TargetCall:
    """Connectivity probe with a minimal, documented payload."""
    return call_target(
        spec,
        {"caseId": "probe", "input": {"probe": True}, "metadata": {"probe": True}},
        timeout_seconds=timeout_seconds,
        client=client,
    )
