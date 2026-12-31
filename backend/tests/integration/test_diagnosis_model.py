"""The model attributor, end to end (v0.6.0 stage 4).

A LocalServer plays both the target under test and the judge model. The
target fails one case by transport-perfect wrong answer; spans with an
errored writer are ingested through the real OTLP path. The fake judge
replies with three claims: one legitimate new attribution, one citing a
span that does not exist, and one repeating a deterministic finding. The
assertions are the stage's contract: the legitimate claim is stored, the
ghost claim is rejected *and recorded*, the duplicate is dropped, and
reloading serves the stored snapshot.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache

WRITER_SPAN = "b1b2b3b4b5b6b7b8"
RETRIEVER_SPAN = "a1a2a3a4a5a6a7a8"
ROUTER_SPAN = "c1c2c3c4c5c6c7c8"
GHOST_SPAN = "deadbeefdeadbeef"

_ITEMS = [
    {
        "input": "How long do refunds take?",
        "expectedOutput": "Refunds are available within 30 days of purchase.",
        "expectedFacts": ["30 days"],
        "tags": ["policy"],
    },
    {
        "input": "When will my order arrive?",
        "expectedOutput": "Orders ship from Rotterdam and arrive in 2-4 business days.",
        "expectedFacts": ["Rotterdam", "2-4 business days"],
        "tags": ["policy"],
    },
]
DATASET = "".join(json.dumps(item) + "\n" for item in _ITEMS)


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


def _agent_reply(request: Any) -> Any:
    """A bare L1 target: right answer for shipping, wrong for refunds."""
    question = str(request.json().get("input", ""))
    if "refunds" in question:
        answer = "Refunds take a while."
    else:
        answer = "Orders ship from Rotterdam and arrive in 2-4 business days."
    return json_reply(
        {
            "answer": answer,
            "context": [],
            "toolCalls": [],
            "usage": {"input": 10, "output": 5},
            "costUsd": 0.0001,
            "steps": 2,
        }
    )


def _judge_reply(request: Any) -> Any:
    claims = {
        "findings": [
            {
                "kind": "retrieval_miss",
                "confidence": "medium",
                "summary": "The retriever supplied nothing the answer could rest on.",
                "spanIds": [RETRIEVER_SPAN],
                "suggestedCheck": "Compare the retriever span documents with the expected ones.",
            },
            {
                "kind": "loop",
                "confidence": "high",
                "summary": "The writer looped on an earlier draft.",
                "spanIds": [GHOST_SPAN],
            },
            {
                "kind": "target_error",
                "confidence": "high",
                "summary": "The writer span errored.",
                "spanIds": [WRITER_SPAN],
            },
        ]
    }
    return json_reply({"choices": [{"message": {"content": json.dumps(claims)}}]})


def _wait(client: TestClient, auth: dict[str, str], run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        body = client.get(f"/v1/runs/{run_id}", headers=auth).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
            return body
        time.sleep(0.1)
    pytest.fail("the run did not finish")


def _otlp_span(trace_id: str, span_id: str, **overrides: Any) -> dict[str, Any]:
    now = time.time_ns()
    span: dict[str, Any] = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": "writer",
        "kind": 1,
        "startTimeUnixNano": str(now - 1_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [],
        "status": {"code": 1},
    }
    span.update(overrides)
    return span


def _attr(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "value": {"stringValue": value}}


@pytest.fixture
def world(client: TestClient, auth: dict[str, str]) -> Any:
    agent = LocalServer(_agent_reply)
    judge = LocalServer(_judge_reply)
    try:
        target = client.post(
            "/v1/targets",
            headers=auth,
            json={
                "name": "model-diagnosis-agent",
                "environment": "sandbox",
                "connectorKind": "http_json",
                "config": {
                    "url": f"{agent.url}/run",
                    "method": "POST",
                    "body": {"input": "{{input}}"},
                    "response": {
                        "outputPath": "$.answer",
                        "textPath": "$.answer",
                        "toolCallsPath": "$.toolCalls",
                        "usagePath": "$.usage",
                        "costPath": "$.costUsd",
                        "stepsPath": "$.steps",
                        "contextPath": "$.context",
                    },
                },
            },
        )
        assert target.status_code == 201, target.text
        target_id = str(target.json()["id"])
        probe = client.post(f"/v1/targets/{target_id}/probe", headers=auth, json={})
        assert probe.json()["ok"] is True, probe.text
        version_id = str(
            client.get(f"/v1/targets/{target_id}", headers=auth).json()["versions"][-1]["id"]
        )
        dataset = client.post(
            "/v1/datasets",
            headers=auth,
            json={"name": "model-diagnosis", "format": "jsonl", "content": DATASET},
        )
        assert dataset.status_code == 201, dataset.text
        dataset_id = str(dataset.json()["version"]["id"])
        run = client.post(
            "/v1/runs",
            headers=auth,
            json={
                "datasetVersionId": dataset_id,
                "targetVersionId": version_id,
                "metrics": ["output.exact", "facts.covered"],
                "retries": 0,
            },
        )
        assert run.status_code == 202, run.text
        run = _wait(client, auth, str(run.json()["id"]))
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        by_input = {str(case["input"]): case for case in cases}
        refunds = next(case for text, case in by_input.items() if "refunds" in text)
        shipping = next(case for text, case in by_input.items() if "refunds" not in text)

        # Spans for the refunds case, through the real ingestion path: an
        # errored writer under a router root, a retriever beside it.
        trace_id = str(refunds["traceId"])
        spans = [
            _otlp_span(
                trace_id,
                ROUTER_SPAN,
                name="router",
                attributes=[
                    _attr("tracelab.kind", "agent"),
                    _attr("tracelab.component.id", "router"),
                ],
            ),
            _otlp_span(
                trace_id,
                RETRIEVER_SPAN,
                name="kb_lookup",
                parentSpanId=ROUTER_SPAN,
                attributes=[
                    _attr("tracelab.kind", "retriever"),
                    _attr("tracelab.component.id", "retriever"),
                ],
            ),
            _otlp_span(
                trace_id,
                WRITER_SPAN,
                name="writer",
                parentSpanId=ROUTER_SPAN,
                status={"code": 2, "message": "provider overloaded"},
                attributes=[
                    _attr("tracelab.kind", "llm"),
                    _attr("tracelab.component.id", "writer"),
                ],
            ),
        ]
        payload = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            _attr("service.name", "model-diagnosis-agent"),
                            _attr("tracelab.project", "demo"),
                        ]
                    },
                    "scopeSpans": [{"scope": {"name": "test"}, "spans": spans}],
                }
            ]
        }
        ingested = client.post(
            "/v1/ingest/otlp/v1/traces",
            content=json.dumps(payload).encode(),
            headers={**auth, "content-type": "application/json"},
        )
        assert ingested.status_code == 200, ingested.text

        yield SimpleNamespace(
            client=client,
            auth=auth,
            agent=agent,
            judge=judge,
            run_id=run["id"],
            refunds_id=refunds["id"],
            shipping_id=shipping["id"],
        )
    finally:
        agent.close()
        judge.close()


def _judge_payload(world: Any, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "provider": "openai",
        "model": "fake-judge",
        "baseUrl": f"{world.judge.url}/v1",
        "apiKeyEnv": "",
    }
    payload.update(overrides)
    return {"judge": payload}


def test_model_claims_are_validated_stored_and_rejections_recorded(world: Any) -> None:
    client, auth = world.client, world.auth
    # Deterministic stage first: the errored writer span is its finding.
    live = client.get(
        f"/v1/runs/{world.run_id}/cases/{world.refunds_id}/diagnosis", headers=auth
    ).json()
    assert live["stored"] is False
    assert live["findings"][0]["kind"] == "target_error"
    assert live["findings"][0]["source"] == "deterministic"
    assert live["attribution"]["status"] == "not_run"

    diagnosed = client.post(
        f"/v1/runs/{world.run_id}/cases/{world.refunds_id}/diagnose",
        headers=auth,
        json=_judge_payload(world),
    )
    assert diagnosed.status_code == 200, diagnosed.text
    body = diagnosed.json()
    assert body["stored"] is True
    assert body["attribution"]["status"] == "completed"
    assert body["attribution"]["provenance"]["promptVersion"] == "diagnosis.attribution@1"
    kinds = [(f["kind"], f["source"]) for f in body["findings"]]
    assert kinds[0] == ("target_error", "deterministic")
    assert ("retrieval_miss", "model") in kinds
    # The duplicate target_error claim was dropped, not double-stored.
    assert [kind for kind, _src in kinds].count("target_error") == 1
    assert [f["kind"] for f in body["modelFindings"]] == ["retrieval_miss"]
    # The ghost-citing claim was rejected whole, and the rejection recorded.
    assert len(body["rejectedClaims"]) == 1
    rejection = body["rejectedClaims"][0]
    assert rejection["kind"] == "loop"
    assert GHOST_SPAN in rejection["reason"]

    # Reloading serves the stored snapshot, model findings included.
    reloaded = client.get(
        f"/v1/runs/{world.run_id}/cases/{world.refunds_id}/diagnosis", headers=auth
    ).json()
    assert reloaded["stored"] is True
    assert reloaded["findings"] == body["findings"]
    assert reloaded["modelFindings"] == body["modelFindings"]


def test_attributor_unavailable_degrades_to_deterministic(world: Any) -> None:
    client, auth = world.client, world.auth
    # Anthropic is never keyless, so an unset key env var blocks the call
    # before any network traffic (a loopback OpenAI-compatible config would
    # legitimately be keyless instead).
    diagnosed = client.post(
        f"/v1/runs/{world.run_id}/cases/{world.refunds_id}/diagnose",
        headers=auth,
        json=_judge_payload(
            world, provider="anthropic", apiKeyEnv="TRACELAB_DEFINITELY_UNSET_KEY_XYZ"
        ),
    )
    assert diagnosed.status_code == 200, diagnosed.text
    body = diagnosed.json()
    assert body["attribution"]["status"] == "unavailable"
    assert "is unset" in body["attribution"]["reason"]
    assert body["modelFindings"] == []
    assert body["findings"][0]["kind"] == "target_error"
    assert body["stored"] is True


def test_passing_case_refuses_model_diagnosis(world: Any) -> None:
    response = world.client.post(
        f"/v1/runs/{world.run_id}/cases/{world.shipping_id}/diagnose",
        headers=world.auth,
        json=_judge_payload(world),
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"] == "case_passing"


def test_refresh_snapshots_and_preserves_model_findings(world: Any) -> None:
    client, auth = world.client, world.auth
    diagnosed = client.post(
        f"/v1/runs/{world.run_id}/cases/{world.refunds_id}/diagnose",
        headers=auth,
        json=_judge_payload(world),
    )
    assert diagnosed.status_code == 200, diagnosed.text

    refreshed = client.post(f"/v1/runs/{world.run_id}/diagnosis", headers=auth)
    assert refreshed.status_code == 200, refreshed.text
    run_wire = refreshed.json()
    assert len(run_wire["items"]) == 1
    item = run_wire["items"][0]
    assert item["stored"] is True
    assert [f["kind"] for f in item["modelFindings"]] == ["retrieval_miss"]
    # Deterministic findings were rewritten, not duplicated.
    det_kinds = [f["kind"] for f in item["findings"] if f["source"] == "deterministic"]
    assert det_kinds.count("target_error") == 1

    # And the refresh is what later GETs serve.
    fetched = client.get(f"/v1/runs/{world.run_id}/diagnosis", headers=auth).json()
    assert fetched["items"][0]["stored"] is True
    assert fetched["items"][0]["modelFindings"] == item["modelFindings"]
