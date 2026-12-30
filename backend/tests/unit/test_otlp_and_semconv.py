"""OTLP decoding and the versioned GenAI attribute mapping.

Two things are being pinned here, and they are different in kind:

* **The mapping.** ``telemetry.semconv`` decides that ``gen_ai.usage.input_tokens``
  is our ``usage.input``. Those rules are asserted one by one, because they are the
  part that will change as the GenAI conventions move — a failure here should read
  as "the conventions changed", not as a mysterious regression.
* **The decoding.** OTLP arrives as protobuf or JSON. The protobuf path is checked
  against messages built with the *official* ``opentelemetry-proto`` classes and
  then compared, field by field, with the JSON path's result for the same spans. If
  the two encodings ever drift, that comparison fails.
"""

from __future__ import annotations

import base64
import gzip
import json
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Fixtures: one small agent trace, in both encodings
# ---------------------------------------------------------------------------
from tests.otlp_fixtures import (  # noqa: F401 - re-exported for the tests below
    LLM_SPAN_HEX,
    ROOT_SPAN_HEX,
    START_NS,
    TRACE_ID_HEX,
    _otlp_json_payload,
    _otlp_protobuf_body,
    json_body,
    protobuf_body,
)
from tracelab_server.telemetry import otlp, semconv

# ---------------------------------------------------------------------------
# The mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("chat", "llm"),
        ("text_completion", "llm"),
        ("embeddings", "embedding"),
        ("execute_tool", "tool"),
        ("invoke_agent", "agent"),
        ("retrieval", "retriever"),
        ("store_memory", "memory"),
        ("moderation", "guardrail"),
        ("transfer_to_agent", "handoff"),
    ],
)
def test_gen_ai_operation_selects_the_kind(operation: str, expected: str) -> None:
    mapping = semconv.map_attributes({"gen_ai.operation.name": operation})
    assert mapping.kind == expected
    assert mapping.kind_source == "gen_ai.operation.name"
    assert expected in semconv.SPAN_KINDS


def test_explicit_tracelab_kind_wins_over_the_conventions() -> None:
    mapping = semconv.map_attributes(
        {"tracelab.kind": "guardrail", "gen_ai.operation.name": "chat"}
    )
    assert mapping.kind == "guardrail"
    assert mapping.kind_source == "tracelab.kind"


def test_product_aliases_land_on_the_wire_vocabulary() -> None:
    assert semconv.canonical_kind("model") == "llm"
    assert semconv.canonical_kind("retrieval") == "retriever"
    assert semconv.canonical_kind("LLM") == "llm"
    assert semconv.canonical_kind("not-a-kind") is None


def test_openinference_span_kind_is_understood() -> None:
    mapping = semconv.map_attributes({"openinference.span.kind": "RETRIEVER", "some.key": "x"})
    assert mapping.kind == "retriever"
    assert mapping.kind_source == "openinference.span.kind"
    assert "some.key" in mapping.unknown


def test_unknown_attributes_are_kept_and_named() -> None:
    attributes = {"gen_ai.request.model": "gpt-4o", "acme.tenant": "acme", "weird": 3}
    mapping = semconv.map_attributes(attributes)
    assert sorted(mapping.unknown) == ["acme.tenant", "weird"]
    assert "gen_ai.request.model" in mapping.recognised
    meta = mapping.to_meta()
    assert meta["mappingVersion"] == semconv.MAPPING_VERSION
    assert meta["unknown"] == ["acme.tenant", "weird"]


def test_usage_payloads_tools_and_context_are_read() -> None:
    mapping = semconv.map_attributes(
        {
            "gen_ai.usage.input_tokens": 10,
            "gen_ai.usage.output_tokens": "7",
            "gen_ai.usage.cache_read.input_tokens": 3,
            "gen_ai.usage.not_a_number": "many",
            "gen_ai.input.messages": [{"role": "user", "content": "hi"}],
            "gen_ai.output.messages": [{"role": "assistant", "content": "hello"}],
            "gen_ai.tool.name": "search",
            "gen_ai.tool.call.id": "call_1",
            "gen_ai.tool.call.arguments": {"q": "x"},
            "tracelab.context.documents": [
                "first",
                {"text": "second"},
                {"pageContent": "third"},
                {"not_text": "ignored"},
            ],
            "tracelab.cost.usd": "0.0025",
        }
    )
    assert mapping.usage == {"input": 10, "output": 7, "cacheRead": 3}
    assert mapping.input == [{"role": "user", "content": "hi"}]
    assert mapping.output == [{"role": "assistant", "content": "hello"}]
    assert mapping.tool_calls == [{"name": "search", "id": "call_1", "arguments": {"q": "x"}}]
    assert mapping.context == ["first", "second", "third"]
    assert mapping.cost_usd == pytest.approx(0.0025)


def test_a_span_with_no_gen_ai_attributes_is_a_chain() -> None:
    mapping = semconv.map_attributes({})
    assert mapping.kind == "chain"
    assert mapping.kind_source == "default"
    assert mapping.usage is None


# ---------------------------------------------------------------------------
# Decoding and translation
# ---------------------------------------------------------------------------


def _translate(payload: dict[str, Any]) -> dict[str, Any]:
    translation = otlp.to_traces(payload, project="parity")
    assert len(translation.traces) == 1
    assert translation.rejected_spans == 0
    return translation.traces[0]


def test_json_payload_becomes_one_trace_with_its_spans() -> None:
    trace = _translate(_otlp_json_payload())
    assert trace["id"] == TRACE_ID_HEX
    assert trace["projectId"] == "parity"
    # Named from the resource, not from whichever span happened to come first.
    assert trace["name"] == "demo-agent"
    assert trace["environment"] == "sandbox"
    assert trace["release"] == "1.2.3"
    assert trace["sessionId"] == "conv_1"
    assert trace["metadata"]["otel"]["resource"]["service.name"] == "demo-agent"

    by_name = {span["name"]: span for span in trace["spans"]}
    router, model = by_name["router"], by_name["gpt-4o-mini"]
    assert router["type"] == "agent"
    assert router["parentId"] is None
    assert model["type"] == "llm"
    assert model["parentId"] == router["id"]
    assert model["model"] == "gpt-4o-mini"
    assert model["provider"] == "openai"
    assert model["usage"] == {"input": 12, "output": 34}
    assert model["status"] == "error"
    assert model["error"]["message"] == "rate limited"
    assert model["durationMs"] == pytest.approx(230.0)


def test_attributes_are_kept_verbatim_and_the_reading_is_recorded_beside_them() -> None:
    trace = _translate(_otlp_json_payload())
    router = next(span for span in trace["spans"] if span["name"] == "router")
    assert router["attributes"]["acme.internal.flag"] is True
    assert router["attributes"]["tracelab.kind"] == "agent"
    meta = router["attributesMeta"]
    assert meta["mappingVersion"] == semconv.MAPPING_VERSION
    assert meta["unknown"] == ["acme.internal.flag"]
    assert "tracelab.kind" in meta["recognised"]
    assert meta["otel"]["scope"]["name"] == "tracelab.instrument"


def test_span_events_become_event_children() -> None:
    trace = _translate(_otlp_json_payload())
    events = [span for span in trace["spans"] if span["type"] == "event"]
    assert len(events) == 1
    event = events[0]
    assert event["name"] == "first_token"
    assert event["parentId"] == LLM_SPAN_HEX
    assert event["attributes"] == {"ttft_ms": 42}
    assert event["attributesMeta"]["eventOf"] == LLM_SPAN_HEX


def test_protobuf_and_json_decode_to_the_same_trace() -> None:
    from_json = _translate(
        otlp.decode("application/json", json.dumps(_otlp_json_payload()).encode())
    )
    from_proto = _translate(otlp.decode("application/x-protobuf", _otlp_protobuf_body()))

    def shape(trace: dict[str, Any]) -> list[tuple]:
        return [
            (
                span["id"],
                span["parentId"],
                span["name"],
                span["type"],
                span["status"],
                span.get("model"),
                span.get("provider"),
                json.dumps(span.get("usage"), sort_keys=True),
                round(float(span.get("durationMs") or 0.0), 3),
            )
            for span in sorted(
                trace["spans"], key=lambda item: (item["parentId"] or "", item["id"])
            )
        ]

    assert shape(from_proto) == shape(from_json)
    assert from_proto["sessionId"] == from_json["sessionId"] == "conv_1"
    # MessageToDict renders the byte ids as base64; they must come out as hex,
    # which is what the rest of the product stores.
    assert from_proto["id"] == TRACE_ID_HEX
    assert {span["id"] for span in from_proto["spans"]} == {
        ROOT_SPAN_HEX,
        LLM_SPAN_HEX,
        f"{LLM_SPAN_HEX}-e0",
    }


def test_gzipped_json_is_decompressed() -> None:
    body = gzip.compress(json.dumps(_otlp_json_payload()).encode())
    payload = otlp.decode("application/json", body, "gzip")
    assert _translate(payload)["id"] == TRACE_ID_HEX


def test_base64_and_hex_ids_both_normalise() -> None:
    assert otlp._hex_id(base64.b64encode(bytes.fromhex(TRACE_ID_HEX)).decode()) == TRACE_ID_HEX
    assert otlp._hex_id(TRACE_ID_HEX.upper()) == TRACE_ID_HEX
    assert otlp._hex_id("") is None


def test_unsupported_media_type_is_named() -> None:
    with pytest.raises(otlp.OtlpError) as caught:
        otlp.decode("text/csv", b"a,b")
    assert caught.value.code == "unsupported_media_type"
    assert "application/x-protobuf" in caught.value.message


def test_malformed_json_is_refused_not_guessed() -> None:
    with pytest.raises(otlp.OtlpError) as caught:
        otlp.decode("application/json", b'{"resourceSpans": [')
    assert caught.value.code == "invalid_otlp"


def test_a_span_without_a_trace_id_is_rejected_and_named() -> None:
    """One unreadable span does not cost the caller the rest of the batch.

    OTLP has a word for this — ``partialSuccess`` — and it exists precisely
    because dropping a whole export over one bad span is worse for the caller
    than dropping the span. The path is reported so the exporter can be fixed.
    """
    payload = _otlp_json_payload()
    del payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
    translation = otlp.to_traces(payload, project="parity")
    assert translation.rejected_spans == 1
    assert translation.issues[0]["path"].endswith(".traceId")
    assert len(translation.traces) == 1


def test_a_request_with_nothing_readable_is_an_error() -> None:
    payload = {"resourceSpans": [{"resource": {}, "scopeSpans": [{"spans": [{}]}]}]}
    with pytest.raises(otlp.OtlpError) as caught:
        otlp.to_traces(payload, project="parity")
    assert caught.value.issues
