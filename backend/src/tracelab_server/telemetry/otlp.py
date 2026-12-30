"""OTLP/HTTP trace ingestion.

The endpoint is ``POST /v1/ingest/otlp/v1/traces`` — the path OpenTelemetry
exporters are configured with by default (``OTEL_EXPORTER_OTLP_ENDPOINT`` plus
``/v1/traces``). Both wire encodings named by the OTLP specification are
accepted:

* ``application/json`` — OTLP/JSON, parsed directly;
* ``application/x-protobuf`` — the protobuf encoding, parsed with the generated
  messages from ``opentelemetry-proto`` and then rendered to the *same* dict shape
  as OTLP/JSON, so there is exactly one translation path and the two encodings
  cannot drift apart.

``Content-Encoding: gzip`` is honoured, because that is what several exporters do
by default and refusing it would look like "OTLP is broken".

What is translated, and what is kept
-----------------------------------
A resource (one ``service.name``, one set of process attributes) becomes a trace;
its spans become our span rows. Attribute handling is the part worth reading:
*every* attribute is stored on the span as it arrived, and the reading of the
GenAI ones — kind, model, provider, usage, payloads, tool calls — is recorded
separately in ``attributes_meta`` together with the mapping version and the list
of attributes that version did not understand. Nothing is paraphrased away.

Two OTLP details that are easy to get wrong and are handled here:

* In protobuf, ``trace_id``/``span_id`` are bytes; the JSON rendering used by
  ``MessageToDict`` emits them as base64, while OTLP/JSON uses hex. Both are
  normalised to lowercase hex, which is what the rest of the product stores.
* ``int64`` fields (``startTimeUnixNano``, ``intValue``) arrive as *strings* in
  OTLP/JSON and as strings in ``MessageToDict`` output. They are parsed as
  integers, never as floats, so nanosecond timestamps do not lose precision.
"""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from tracelab_server.telemetry import semconv

JSON_CONTENT_TYPE: Final = "application/json"
PROTOBUF_CONTENT_TYPE: Final = "application/x-protobuf"

#: OTLP's ``SpanKind``. This is the *call* kind (server/client/…), not the
#: semantic kind; the semantic kind comes from the attributes via ``semconv``.
_SPAN_KIND_NAMES: Final = {
    0: "unspecified",
    1: "internal",
    2: "server",
    3: "client",
    4: "producer",
    5: "consumer",
}

#: Enum name -> number. ``MessageToDict`` renders protobuf enums as their *names*
#: ("STATUS_CODE_OK") while OTLP/JSON carries the numbers, so the protobuf path
#: has to translate them or every protobuf span would read as ``unset``. The
#: cross-encoding test in ``tests/unit/test_otlp_and_semconv.py`` is what caught
#: this, which is the argument for comparing the two paths instead of testing
#: each against itself.
_STATUS_CODES: Final = {
    "STATUS_CODE_UNSET": 0,
    "STATUS_CODE_OK": 1,
    "STATUS_CODE_ERROR": 2,
}
_SPAN_KINDS: Final = {
    "SPAN_KIND_UNSPECIFIED": 0,
    "SPAN_KIND_INTERNAL": 1,
    "SPAN_KIND_SERVER": 2,
    "SPAN_KIND_CLIENT": 3,
    "SPAN_KIND_PRODUCER": 4,
    "SPAN_KIND_CONSUMER": 5,
}


@dataclass
class Translation:
    """The result of reading a request: what we could use, and what we could not.

    OTLP lets a server accept part of a batch (``partialSuccess``); refusing an
    entire export because one span is malformed loses telemetry the caller
    already paid to produce. So the unreadable parts are counted and named here,
    and the route reports them the way the specification asks.
    """

    traces: list[dict[str, Any]] = field(default_factory=list)
    rejected_spans: int = 0
    issues: list[dict[str, Any]] = field(default_factory=list)


class OtlpError(Exception):
    """A request that cannot be read as OTLP. Carries per-item detail."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_otlp",
        issues: list[dict[str, Any]] | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.issues = issues or []


# ---------------------------------------------------------------------------
# Decoding: bytes -> the OTLP/JSON dict shape
# ---------------------------------------------------------------------------


def decode(
    content_type: str | None, body: bytes, content_encoding: str | None = None
) -> dict[str, Any]:
    """Turn a request body into the OTLP/JSON dict shape."""
    if not body:
        raise OtlpError("The request body is empty", code="invalid_otlp")
    payload = _decompress(body, content_encoding)
    media = (content_type or "").split(";")[0].strip().lower()
    if media in {"", JSON_CONTENT_TYPE, "application/json; charset=utf-8", "text/json"}:
        return _decode_json(payload)
    if media in {
        PROTOBUF_CONTENT_TYPE,
        "application/protobuf",
        "application/x-protobuf; charset=utf-8",
    }:
        return _decode_protobuf(payload)
    raise OtlpError(
        f"Unsupported content type {media!r}: OTLP/HTTP is accepted as "
        f"{JSON_CONTENT_TYPE} or {PROTOBUF_CONTENT_TYPE}",
        code="unsupported_media_type",
    )


def _decompress(body: bytes, content_encoding: str | None) -> bytes:
    encoding = (content_encoding or "").strip().lower()
    if encoding in {"", "identity"}:
        return body
    if encoding == "gzip":
        try:
            return gzip.decompress(body)
        except OSError as exc:
            raise OtlpError(f"gzip body could not be decompressed: {exc}") from exc
    raise OtlpError(
        f"Unsupported content encoding {encoding!r}: only gzip and identity are accepted",
        code="unsupported_content_encoding",
    )


def _decode_json(body: bytes) -> dict[str, Any]:
    try:
        document = json.loads(body)
    except json.JSONDecodeError as exc:
        raise OtlpError(f"Body is not valid JSON: {exc.msg} at offset {exc.pos}") from exc
    if not isinstance(document, dict):
        raise OtlpError("Body must be a JSON object (ExportTraceServiceRequest)")
    return document


def _decode_protobuf(body: bytes) -> dict[str, Any]:
    """Parse protobuf with the generated OTLP messages, then render to dicts.

    The dependency is optional at import time so a deployment that only receives
    JSON never needs it; a protobuf request without it is a 415 with a message
    that says what to install or which exporter setting to change.
    """
    try:
        # google.protobuf ships no stubs; the decode below is covered by tests
        # rather than by a signature (same stance as jsonschema in metrics.py).
        from google.protobuf.json_format import MessageToDict  # type: ignore[import-untyped]
        from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise OtlpError(
            "This deployment cannot read OTLP/protobuf: install opentelemetry-proto, "
            "or set OTEL_EXPORTER_OTLP_PROTOCOL=http/json on the exporter",
            code="unsupported_media_type",
        ) from exc

    request = trace_service_pb2.ExportTraceServiceRequest()
    try:
        request.ParseFromString(body)
    except Exception as exc:  # DecodeError, but protobuf's error types move around
        raise OtlpError(f"Body is not a valid ExportTraceServiceRequest: {exc}") from exc
    decoded: dict[str, Any] = MessageToDict(request, preserving_proto_field_name=False)
    return decoded


# ---------------------------------------------------------------------------
# Attribute helpers (shared by both encodings)
# ---------------------------------------------------------------------------


def _any_value(value: Any) -> Any:
    """Unwrap an OTLP ``AnyValue`` (and its JSON encoding) to a Python value."""
    if not isinstance(value, dict):
        return value
    if "stringValue" in value:
        return value["stringValue"]
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "intValue" in value:
        return _as_int(value["intValue"])
    if "doubleValue" in value:
        return float(value["doubleValue"])
    if "bytesValue" in value:
        return base64.b64decode(value["bytesValue"]).hex()
    if "arrayValue" in value:
        values = (value["arrayValue"] or {}).get("values") or []
        return [_any_value(item) for item in values]
    if "kvlistValue" in value:
        return _attributes((value["kvlistValue"] or {}).get("values"))
    return value


def _attributes(items: Any) -> dict[str, Any]:
    """OTLP ``KeyValue`` list -> flat dict. Later keys win, as the spec says."""
    attributes: dict[str, Any] = {}
    if not isinstance(items, list):
        return attributes
    for item in items:
        if not isinstance(item, dict) or "key" not in item:
            continue
        attributes[str(item["key"])] = _any_value(item.get("value"))
    return attributes


def _as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            # int64 fields arrive as decimal strings; never via float, which
            # would round a nanosecond timestamp.
            return int(text)
        except ValueError:
            return default
    return default


def _status_code(value: Any) -> int:
    if isinstance(value, str) and value in _STATUS_CODES:
        return _STATUS_CODES[value]
    return _as_int(value, 0) or 0


def _span_kind(value: Any) -> int:
    if isinstance(value, str) and value in _SPAN_KINDS:
        return _SPAN_KINDS[value]
    return _as_int(value, 0) or 0


def _hex_id(value: Any) -> str | None:
    """Normalise a trace/span id to lowercase hex, whichever encoding it came in.

    OTLP/JSON uses hex; ``MessageToDict`` renders bytes as base64. A 32-hex or
    16-hex string is already what we store; anything else is treated as base64
    and hexlified.
    """
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.hex() or None
    text = str(value).strip()
    if not text:
        return None
    if all(character in "0123456789abcdefABCDEF" for character in text) and len(text) in {16, 32}:
        return text.lower()
    try:
        return base64.b64decode(text, validate=True).hex() or None
    except Exception as exc:  # binascii.Error and friends
        raise OtlpError(f"{text!r} is not a valid hex or base64 span identifier") from exc


def _iso(nanos: Any) -> str | None:
    parsed = _as_int(nanos)
    if parsed is None:
        return None
    return datetime.fromtimestamp(parsed / 1_000_000_000, tz=UTC).isoformat()


# ---------------------------------------------------------------------------
# Translation: OTLP dict -> TraceLab's canonical wire traces
# ---------------------------------------------------------------------------


def to_traces(payload: dict[str, Any], *, project: str) -> Translation:
    """Translate a decoded OTLP request into canonical trace payloads.

    The canonical shape is the one ``/v1/ingest`` already accepts, so OTLP and
    the SDK land in the same rows, through the same service, with the same
    redaction and the same tenancy checks.
    """
    resource_spans = payload.get("resourceSpans") or payload.get("resource_spans") or []
    if not isinstance(resource_spans, list):
        raise OtlpError("resourceSpans must be a list")

    # trace id -> (resource attributes, spans, scope)
    grouped: dict[str, dict[str, Any]] = {}
    rejected = 0
    issues: list[dict[str, Any]] = []

    for resource_index, entry in enumerate(resource_spans):
        if not isinstance(entry, dict):
            rejected += 1
            issues.append(
                {"path": f"resourceSpans[{resource_index}]", "message": "Expected an object"}
            )
            continue
        resource = _attributes((entry.get("resource") or {}).get("attributes"))
        scope_spans = entry.get("scopeSpans") or entry.get("scope_spans") or []
        for scope_index, scope_entry in enumerate(scope_spans):
            if not isinstance(scope_entry, dict):
                rejected += 1
                issues.append(
                    {
                        "path": f"resourceSpans[{resource_index}].scopeSpans[{scope_index}]",
                        "message": "Expected an object",
                    }
                )
                continue
            scope = scope_entry.get("scope") or {}
            for span_index, raw in enumerate(scope_entry.get("spans") or []):
                path = (
                    f"resourceSpans[{resource_index}].scopeSpans[{scope_index}].spans[{span_index}]"
                )
                if not isinstance(raw, dict):
                    rejected += 1
                    issues.append({"path": path, "message": "Expected an object"})
                    continue
                trace_id = _hex_id(raw.get("traceId") or raw.get("trace_id"))
                if not trace_id:
                    rejected += 1
                    issues.append({"path": f"{path}.traceId", "message": "Required"})
                    continue
                bucket = grouped.setdefault(
                    trace_id,
                    {"resource": resource, "scope": scope, "spans": []},
                )
                bucket["spans"].append((raw, path))

    traces: list[dict[str, Any]] = []
    for trace_id, bucket in grouped.items():
        spans, extras = _convert_spans(bucket["spans"], trace_scope=bucket["scope"])
        if not spans:
            rejected += len(bucket["spans"])
            continue
        traces.append(
            _assemble_trace(
                trace_id=trace_id,
                resource=bucket["resource"],
                spans=spans,
                extras=extras,
                project=project,
            )
        )
    if not traces:
        raise OtlpError("No span in this request could be read", issues=issues)
    return Translation(traces=traces, rejected_spans=rejected, issues=issues)


def _convert_spans(
    pairs: list[tuple[dict[str, Any], str]], *, trace_scope: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Spans (and their events) as canonical span dicts, plus translation notes."""
    spans: list[dict[str, Any]] = []
    notes: dict[str, Any] = {"sessionId": None, "userId": None}
    dropped = {"attributes": 0, "events": 0, "links": 0}
    for raw, path in pairs:
        span_id = _hex_id(raw.get("spanId") or raw.get("span_id"))
        if not span_id:
            raise OtlpError(
                "A span is missing spanId",
                issues=[{"path": f"{path}.spanId", "message": "Required"}],
            )
        attributes = _attributes(raw.get("attributes"))
        mapping = semconv.map_attributes(attributes)
        if notes["sessionId"] is None and mapping.session_id:
            notes["sessionId"] = mapping.session_id
        if notes["userId"] is None and mapping.user_id:
            notes["userId"] = mapping.user_id
        status_code = _status_code((raw.get("status") or {}).get("code"))
        status = {1: "ok", 2: "error"}.get(status_code, "unset")
        status_message = (raw.get("status") or {}).get("message")
        meta = mapping.to_meta()
        meta["ingestion"] = "otlp"
        meta["otel"] = {
            "spanKind": _SPAN_KIND_NAMES.get(_span_kind(raw.get("kind")), "unspecified"),
            "scope": {k: trace_scope.get(k) for k in ("name", "version") if trace_scope.get(k)},
        }
        links = raw.get("links") or []
        if links:
            meta["otel"]["links"] = [
                {
                    "traceId": _hex_id(link.get("traceId") or link.get("trace_id")),
                    "spanId": _hex_id(link.get("spanId") or link.get("span_id")),
                    "attributes": _attributes(link.get("attributes")),
                }
                for link in links
                if isinstance(link, dict)
            ]
        for key, attribute_key in (
            ("attributes", "droppedAttributesCount"),
            ("events", "droppedEventsCount"),
            ("links", "droppedLinksCount"),
        ):
            count = _as_int(raw.get(attribute_key), 0) or 0
            if count:
                dropped[key] += count
        if dropped["attributes"] or dropped["events"] or dropped["links"]:
            meta["otel"]["dropped"] = {k: v for k, v in dropped.items() if v}

        error: dict[str, Any] | None = None
        if status == "error":
            error = {"message": status_message or "the target reported an error"}
            if mapping.error_type:
                error["type"] = mapping.error_type
        elif status_message:
            # A message on a non-error span is still information; it goes to the
            # attributes' side of the record rather than inventing an error.
            meta["statusMessage"] = status_message

        start = _iso(raw.get("startTimeUnixNano") or raw.get("start_time_unix_nano"))
        if start is None:
            raise OtlpError(
                "A span is missing startTimeUnixNano",
                issues=[{"path": f"{path}.startTimeUnixNano", "message": "Required"}],
            )
        end = _iso(raw.get("endTimeUnixNano") or raw.get("end_time_unix_nano"))
        duration_ms = None
        if end is not None:
            start_ns = (
                _as_int(raw.get("startTimeUnixNano") or raw.get("start_time_unix_nano"), 0) or 0
            )
            end_ns = _as_int(raw.get("endTimeUnixNano") or raw.get("end_time_unix_nano"), 0) or 0
            duration_ms = max(0.0, (end_ns - start_ns) / 1_000_000)

        spans.append(
            {
                "id": span_id,
                "traceId": "",
                "parentId": _hex_id(raw.get("parentSpanId") or raw.get("parent_span_id")),
                "name": str(raw.get("name") or mapping.component_name or mapping.kind or "span")[
                    :256
                ],
                "type": mapping.kind or "chain",
                "startTime": start,
                "endTime": end,
                "durationMs": duration_ms,
                "status": status,
                "model": mapping.model,
                "provider": mapping.provider,
                "input": mapping.input,
                "output": mapping.output,
                "usage": mapping.usage,
                "costUsd": mapping.cost_usd,
                "attributes": attributes or None,
                "attributesMeta": meta,
                "error": error,
            }
        )
        spans.extend(_event_spans(raw, span_id=span_id))

    return spans, notes


def _event_spans(raw: dict[str, Any], *, span_id: str) -> list[dict[str, Any]]:
    """OTLP span events become ``event`` child spans.

    Events carry their own timestamp and attributes; a child span is the shape
    that keeps them queryable and visible in the waterfall. The id is derived from
    the parent so a re-export (which repeats the same event) upserts instead of
    duplicating, which is the same idempotency rule the rest of ingestion follows.
    """
    events = raw.get("events") or []
    if not isinstance(events, list):
        return []
    children: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        at = _iso(event.get("timeUnixNano") or event.get("time_unix_nano"))
        if at is None:
            continue
        attributes = _attributes(event.get("attributes"))
        children.append(
            {
                "id": f"{span_id}-e{index}"[:64],
                "traceId": "",
                "parentId": span_id,
                "name": str(event.get("name") or "event")[:256],
                "type": "event",
                "startTime": at,
                "endTime": at,
                "durationMs": 0.0,
                "status": "unset",
                "attributes": attributes or None,
                "attributesMeta": {
                    "mappingVersion": semconv.MAPPING_VERSION,
                    "ingestion": "otlp",
                    "eventOf": span_id,
                    "unknown": sorted(attributes),
                    "recognised": [],
                },
            }
        )
    return children


def _assemble_trace(
    *,
    trace_id: str,
    resource: dict[str, Any],
    spans: list[dict[str, Any]],
    extras: dict[str, Any],
    project: str,
) -> dict[str, Any]:
    """One trace, named and timestamped from its resource and its root span."""
    for span in spans:
        span["traceId"] = trace_id
    starts = [span["startTime"] for span in spans if span.get("startTime")]
    timestamp = min(starts) if starts else datetime.now(UTC).isoformat()
    parent_ids = {span.get("parentId") for span in spans}
    roots = [span for span in spans if span["id"] not in parent_ids]
    root = roots[0] if roots else spans[0]

    service_name = resource.get("service.name")
    name = (
        service_name
        if isinstance(service_name, str) and service_name
        else root.get("name", trace_id)
    )
    metadata: dict[str, Any] = {"otel": {"resource": resource}} if resource else {}
    session_id = extras.get("sessionId")
    user_id = extras.get("userId")

    environment = resource.get("deployment.environment.name") or resource.get(
        "deployment.environment"
    )
    release = resource.get("service.version")
    return {
        "id": trace_id,
        "projectId": project,
        "name": str(name)[:256],
        "timestamp": timestamp,
        "sessionId": session_id,
        "userId": user_id,
        "tags": [],
        "metadata": metadata or None,
        "input": root.get("input"),
        "output": root.get("output"),
        "release": release if isinstance(release, str) else None,
        "environment": environment if isinstance(environment, str) else None,
        "spans": spans,
    }
