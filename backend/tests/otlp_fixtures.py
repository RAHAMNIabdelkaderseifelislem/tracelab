"""One small agent trace, in both OTLP encodings.

Shared by the unit tests (which compare the two decodings field by field) and the
integration tests (which post the bytes to the endpoint), so both are looking at
the same payload rather than at two fixtures that drifted apart.

The protobuf half is built with the *official* generated messages from
``opentelemetry-proto``. That matters: a hand-rolled encoder checked against a
hand-rolled decoder proves only that the author was consistent.
"""

from __future__ import annotations

import json
from typing import Any

TRACE_ID_HEX = "4bf92f3577b34da6a3ce929d0e0e4736"
ROOT_SPAN_HEX = "00f067aa0ba902b7"
LLM_SPAN_HEX = "a2ce929d0e0e4736"
START_NS = 1_784_000_000_000_000_000
END_NS = START_NS + 250_000_000


def _otlp_json_payload() -> dict[str, Any]:
    def attribute(key: str, value: Any) -> dict[str, Any]:
        return {"key": key, "value": value}

    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        attribute("service.name", {"stringValue": "demo-agent"}),
                        attribute("deployment.environment.name", {"stringValue": "sandbox"}),
                        attribute("service.version", {"stringValue": "1.2.3"}),
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "tracelab.instrument", "version": "0.4.0"},
                        "spans": [
                            {
                                "traceId": TRACE_ID_HEX,
                                "spanId": ROOT_SPAN_HEX,
                                "name": "router",
                                "kind": 1,
                                "startTimeUnixNano": str(START_NS),
                                "endTimeUnixNano": str(END_NS),
                                "attributes": [
                                    attribute("tracelab.kind", {"stringValue": "agent"}),
                                    attribute("tracelab.component.id", {"stringValue": "router"}),
                                    attribute("gen_ai.conversation.id", {"stringValue": "conv_1"}),
                                    attribute(
                                        "acme.internal.flag", {"boolValue": True}
                                    ),  # unknown to us
                                ],
                                "status": {"code": 1},
                            },
                            {
                                "traceId": TRACE_ID_HEX,
                                "spanId": LLM_SPAN_HEX,
                                "parentSpanId": ROOT_SPAN_HEX,
                                "name": "gpt-4o-mini",
                                "kind": 3,
                                "startTimeUnixNano": str(START_NS + 10_000_000),
                                "endTimeUnixNano": str(END_NS - 10_000_000),
                                "attributes": [
                                    attribute("gen_ai.operation.name", {"stringValue": "chat"}),
                                    attribute("gen_ai.provider.name", {"stringValue": "openai"}),
                                    attribute(
                                        "gen_ai.request.model", {"stringValue": "gpt-4o-mini"}
                                    ),
                                    attribute("gen_ai.usage.input_tokens", {"intValue": "12"}),
                                    attribute("gen_ai.usage.output_tokens", {"intValue": "34"}),
                                    attribute(
                                        "gen_ai.input.messages",
                                        {
                                            "arrayValue": {
                                                "values": [
                                                    {
                                                        "kvlistValue": {
                                                            "values": [
                                                                attribute(
                                                                    "role", {"stringValue": "user"}
                                                                ),
                                                                attribute(
                                                                    "content",
                                                                    {"stringValue": "hi"},
                                                                ),
                                                            ]
                                                        }
                                                    }
                                                ]
                                            }
                                        },
                                    ),
                                ],
                                "events": [
                                    {
                                        "name": "first_token",
                                        "timeUnixNano": str(START_NS + 20_000_000),
                                        "attributes": [
                                            attribute("ttft_ms", {"intValue": "42"}),
                                        ],
                                    }
                                ],
                                "status": {"code": 2, "message": "rate limited"},
                            },
                        ],
                    }
                ],
            }
        ]
    }


def _otlp_protobuf_body() -> bytes:
    """The same span tree, built with the official generated messages."""
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def string(key: str, value: str) -> Any:
        return common_pb2.KeyValue(key=key, value=common_pb2.AnyValue(string_value=value))

    def integer(key: str, value: int) -> Any:
        return common_pb2.KeyValue(key=key, value=common_pb2.AnyValue(int_value=value))

    def boolean(key: str, value: bool) -> Any:
        return common_pb2.KeyValue(key=key, value=common_pb2.AnyValue(bool_value=value))

    root = trace_pb2.Span(
        trace_id=bytes.fromhex(TRACE_ID_HEX),
        span_id=bytes.fromhex(ROOT_SPAN_HEX),
        name="router",
        kind=trace_pb2.Span.SPAN_KIND_INTERNAL,
        start_time_unix_nano=START_NS,
        end_time_unix_nano=END_NS,
        attributes=[
            string("tracelab.kind", "agent"),
            string("tracelab.component.id", "router"),
            string("gen_ai.conversation.id", "conv_1"),
            boolean("acme.internal.flag", True),
        ],
        status=trace_pb2.Status(code=trace_pb2.Status.STATUS_CODE_OK),
    )
    child = trace_pb2.Span(
        trace_id=bytes.fromhex(TRACE_ID_HEX),
        span_id=bytes.fromhex(LLM_SPAN_HEX),
        parent_span_id=bytes.fromhex(ROOT_SPAN_HEX),
        name="gpt-4o-mini",
        kind=trace_pb2.Span.SPAN_KIND_CLIENT,
        start_time_unix_nano=START_NS + 10_000_000,
        end_time_unix_nano=END_NS - 10_000_000,
        attributes=[
            string("gen_ai.operation.name", "chat"),
            string("gen_ai.provider.name", "openai"),
            string("gen_ai.request.model", "gpt-4o-mini"),
            integer("gen_ai.usage.input_tokens", 12),
            integer("gen_ai.usage.output_tokens", 34),
        ],
        events=[
            trace_pb2.Span.Event(
                name="first_token",
                time_unix_nano=START_NS + 20_000_000,
                attributes=[integer("ttft_ms", 42)],
            )
        ],
        status=trace_pb2.Status(
            code=trace_pb2.Status.STATUS_CODE_ERROR, message="rate limited"
        ),
    )
    request = trace_service_pb2.ExportTraceServiceRequest(
        resource_spans=[
            trace_pb2.ResourceSpans(
                resource=resource_pb2.Resource(
                    attributes=[
                        string("service.name", "demo-agent"),
                        string("deployment.environment.name", "sandbox"),
                        string("service.version", "1.2.3"),
                    ]
                ),
                scope_spans=[
                    trace_pb2.ScopeSpans(
                        scope=common_pb2.InstrumentationScope(
                            name="tracelab.instrument", version="0.4.0"
                        ),
                        spans=[root, child],
                    )
                ],
            )
        ]
    )
    return request.SerializeToString()


def protobuf_body() -> bytes:
    return _otlp_protobuf_body()


def json_body() -> bytes:
    return json.dumps(_otlp_json_payload()).encode()
