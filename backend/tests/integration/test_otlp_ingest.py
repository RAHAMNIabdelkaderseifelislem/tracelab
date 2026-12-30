"""OTLP/HTTP ingestion through the real endpoint, on both engines.

The unit tests prove the translation; these prove the door: an exporter's own
bytes posted to ``/v1/ingest/otlp/v1/traces`` land as queryable spans in the
caller's project, with the attributes intact and the reading recorded.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.otlp_fixtures import (
    LLM_SPAN_HEX,
    ROOT_SPAN_HEX,
    TRACE_ID_HEX,
    _otlp_json_payload,
    json_body,
    protobuf_body,
)

OTLP_PATH = "/v1/ingest/otlp/v1/traces"


def _post_otlp(
    client: TestClient,
    auth: dict[str, str],
    *,
    content_type: str,
    body: bytes,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    headers = {"content-type": content_type, **auth}
    headers.update(extra_headers or {})
    return client.post(OTLP_PATH, content=body, headers=headers)


def test_protobuf_ingestion_stores_a_queryable_trace(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = _post_otlp(client, auth, content_type="application/x-protobuf", body=protobuf_body())
    assert response.status_code == 200, response.text
    assert response.json() == {}

    detail = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth)
    assert detail.status_code == 200, detail.text
    trace = detail.json()["trace"]
    assert trace["name"] == "demo-agent"
    assert trace["environment"] == "sandbox"
    assert trace["release"] == "1.2.3"
    assert trace["sessionId"] == "conv_1"

    kinds = {span["name"]: span["type"] for span in trace["spans"]}
    assert kinds["router"] == "agent"
    assert kinds["gpt-4o-mini"] == "llm"
    # The span event became a child span, so the waterfall shows the first token.
    assert any(span["type"] == "event" for span in trace["spans"])


def test_json_and_protobuf_land_the_same_spans(client: TestClient, auth: dict[str, str]) -> None:
    assert (
        _post_otlp(client, auth, content_type="application/json", body=json_body()).status_code
        == 200
    )
    from_proto = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    proto_shape = sorted(
        (span["id"], span.get("parentId"), span["type"], span["status"])
        for span in from_proto["spans"]
    )

    # Re-posting the same trace id through the other encoding upserts, it does not
    # duplicate: the ids are the client's, which is what makes retrying an export
    # safe.
    assert (
        _post_otlp(
            client, auth, content_type="application/x-protobuf", body=protobuf_body()
        ).status_code
        == 200
    )
    from_json = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    json_shape = sorted(
        (span["id"], span.get("parentId"), span["type"], span["status"])
        for span in from_json["spans"]
    )
    assert json_shape == proto_shape
    assert len(from_json["spans"]) == len(from_proto["spans"])


def test_the_unknown_attribute_is_stored_and_reported_as_unknown(
    client: TestClient, auth: dict[str, str]
) -> None:
    _post_otlp(client, auth, content_type="application/json", body=json_body())
    trace = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    router = next(span for span in trace["spans"] if span["id"] == ROOT_SPAN_HEX)
    assert router["attributes"]["acme.internal.flag"] is True
    meta = router["attributesMeta"]
    assert meta["mappingVersion"]
    assert meta["unknown"] == ["acme.internal.flag"]
    assert "tracelab.kind" in meta["recognised"]


def test_usage_and_provider_are_read_off_the_gen_ai_attributes(
    client: TestClient, auth: dict[str, str]
) -> None:
    _post_otlp(client, auth, content_type="application/x-protobuf", body=protobuf_body())
    trace = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    model_span = next(span for span in trace["spans"] if span["id"] == LLM_SPAN_HEX)
    assert model_span["model"] == "gpt-4o-mini"
    assert model_span["provider"] == "openai"
    assert model_span["usage"] == {"input": 12, "output": 34}
    assert model_span["status"] == "error"
    assert model_span["error"]["message"] == "rate limited"


def test_a_partly_readable_batch_reports_partial_success(
    client: TestClient, auth: dict[str, str]
) -> None:
    payload = _otlp_json_payload()
    del payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
    response = _post_otlp(
        client, auth, content_type="application/json", body=json.dumps(payload).encode()
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["partialSuccess"]["rejectedSpans"] == 1
    assert "traceId" in body["partialSuccess"]["errorMessage"]
    # The readable child span still arrived.
    assert client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).status_code == 200


def test_an_unsupported_content_type_says_what_to_use(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = _post_otlp(client, auth, content_type="text/csv", body=b"a,b\n")
    assert response.status_code == 415
    body = response.json()
    assert body["error"] == "unsupported_media_type"
    assert "application/x-protobuf" in body["message"]


def test_a_body_that_is_not_otlp_is_a_400(client: TestClient, auth: dict[str, str]) -> None:
    response = _post_otlp(
        client, auth, content_type="application/json", body=b'{"resourceSpans": [}'
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_otlp"


def test_otlp_requires_a_key(client: TestClient) -> None:
    response = client.post(
        OTLP_PATH, content=protobuf_body(), headers={"content-type": "application/x-protobuf"}
    )
    assert response.status_code == 401


def test_the_project_comes_from_the_key_not_the_payload(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A resource attribute must not be able to choose a tenant.

    OTLP has no notion of our tenancy, so the only safe source of `project_id` is
    the API key. A `tracelab.project` attribute naming another project is data,
    not an instruction.
    """
    payload = _otlp_json_payload()
    payload["resourceSpans"][0]["resource"]["attributes"].append(
        {"key": "tracelab.project", "value": {"stringValue": "someone-else"}}
    )
    response = _post_otlp(
        client, auth, content_type="application/json", body=json.dumps(payload).encode()
    )
    assert response.status_code == 200, response.text
    trace = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    assert trace["projectId"] == "parity"


@pytest.mark.parametrize("kind", ["memory", "guardrail", "handoff"])
def test_the_new_span_kinds_are_accepted_and_stored(
    client: TestClient, auth: dict[str, str], kind: str
) -> None:
    payload = _otlp_json_payload()
    span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    span["attributes"] = [{"key": "tracelab.kind", "value": {"stringValue": kind}}]
    span["spanId"] = f"{ROOT_SPAN_HEX[:-2]}{len(kind):02x}"
    response = _post_otlp(
        client, auth, content_type="application/json", body=json.dumps(payload).encode()
    )
    assert response.status_code == 200, response.text
    trace = client.get(f"/v1/traces/{TRACE_ID_HEX}", headers=auth).json()["trace"]
    assert kind in {stored["type"] for stored in trace["spans"]}


def test_the_sdk_endpoint_accepts_the_product_spelling_of_a_kind(
    client: TestClient, auth: dict[str, str]
) -> None:
    """ "model" and "retrieval" are accepted and stored as llm/retriever."""
    response = client.post(
        "/v1/ingest",
        headers=auth,
        json={
            "traces": [
                {
                    "id": "trc_alias",
                    "projectId": "parity",
                    "name": "alias",
                    "timestamp": "2026-12-27T10:00:00Z",
                    "spans": [
                        {
                            "id": "spn_model",
                            "traceId": "trc_alias",
                            "name": "call the model",
                            "type": "model",
                            "startTime": "2026-12-27T10:00:00Z",
                        },
                        {
                            "id": "spn_retrieval",
                            "traceId": "trc_alias",
                            "name": "search the index",
                            "type": "retrieval",
                            "startTime": "2026-12-27T10:00:01Z",
                        },
                    ],
                }
            ]
        },
    )
    assert response.status_code == 202, response.text
    trace = client.get("/v1/traces/trc_alias", headers=auth).json()["trace"]
    assert {span["type"] for span in trace["spans"]} == {"llm", "retriever"}


def test_the_store_runs_off_the_event_loop(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The OTLP door must not do its database work on the event loop.

    It did, and the cost was not theoretical: under a run with tracing on, the
    single write lock SQLite hands out made one ingest wait five seconds, and
    because that wait happened on the loop *every* other request in the process
    stalled behind it and then failed with `database is locked` too — a whole run
    of spans lost and a 503 on an unrelated `GET /v1/runs/{id}`. Reading the body
    is why the handler is `async`; storing it belongs in the threadpool.

    Asserted by context rather than by clock: a plain worker thread has no async
    library to name, so `sniffio` raising is the proof that the store did not run
    inside the loop. A timing assertion would pass on a fast machine and fail on a
    busy one, which is not a test.
    """
    sniffio = pytest.importorskip("sniffio")
    from tracelab_server.telemetry import service

    original = service.ingest_traces
    observed: list[str] = []

    def spy(session: Any, auth_context: Any, traces: list[dict[str, Any]]) -> int:
        try:
            observed.append(sniffio.current_async_library())
        except sniffio.AsyncLibraryNotFoundError:
            observed.append("no async library: a worker thread")
        return original(session, auth_context, traces)

    monkeypatch.setattr(service, "ingest_traces", spy)
    response = _post_otlp(client, auth, content_type="application/json", body=json_body())
    assert response.status_code == 200, response.text
    assert observed == ["no async library: a worker thread"]
