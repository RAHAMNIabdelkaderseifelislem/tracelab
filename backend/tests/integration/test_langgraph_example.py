"""The LangGraph example, end to end — the SDK-exporter counterpart of the demo test.

``examples/langgraph-agent`` proves the same loop as the demo agent with real
tooling: a LangGraph ``StateGraph`` traced by a real OpenTelemetry SDK exporter
(OTLP/HTTP, protobuf). If this test is green, a framework-instrumented service
needs no TraceLab-specific code beyond naming its components — which is the
claim the README makes.

The test is skipped where ``langgraph`` is not installed (it is an example's
dependency, not the server's). Where it runs, everything is real: the example
server as a subprocess, a sink standing in for the API's socket (the TestClient
has none), the connector sending a real ``traceparent``, and the protobuf
batches the SDK actually posted replayed into the real ingestion route.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache
from tracelab_server.telemetry.otlp import decode

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "langgraph-agent"
GOLDEN = EXAMPLE / "golden.jsonl"

DECLARED_COMPONENTS = [
    {"id": "router", "name": "Router", "kind": "agent", "description": "routes the question"},
    {
        "id": "retriever",
        "name": "Retriever",
        "kind": "retriever",
        "description": "reads policy docs",
    },
    {
        "id": "order-agent",
        "name": "Order agent",
        "kind": "agent",
        "description": "calls lookup_order",
    },
    {"id": "lookup-order", "name": "Lookup order", "kind": "tool", "description": "the tool"},
    {"id": "writer", "name": "Writer", "kind": "agent", "description": "composes the answer"},
]
DECLARED_EDGES = {
    ("router", "retriever"),
    ("router", "order-agent"),
    ("order-agent", "lookup-order"),
    ("retriever", "writer"),
    ("order-agent", "writer"),
}


class LangGraphServer:
    """The langgraph example, started the way its README starts it."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        environment = {**os.environ, **(env or {})}
        self.process = subprocess.Popen(
            [sys.executable, "serve.py", "--port", "0"],
            cwd=str(EXAMPLE),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=environment,
        )
        self.port = self._read_port()
        self.base_url = f"http://127.0.0.1:{self.port}"

    def _read_port(self) -> int:
        line: list[str] = []

        def read() -> None:
            assert self.process.stdout is not None
            line.append(self.process.stdout.readline())

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        # Importing langgraph is slow, and slower under full-suite load; the
        # deadline is generous on purpose — what matters is that a wedged
        # interpreter still gets reported with whatever it managed to print.
        reader.join(120)
        if not line or "listening on" not in line[0]:
            returncode = self.process.poll()
            self.close()
            pytest.fail(
                f"langgraph agent did not start within 120s: {line!r} "
                f"(exit={returncode}; a silent exit usually means the host "
                "could not afford the interpreter — see memory pressure)"
            )
        match = re.search(r"http://[^:]+:(\d+)", line[0])
        if match is None:
            self.close()
            pytest.fail(f"langgraph agent announced no port: {line[0]!r}")
        return int(match.group(1))

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - wedged interpreter
            self.process.kill()


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def agent() -> LangGraphServer:
    pytest.importorskip("langgraph", reason="the example's dependency, not the server's")
    server = LangGraphServer()
    yield server
    server.close()


def _target(client: TestClient, auth: dict[str, str], agent: LangGraphServer) -> str:
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "langgraph-agent",
            "description": "router → retriever / order-agent → lookup_order → writer (OTel SDK)",
            "environment": "sandbox",
            "connectorKind": "http_json",
            "config": {
                "url": f"{agent.base_url}/run",
                "method": "POST",
                "body": {"input": "{{input}}"},
                "response": {
                    "outputPath": "$.output",
                    "textPath": "$.output.text",
                    "toolCallsPath": "$.toolCalls",
                    "usagePath": "$.usage",
                    "costPath": "$.costUsd",
                    "stepsPath": "$.steps",
                    "contextPath": "$.context",
                },
            },
            "declaredComponents": DECLARED_COMPONENTS,
            "declaredEdges": [
                {"from": source, "to": target, "relation": "supplies"}
                for source, target in sorted(DECLARED_EDGES)
            ],
        },
    )
    assert response.status_code == 201, response.text
    target_id = response.json()["id"]

    probe = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={})
    assert probe.status_code == 200
    assert probe.json()["ok"] is True, probe.text

    detail = client.get(f"/v1/targets/{target_id}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _dataset(client: TestClient, auth: dict[str, str]) -> str:
    response = client.post(
        "/v1/datasets",
        headers=auth,
        json={"name": "langgraph-golden", "format": "jsonl", "content": GOLDEN.read_text()},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["itemCount"] == 4
    return str(body["version"]["id"])


def _run(
    client: TestClient, auth: dict[str, str], dataset_id: str, target_id: str
) -> dict[str, Any]:
    response = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": dataset_id,
            "targetVersionId": target_id,
            "metrics": ["status.ok", "output.exact", "tools.expected"],
            "concurrency": 2,
            "retries": 1,
        },
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        body = client.get(f"/v1/runs/{run_id}", headers=auth).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
            return body
        time.sleep(0.1)
    pytest.fail("the langgraph run did not finish")


def _trace_ids_of(request: object) -> set[str]:
    """Trace ids in a captured batch, as hex.

    ``decode`` renders protobuf bytes fields (``traceId``/``spanId``) base64 —
    that is protobuf's JSON mapping — while a case's ``traceId`` is hex. The
    ingestion path normalises on the way in; the test does the same here.
    """
    payload = decode(
        request.headers.get("content-type"),  # type: ignore[attr-defined]
        request.body,  # type: ignore[attr-defined]
    )

    def as_hex(value: object) -> str:
        text = str(value)
        if len(text) == 32 and all(c in "0123456789abcdef" for c in text.lower()):
            return text
        return base64.b64decode(text).hex()

    return {
        as_hex(span["traceId"])
        for resource in payload["resourceSpans"]
        for scope in resource["scopeSpans"]
        for span in scope["spans"]
    }


def test_the_langgraph_agent_reports_its_full_graph_from_spans(
    client: TestClient, auth: dict[str, str]
) -> None:
    """The SDK-exporter half of v0.4.0's first acceptance criterion.

    The agent runs with ``TRACELAB_OTLP_URL`` at a sink (the in-process
    TestClient has no socket); the protobuf batches its exporter actually
    posted are replayed into the real OTLP door. Both lanes must be observed —
    the golden set carries a policy question and an order question — or the
    graph is honestly incomplete, which is the assertion doing the work.
    """
    pytest.importorskip("langgraph", reason="the example's dependency, not the server's")
    sink = LocalServer(lambda _request: json_reply({}))
    agent_server = LangGraphServer(
        env={
            "TRACELAB_OTLP_URL": f"{sink.url}/v1/ingest/otlp/v1/traces",
            "TRACELAB_API_KEY": "tl_not_a_real_key",
        }
    )
    try:
        dataset_id = _dataset(client, auth)
        target_version_id = _target(client, auth, agent_server)
        sink.requests.clear()

        run = _run(client, auth, dataset_id, target_version_id)
        assert run["status"] == "succeeded", run
        assert run["completedCases"] == 4

        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        case_trace_ids = {case["traceId"] for case in cases}

        # The exporter batches asynchronously and may coalesce cases into one
        # POST, so the assertion is coverage of trace ids, not a batch count.
        # The probe that registered the target also traces; only batches
        # touching this run's traces are replayed.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if case_trace_ids <= {tid for r in sink.requests for tid in _trace_ids_of(r)}:
                break
            time.sleep(0.1)
        batches = [r for r in sink.requests if _trace_ids_of(r) & case_trace_ids]
        assert case_trace_ids <= {tid for r in batches for tid in _trace_ids_of(r)}
        assert all(r.headers.get("authorization") == "Bearer tl_not_a_real_key" for r in batches)
        assert all("protobuf" in (r.headers.get("content-type") or "") for r in batches), (
            "the SDK exporter must be speaking protobuf, not JSON"
        )

        for request in batches:
            response = client.post(
                "/v1/ingest/otlp/v1/traces",
                content=request.body,
                headers={**auth, "content-type": request.headers["content-type"]},
            )
            assert response.status_code == 200, response.text

        reported = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        assert all(case["spanCount"] > 0 for case in reported), reported
        assert {case["level"] for case in reported} == {"L2"}
        assert {case["replyLevel"] for case in reported} == {"L1"}
        assert client.get(f"/v1/runs/{run['id']}", headers=auth).json()["level"] == "L2"

        report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
        observed = {component["id"] for component in report["observed"]["components"]}
        assert observed == {atom["id"] for atom in DECLARED_COMPONENTS}
        assert report["gaps"]["missing"] == []
        assert report["gaps"]["unexpected"] == []
        assert report["gaps"]["neverExercised"] == []
        assert report["gaps"]["unobservedEdges"] == []
        assert report["summary"]["complete"] is True
        edges = {(edge["from"], edge["to"]) for edge in report["observed"]["edges"]}
        assert edges == DECLARED_EDGES
    finally:
        agent_server.close()
        sink.close()


def test_the_langgraph_agent_stays_l0_without_an_endpoint(
    client: TestClient, auth: dict[str, str], agent: LangGraphServer
) -> None:
    """Optional means optional: same answers, no spans, and the architecture
    report says so instead of inventing a graph."""
    dataset_id = _dataset(client, auth)
    target_version_id = _target(client, auth, agent)
    run = _run(client, auth, dataset_id, target_version_id)

    assert run["status"] == "succeeded", run
    assert run["level"] == "L1"  # the reply still reveals tools and usage

    report = client.get(f"/v1/runs/{run['id']}/architecture", headers=auth).json()
    assert report["summary"]["spans"] == 0
    assert report["summary"]["complete"] is False  # nothing observed, nothing invented
    assert {c["id"] for c in report["gaps"]["missing"]} == {c["id"] for c in DECLARED_COMPONENTS}
