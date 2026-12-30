"""Spans joining the case that caused them — the v0.4.0 acceptance criteria.

Three properties, and they are the release's "done when":

1. a target **without** instrumentation still works, and is labelled ``L0``;
2. a target **with** instrumentation gets its spans attached to the case, which is
   what makes the case ``L2``;
3. the level is derived from evidence — ``traceparent`` out, spans back in — not
   from anything the target claims about itself.

The instrumented target here is a plain ``LocalServer`` whose reply echoes the
``traceparent`` it received; the test then posts an OTLP span for that trace id,
exactly as a real exporter would a moment later. That timing is deliberate: spans
routinely arrive *after* the response, so the level has to survive late evidence.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import make_dataset, make_target, start_run, wait_for
from tests.otlp_fixtures import TRACE_ID_HEX
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache
from tracelab_server.core import traceparent


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


def echo_with_correlation(request: Any) -> tuple[int, bytes, dict[str, str]]:
    """A target that says what it was told, like a badly instrumented service."""
    return json_reply(
        {
            "output": {"text": "Paris is the capital of France."},
            "traceparent": request.headers.get("traceparent"),
            "runId": request.headers.get("tracelab-run-id"),
            "caseId": request.headers.get("tracelab-case-id"),
        }
    )


@pytest.fixture
def server() -> Any:
    instance = LocalServer(echo_with_correlation)
    yield instance
    instance.close()


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _post_span(client: TestClient, auth: dict[str, str], trace_id: str) -> None:
    """Publish one span for a trace id, the way an exporter would."""
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "demo-agent"}}]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "tracelab.instrument", "version": "0.4.0"},
                        "spans": [
                            {
                                "traceId": trace_id,
                                # A span id is only unique inside its trace, and
                                # ingestion upserts by id: deriving it from the
                                # trace keeps three traces from colliding.
                                "spanId": trace_id[:16],
                                "name": "retriever",
                                "startTimeUnixNano": "1784000000000000000",
                                "endTimeUnixNano": "1784000000100000000",
                                "attributes": [
                                    {"key": "tracelab.kind", "value": {"stringValue": "retriever"}},
                                    {
                                        "key": "tracelab.component.id",
                                        "value": {"stringValue": "retriever"},
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    response = client.post(
        "/v1/ingest/otlp/v1/traces",
        content=json.dumps(body).encode(),
        headers={**auth, "content-type": "application/json"},
    )
    assert response.status_code == 200, response.text


def test_every_case_sends_a_valid_traceparent(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
    )
    run = wait_for(client, auth, response.json()["id"])
    assert run["status"] == "succeeded"

    sent = [request.headers.get("traceparent") for request in server.requests]
    assert len(sent) == 3
    for header in sent:
        parsed = traceparent.parse_traceparent(header)
        assert parsed is not None, header
        assert parsed[2] is True  # sampled
    # One header per case, and every case names itself to the target as well.
    assert len(set(sent)) == 3
    assert {request.headers.get("tracelab-run-id") for request in server.requests} == {run["id"]}
    assert all(request.headers.get("tracelab-case-id") for request in server.requests)


def test_an_uninstrumented_target_still_works_and_is_labelled_l0(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """The first acceptance criterion: no spans, no crash, no invented level."""
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "output.contains"],
        metric_params={"output.contains": {"text": "Paris"}},
    )
    run = wait_for(client, auth, response.json()["id"])

    assert run["status"] == "succeeded"
    assert run["completedCases"] == 3
    # The reply mapped an output and revealed nothing else, so the honest level is
    # L0 — not a guess, and not whatever the target's README claims.
    assert run["level"] == "L0"
    assert run["evidence"]["spans"] == 0
    assert run["evidence"]["casesWithSpans"] == 0

    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    assert {case["level"] for case in cases} == {"L0"}
    assert {case["spanCount"] for case in cases} == {0}
    assert all(case["traceId"] for case in cases)


def test_spans_arriving_after_the_response_lift_the_case_to_l2(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """The second acceptance criterion, including late-arriving evidence."""
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
    )
    run = wait_for(client, auth, response.json()["id"])
    assert run["level"] == "L0"

    cases_before = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    first, second, third = cases_before
    _post_span(client, auth, first["traceId"])
    _post_span(client, auth, second["traceId"])

    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    by_line = {case["lineNo"]: case for case in cases}
    assert by_line[1]["spanCount"] == 1
    assert by_line[1]["level"] == "L2"
    # replyLevel keeps saying what the *reply* revealed; the two are different
    # facts and the report shows both rather than blending them.
    assert by_line[1]["replyLevel"] == "L0"
    assert by_line[3]["spanCount"] == 0
    assert by_line[3]["level"] == "L0"

    # A run reports its weakest case: two of three are instrumented, so the run
    # cannot claim L2 for itself.
    run_after = client.get(f"/v1/runs/{run['id']}", headers=auth).json()
    assert run_after["evidence"] == {
        "level": "L0",
        "cases": 3,
        "casesWithSpans": 2,
        "spans": 2,
    }
    assert run_after["level"] == "L0"

    _post_span(client, auth, third["traceId"])
    run_full = client.get(f"/v1/runs/{run['id']}", headers=auth).json()
    assert run_full["level"] == "L2"
    assert run_full["evidence"]["casesWithSpans"] == 3


def test_a_target_cannot_take_over_the_correlation_headers(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """Overriding ``traceparent`` would break the only exact link we have."""
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "hijack",
            "environment": "sandbox",
            "connectorKind": "http_json",
            "config": {
                "url": f"{server.url}/run",
                "method": "POST",
                "headers": {"traceparent": "00-deadbeef" * 1},
                "body": {"query": "{{input}}"},
                "response": {"outputPath": "$.output"},
            },
        },
    )
    assert response.status_code == 400, response.text
    issues = response.json()["issues"]
    assert any("traceparent" in json.dumps(issue) for issue in issues)


def test_the_shipped_fixture_ids_are_valid_w3c_ids() -> None:
    """The OTLP fixture used above must be a well-formed trace id, or the join
    assertions would pass against nonsense."""
    assert traceparent.parse_traceparent(f"00-{TRACE_ID_HEX}-00f067aa0ba902b7-01")
