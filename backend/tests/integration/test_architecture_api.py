"""`GET /v1/runs/{id}/architecture`: declared versus observed, through the API.

The third acceptance criterion of v0.4.0 lives here: a missing span is reported as
a coverage gap. The test declares an architecture for a target, runs it, publishes
spans for some of the declared components and no spans for others, and asserts that
the report names what it could not find instead of drawing a hopeful picture.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import make_dataset, start_run, wait_for
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache

DECLARED_COMPONENTS = [
    {"id": "router", "kind": "agent", "name": "Router"},
    {"id": "retriever", "kind": "retriever", "name": "Retriever"},
    {"id": "tool-agent", "kind": "agent", "name": "Tool agent"},
]
DECLARED_EDGES = [
    {"from": "router", "to": "retriever"},
    {"from": "router", "to": "tool-agent"},
]


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


def reply(_request: Any) -> tuple[int, bytes, dict[str, str]]:
    return json_reply(
        {
            "output": {"text": "Paris is the capital of France."},
            "toolCalls": [{"name": "search"}],
            "usage": {"input": 5, "output": 3},
        }
    )


@pytest.fixture
def server() -> Any:
    instance = LocalServer(reply)
    yield instance
    instance.close()


def _target(
    client: TestClient,
    auth: dict[str, str],
    server: LocalServer,
    *,
    declared: bool = True,
    name: str = "demo",
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "environment": "sandbox",
        "connectorKind": "http_json",
        "config": {
            "url": f"{server.url}/run",
            "method": "POST",
            "body": {"query": "{{input}}"},
            "response": {
                "outputPath": "$.output",
                "textPath": "$.output.text",
                "toolCallsPath": "$.toolCalls",
                "usagePath": "$.usage",
            },
        },
    }
    if declared:
        body["declaredComponents"] = DECLARED_COMPONENTS
        body["declaredEdges"] = DECLARED_EDGES
    response = client.post("/v1/targets", headers=auth, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _run(
    client: TestClient,
    auth: dict[str, str],
    target: dict[str, Any],
    *,
    dataset_name: str = "golden",
) -> dict[str, Any]:
    dataset = make_dataset(client, auth, name=dataset_name)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_version_id(client, auth, target),
    )
    assert response.status_code == 202, response.text
    return wait_for(client, auth, response.json()["id"])


def test_the_map_lists_what_each_component_unlocks_and_coverage_names_the_silent_one(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """v0.5.0 criterion 5, through the API.

    The target declares a retriever and an agent-kind tool user. The black-box
    reply reveals tool calls (L1) but no retrieved documents, so the retrieval
    metric is unavailable — and its reason must name the declared retriever
    that produced no spans, not just "needs documents". The architecture
    report, meanwhile, lists per component the metrics its evidence unlocks.
    """
    target = _target(client, auth, server)
    content = json.dumps(
        {
            "input": "capital of France?",
            "expectedOutput": "Paris is the capital of France.",
            "expectedTools": ["search"],
            "expectedContext": ["Paris is the capital of France."],
        }
    )
    dataset = make_dataset(client, auth, name="ctx", content=content)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_version_id(client, auth, target),
        metrics=["retrieval.context_recall", "tools.expected"],
    )
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])
    assert run["status"] == "succeeded", run

    coverage = {m["metric"]: m for m in run["coverage"]["metrics"]}
    retrieval = coverage["retrieval.context_recall"]
    assert retrieval["measured"] == 0 and retrieval["unavailable"] == 1
    reason_text = " ".join(entry["reason"] for entry in retrieval["reasons"])
    assert "retriever" in reason_text, reason_text
    assert "unobserved in this run" in reason_text, reason_text
    # The tool metric measured fine (the reply revealed the call): no hint,
    # no unavailability to annotate.
    assert coverage["tools.expected"]["measured"] == 1

    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    declared = {c["id"]: c for c in report["declared"]["components"]}
    assert "retrieval.context_recall" in declared["retriever"]["unlocks"]
    assert "judge.groundedness" in declared["retriever"]["unlocks"]
    assert "tools.expected" in declared["tool-agent"]["unlocks"]
    assert declared["router"]["unlocks"]  # agent kind unlocks tool metrics


def _publish(
    client: TestClient,
    auth: dict[str, str],
    trace_id: str,
    components: list[tuple[str, str, str | None]],
) -> None:
    """Publish spans for one trace: ``(component_id, span type, parent component)``."""
    spans = []
    ids: dict[str | None, str] = {}
    for index, (component, kind, parent) in enumerate(components):
        span_id = f"{trace_id[:12]}{index:04x}"
        ids[component] = span_id
        spans.append(
            {
                "traceId": trace_id,
                "spanId": span_id,
                "parentSpanId": ids.get(parent) if parent else None,
                "name": component,
                "startTimeUnixNano": "1784000000000000000",
                "endTimeUnixNano": "1784000000100000000",
                "attributes": [
                    {"key": "tracelab.component.id", "value": {"stringValue": component}},
                    {"key": "tracelab.kind", "value": {"stringValue": kind}},
                ],
            }
        )
    for span in spans:
        if not span["parentSpanId"]:
            span.pop("parentSpanId")
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "demo"}}]
                },
                "scopeSpans": [{"scope": {"name": "tracelab.instrument"}, "spans": spans}],
            }
        ]
    }
    response = client.post(
        "/v1/ingest/otlp/v1/traces",
        content=json.dumps(body).encode(),
        headers={**auth, "content-type": "application/json"},
    )
    assert response.status_code == 200, response.text


def test_a_declared_component_with_no_spans_is_a_reported_gap(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = _target(client, auth, server)
    run = _run(client, auth, target)
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]

    # The target traced its router and its retriever on the first case only.
    _publish(
        client,
        auth,
        cases[0]["traceId"],
        [("router", "agent", None), ("retriever", "retriever", "router")],
    )

    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    assert report["summary"]["observedComponents"] == 2
    assert [item["id"] for item in report["gaps"]["missing"]] == ["tool-agent"]
    assert "never observed" in report["gaps"]["missing"][0]["reason"]
    assert report["gaps"]["unexpected"] == []
    assert report["summary"]["complete"] is False
    # The declared edge to the component that never ran is reported too — a
    # connection that never fired is as interesting as a component that never ran.
    assert [edge["to"] for edge in report["gaps"]["unobservedEdges"]] == ["tool-agent"]

    edges = {(edge["from"], edge["to"]): edge for edge in report["declared"]["edges"]}
    assert edges[("router", "retriever")]["count"] == 1
    assert edges[("router", "retriever")]["observed"] is True


def test_an_uninstrumented_run_reports_every_declared_component_missing(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """No spans at all is a total coverage gap, and says so without crashing."""
    target = _target(client, auth, server, name="silent")
    run = _run(client, auth, target)

    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    assert report["summary"]["observedComponents"] == 0
    assert report["summary"]["spans"] == 0
    assert {item["id"] for item in report["gaps"]["missing"]} == {
        "router",
        "retriever",
        "tool-agent",
    }
    assert report["summary"]["complete"] is False
    # The run itself still succeeded: collecting no spans is not a run failure.
    assert client.get(f"/v1/runs/{run['id']}", headers=auth).json()["status"] == "succeeded"


def test_a_component_seen_in_an_earlier_run_is_never_exercised_not_missing(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = _target(client, auth, server, name="history")
    first = _run(client, auth, target, dataset_name="first")
    first_cases = client.get(f"/v1/runs/{first['id']}/cases", headers=auth).json()["items"]
    _publish(
        client,
        auth,
        first_cases[0]["traceId"],
        [("router", "agent", None), ("tool-agent", "agent", "router")],
    )

    second = _run(client, auth, target, dataset_name="second")
    second_cases = client.get(f"/v1/runs/{second['id']}/cases", headers=auth).json()["items"]
    _publish(
        client,
        auth,
        second_cases[0]["traceId"],
        [("router", "agent", None)],
    )

    report = client.get(f"/v1/runs/{second['id']}/architecture", headers=auth).json()
    # The tool agent exists — the earlier run proved it — so this run did not reach
    # it. Calling it "missing" would send someone looking for a broken instrumentor
    # instead of a coverage hole.
    assert [item["id"] for item in report["gaps"]["neverExercised"]] == ["tool-agent"]
    assert [item["id"] for item in report["gaps"]["missing"]] == ["retriever"]


def test_an_undeclared_component_is_reported_as_unexpected(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = _target(client, auth, server, declared=False, name="declares-nothing")
    run = _run(client, auth, target)
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    _publish(client, auth, cases[0]["traceId"], [("surprise", "tool", None)])

    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    assert [item["id"] for item in report["gaps"]["unexpected"]] == ["surprise"]
    assert report["summary"]["declaredComponents"] == 0
    # Nothing declared means nothing can be verified, so the report is not "complete"
    # however tidy the observed graph looks.
    assert report["summary"]["complete"] is False


def test_the_report_is_scoped_to_the_run_and_the_project(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = _target(client, auth, server, name="scoped")
    run = _run(client, auth, target)
    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    assert report["runId"] == run["id"]
    assert report["targetId"] == target["id"]
    # An unknown run is a 404, not an empty architecture.
    assert client.get("/v1/runs/run_missing/architecture", headers=auth).status_code == 404
