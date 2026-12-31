"""v0.6.0 done-when, end to end through the demo agent.

Each deterministic analyzer must find its injected fault in the demo agent
and stay silent on the clean run. The wiring is the v0.4.0 pattern: the demo
runs as a subprocess with ``TRACELAB_OTLP_URL`` aimed at a sink, the run's
OTLP batches are replayed into the real ingestion path, and only then is
``GET /v1/runs/{id}/diagnosis`` read — so span-backed findings are proven
against spans the API actually stored, not against the demo's say-so.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_demo_agent_example import DemoServer, _target
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache

METRICS = [
    "status.ok",
    "output.exact",
    "facts.covered",
    "tools.expected",
    "tools.arguments",
    "tools.selection",
    "tools.redundant",
    "trajectory.loops",
    "retrieval.context_precision",
    "retrieval.context_recall",
    "latency.budget",
]

_ITEMS = [
    {
        "input": "How long do refunds take?",
        "expectedOutput": "Refunds are available within 30 days of purchase.",
        "expectedFacts": ["30 days"],
        "expectedContext": ["Refunds are available within 30 days of purchase."],
        "tags": ["policy"],
    },
    {
        "input": "When will my order arrive?",
        "expectedOutput": "Orders ship from Rotterdam and arrive in 2-4 business days.",
        "expectedFacts": ["Rotterdam", "2-4 business days"],
        "expectedContext": ["Orders ship from Rotterdam and arrive in 2-4 business days."],
        "tags": ["policy"],
    },
    {
        "input": "What is the status of order A-1001?",
        "expectedOutput": "Order A-1001 shipped from Rotterdam and is due in 2 days.",
        "expectedTools": ["lookup_order"],
        "expectedToolCalls": [{"name": "lookup_order", "arguments": {"order_id": "A-1001"}}],
        "expectedFacts": ["shipped", "Rotterdam"],
        "tags": ["tools"],
    },
]
DATASET = "".join(json.dumps(item) + "\n" for item in _ITEMS)

#: Faults under which the demo still emits spans worth replaying. Transport
#: faults answer (or fail) before the agent runs, so there is nothing to wait
#: for; waiting would hang the test on batches that never exist.
SPAN_FAULTS = frozenset(
    {
        "none",
        "loop",
        "bad_tool_args",
        "tool_error",
        "no_documents",
        "guardrail",
        "hallucinate",
        "drop_tool",
        "bad_retrieval",
        "slow",
    }
)


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def harness(client: TestClient, auth: dict[str, str]) -> Any:
    sink = LocalServer(lambda _request: json_reply({}))
    demo = DemoServer(
        env={
            "TRACELAB_OTLP_URL": f"{sink.url}/v1/ingest/otlp/v1/traces",
            "TRACELAB_API_KEY": "tl_not_a_real_key",
        }
    )
    try:
        response = client.post(
            "/v1/datasets",
            headers=auth,
            json={"name": "diagnosis-demo", "format": "jsonl", "content": DATASET},
        )
        assert response.status_code == 201, response.text
        dataset_id = str(response.json()["version"]["id"])
        target_version_id = _target(client, auth, demo)
        sink.requests.clear()  # the registration probe traced too; ignore it
        yield SimpleNamespace(
            client=client,
            auth=auth,
            demo=demo,
            sink=sink,
            dataset_id=dataset_id,
            target_version_id=target_version_id,
        )
    finally:
        demo.close()
        sink.close()


def _wait(client: TestClient, auth: dict[str, str], run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        body = client.get(f"/v1/runs/{run_id}", headers=auth).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
            return body
        time.sleep(0.1)
    pytest.fail("the demo run did not finish")


def _replay_spans(h: Any, run_id: str) -> None:
    """Replay the sink's OTLP batches for this run into the real ingest path."""
    client, auth, sink = h.client, h.auth, h.sink
    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    case_trace_ids = {case["traceId"] for case in cases if case["traceId"]}

    def trace_ids_of(request: Any) -> set[str]:
        return {
            span["traceId"]
            for resource in request.json()["resourceSpans"]
            for scope in resource["scopeSpans"]
            for span in scope["spans"]
        }

    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if case_trace_ids <= {tid for r in sink.requests for tid in trace_ids_of(r)}:
            break
        time.sleep(0.1)
    batches = [r for r in sink.requests if trace_ids_of(r) & case_trace_ids]
    assert case_trace_ids <= {tid for r in batches for tid in trace_ids_of(r)}
    for request in batches:
        response = client.post(
            "/v1/ingest/otlp/v1/traces",
            content=request.body,
            headers={**auth, "content-type": request.headers["content-type"]},
        )
        assert response.status_code == 200, response.text


def run_fault(h: Any, fault: str) -> tuple[str, dict[str, Any]]:
    """Switch the demo to ``fault``, run the whole dataset, diagnose it.

    Returns the run id and the diagnosis keyed by case kind
    (``refunds`` / ``shipping`` / ``order``), passing cases absent.
    """
    client, auth = h.client, h.auth
    switched = httpx.post(f"{h.demo.base_url}/faults", json={"fault": fault}, timeout=5)
    assert switched.is_success, switched.text
    response = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": h.dataset_id,
            "targetVersionId": h.target_version_id,
            "metrics": METRICS,
            "metricParams": {"latency.budget": {"maxMs": 400}},
            "concurrency": 2,
            "retries": 0,
        },
    )
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    _wait(client, auth, run_id)
    if fault in SPAN_FAULTS:
        _replay_spans(h, run_id)
    diagnosis = client.get(f"/v1/runs/{run_id}/diagnosis", headers=auth).json()
    assert diagnosis["runId"] == run_id
    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    inputs = {case["id"]: str(case["input"]) for case in cases}
    keyed: dict[str, Any] = {"_raw": diagnosis}
    for item in diagnosis["items"]:
        text = inputs[item["caseId"]]
        key = "order" if "A-1001" in text else "refunds" if "refunds" in text else "shipping"
        keyed[key] = item
    return run_id, keyed


def _top(item: dict[str, Any]) -> dict[str, Any]:
    assert item["findings"], f"expected a finding, got verdict {item['verdict']}"
    return item["findings"][0]


# ---------------------------------------------------------------------------
# Silence on the clean run — the control every other test leans on
# ---------------------------------------------------------------------------


def test_clean_run_produces_no_diagnosis_at_all(harness: Any) -> None:
    run_id, keyed = run_fault(harness, "none")
    raw = keyed["_raw"]
    assert raw["items"] == []
    assert raw["summary"] == {"failedCases": 0, "diagnosed": 0, "inconclusive": 0}
    assert raw["clusters"] == []
    # A passing case still answers the per-case route, with no finding.
    cases = harness.client.get(f"/v1/runs/{run_id}/cases", headers=harness.auth).json()["items"]
    single = harness.client.get(
        f"/v1/runs/{run_id}/cases/{cases[0]['id']}/diagnosis", headers=harness.auth
    ).json()
    assert single["verdict"] == "passing"
    assert single["findings"] == []


# ---------------------------------------------------------------------------
# Execution faults: each analyzer finds its own
# ---------------------------------------------------------------------------


def test_loop_fault_is_named_loop(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "loop")
    top = _top(keyed["order"])
    assert top["kind"] == "loop"
    assert top["cluster"] == "execution"
    assert any(ref["type"] == "span" for ref in top["evidence"])


def test_bad_tool_args_fault_is_named_bad_tool_arguments(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "bad_tool_args")
    top = _top(keyed["order"])
    assert top["kind"] == "bad_tool_arguments"
    assert top["confidence"] == "high"


def test_tool_error_fault_is_named_tool_exception_with_resolvable_spans(harness: Any) -> None:
    run_id, keyed = run_fault(harness, "tool_error")
    item = keyed["order"]
    top = _top(item)
    assert top["kind"] == "tool_exception"
    assert top["confidence"] == "high"
    assert top["suspects"][0]["component"] == "order-agent"
    # Criterion 1, end to end: every cited span id exists in the stored trace.
    cases = harness.client.get(f"/v1/runs/{run_id}/cases", headers=harness.auth).json()["items"]
    trace_id = next(case["traceId"] for case in cases if case["id"] == item["caseId"])
    trace = harness.client.get(f"/v1/traces/{trace_id}", headers=harness.auth).json()
    stored_span_ids = {span["id"] for span in trace["trace"]["spans"]}
    cited = {ref["id"] for ref in top["evidence"] if ref["type"] == "span"}
    assert cited
    assert cited <= stored_span_ids


def test_empty_retrieval_fault_is_named_empty_retrieval(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "no_documents")
    item = keyed["refunds"]
    top = _top(item)
    assert top["kind"] == "empty_retrieval"
    assert top["confidence"] == "high"  # observed on the retriever span itself
    assert item["localisation"] == "internal"
    assert top["suspects"][0]["component"] == "retriever"


def test_guardrail_fault_is_named_guardrail_block(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "guardrail")
    top = _top(keyed["refunds"])
    assert top["kind"] == "guardrail_block"
    assert top["confidence"] == "high"


def test_dropped_tool_call_is_missing_tool_call(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "drop_tool")
    assert _top(keyed["order"])["kind"] == "missing_tool_call"


def test_bad_retrieval_fault_is_retrieval_miss(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "bad_retrieval")
    assert _top(keyed["refunds"])["kind"] == "retrieval_miss"


def test_hallucination_is_wrong_answer_by_divergence(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "hallucinate")
    top = _top(keyed["refunds"])
    assert top["kind"] == "wrong_answer"
    assert top["confidence"] == "low"
    # The siblings passed the same metrics; they produce no entry at all.
    assert "shipping" not in keyed
    assert "order" not in keyed


def test_slow_fault_is_named_slow_on_every_case(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "slow")
    for name in ("refunds", "shipping", "order"):
        assert _top(keyed[name])["kind"] == "slow", name


# ---------------------------------------------------------------------------
# Transport faults: boundary kinds, never quality regressions
# ---------------------------------------------------------------------------


def test_rate_limit_fault_is_transport(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "rate_limit")
    for name in ("refunds", "shipping", "order"):
        top = _top(keyed[name])
        assert top["kind"] == "rate_limited"
        assert top["cluster"] == "transport"
        assert top["suspects"][0]["component"] == "target.rate_limit"
    clusters = keyed["_raw"]["clusters"]
    assert clusters == [
        {
            "kind": "rate_limited",
            "cluster": "transport",
            "count": 3,
            "caseIds": clusters[0]["caseIds"],
        }
    ]


def test_empty_response_fault_is_contract(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "empty_response")
    for name in ("refunds", "shipping", "order"):
        top = _top(keyed[name])
        assert top["kind"] == "empty_response"
        assert top["suspects"][0]["component"] == "target.response"


def test_bad_json_fault_is_invalid_json(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "bad_json")
    for name in ("refunds", "shipping", "order"):
        assert _top(keyed[name])["kind"] == "invalid_json"


def test_auth_fault_is_target_auth(harness: Any) -> None:
    _run_id, keyed = run_fault(harness, "auth")
    for name in ("refunds", "shipping", "order"):
        top = _top(keyed[name])
        assert top["kind"] == "auth_failed"
        assert top["cluster"] == "transport"
        assert top["suspects"][0]["component"] == "target.auth"


# ---------------------------------------------------------------------------
# L0: a bare target yields inconclusive, never a guessed component
# ---------------------------------------------------------------------------


def test_l0_target_failure_is_inconclusive(client: TestClient, auth: dict[str, str]) -> None:
    def reply(request: Any) -> Any:
        question = request.json().get("input", "")
        if "refunds" in question:
            answer = "Refunds take a while."
        elif "A-1001" in question:
            answer = "Order A-1001 shipped from Rotterdam and is due in 2 days."
        else:
            answer = "Orders ship from Rotterdam and arrive in 2-4 business days."
        return json_reply({"answer": answer})

    bare = LocalServer(reply)
    try:
        target = client.post(
            "/v1/targets",
            headers=auth,
            json={
                "name": "bare-bones",
                "environment": "sandbox",
                "connectorKind": "http_json",
                "config": {
                    "url": f"{bare.url}/run",
                    "method": "POST",
                    "body": {"input": "{{input}}"},
                    "response": {"outputPath": "$.answer", "textPath": "$.answer"},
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
            json={"name": "l0-demo", "format": "jsonl", "content": DATASET},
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
        assert run["level"] == "L0", run

        diagnosis = client.get(f"/v1/runs/{run['id']}/diagnosis", headers=auth).json()
        assert len(diagnosis["items"]) == 1
        item = diagnosis["items"][0]
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        inputs = {case["id"]: str(case["input"]) for case in cases}
        assert "refunds" in inputs[item["caseId"]]
        assert item["verdict"] == "inconclusive"
        assert item["localisation"] == "none"
        assert item["findings"] == []
        assert any("L0" in note for note in item["missingEvidence"])
    finally:
        bare.close()


# ---------------------------------------------------------------------------
# Replay: one case re-executed against the current target behaviour
# ---------------------------------------------------------------------------


def test_replay_reruns_one_case_against_current_behaviour(harness: Any) -> None:
    client, auth = harness.client, harness.auth
    original_run_id, _keyed = run_fault(harness, "none")
    cases = client.get(f"/v1/runs/{original_run_id}/cases", headers=auth).json()["items"]
    order_case = next(case for case in cases if "A-1001" in str(case["input"]))

    # The target's behaviour changes after the original run (the operator
    # switches the fault in — the replay must see the world as it is now).
    switched = httpx.post(f"{harness.demo.base_url}/faults", json={"fault": "loop"}, timeout=5)
    assert switched.is_success, switched.text

    replay = client.post(
        f"/v1/runs/{original_run_id}/cases/{order_case['id']}/replay",
        headers=auth,
        json={},
    )
    assert replay.status_code == 202, replay.text
    body = replay.json()
    assert body["replayedFromRunId"] == original_run_id
    assert body["replayedFromCaseId"] == order_case["id"]
    new_run_id = str(body["id"])
    assert new_run_id != original_run_id

    finished = _wait(client, auth, new_run_id)
    assert finished["totalCases"] == 1
    _replay_spans(harness, new_run_id)

    diagnosis = client.get(f"/v1/runs/{new_run_id}/diagnosis", headers=auth).json()
    assert len(diagnosis["items"]) == 1
    assert _top(diagnosis["items"][0])["kind"] == "loop"

    # The original run is untouched: still a clean, passing record.
    original = client.get(f"/v1/runs/{original_run_id}/diagnosis", headers=auth).json()
    assert original["items"] == []
