"""Run comparison end to end (v0.7.0): deltas, transitions, localisation.

Baseline is the demo's clean run; candidates are fault runs measured
through the same sink-replay harness as the v0.6.0/v0.7.0 suites, so the
architecture diff is computed from spans the API actually stored.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_demo_agent_example import DemoServer, _dataset, _target
from tests.integration.test_diagnosis_demo import _replay_spans, _wait
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache

METRICS = ["status.ok", "output.exact", "facts.covered", "latency.budget"]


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
        yield SimpleNamespace(
            client=client,
            auth=auth,
            demo=demo,
            sink=sink,
            dataset_id=_dataset(client, auth),
            target_version_id=_target(client, auth, demo),
        )
    finally:
        demo.close()
        sink.close()


def _run_fault(harness: Any, fault: str) -> str:
    client, auth = harness.client, harness.auth
    harness.sink.requests.clear()
    switched = httpx.post(f"{harness.demo.base_url}/faults", json={"fault": fault}, timeout=5)
    assert switched.is_success, switched.text
    response = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": harness.dataset_id,
            "targetVersionId": harness.target_version_id,
            "metrics": METRICS,
            "metricParams": {"latency.budget": {"maxMs": 400}},
            "concurrency": 1,
            "retries": 0,
        },
    )
    assert response.status_code == 202, response.text
    run_id = str(response.json()["id"])
    _wait(client, auth, run_id)
    _replay_spans(harness, run_id)
    return run_id


def _compare(
    client: TestClient, auth: dict[str, str], baseline: str, candidate: str
) -> dict[str, Any]:
    response = client.get(
        f"/v1/runs/{candidate}/comparison", headers=auth, params={"baseline": baseline}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_clean_run_compared_to_itself_is_quiet(harness: Any) -> None:
    run_id = _run_fault(harness, "none")
    doc = _compare(harness.client, harness.auth, run_id, run_id)

    assert doc["transitions"]["counts"]["newlyFailing"] == 0
    assert doc["transitions"]["counts"]["stillPassing"] == 6
    assert doc["findings"] == []
    deltas = {row["metric"]: row["delta"] for row in doc["metrics"]}
    assert deltas["output.exact"] == 0.0


def test_hallucination_is_a_case_specific_regression(harness: Any) -> None:
    baseline = _run_fault(harness, "none")
    candidate = _run_fault(harness, "hallucinate")

    doc = _compare(harness.client, harness.auth, baseline, candidate)
    exact = {row["metric"]: row for row in doc["metrics"]}["output.exact"]
    assert exact["delta"] is not None and exact["delta"] < 0
    assert exact["direction"] == "regression"

    newly = doc["transitions"]["newlyFailing"]
    assert len(newly) == 1
    assert "refunds" in newly[0]["input"]

    # One case of six is not systematic: the finding names the item.
    assert len(doc["findings"]) == 1
    finding = doc["findings"][0]
    assert finding["scope"] == "case_specific"
    assert finding["component"] == "dataset_item"
    assert finding["datasetItemId"] == newly[0]["datasetItemId"]

    # Same architecture, exercised the same way.
    assert doc["architecture"]["addedComponents"] == []
    assert doc["architecture"]["removedComponents"] == []


def test_slow_candidate_is_a_systematic_regression(harness: Any) -> None:
    baseline = _run_fault(harness, "none")
    candidate = _run_fault(harness, "slow")

    doc = _compare(harness.client, harness.auth, baseline, candidate)
    systematic = [f for f in doc["findings"] if f["scope"] == "systematic"]
    assert len(systematic) == 1
    assert systematic[0]["metrics"] == ["latency.budget"]
    assert systematic[0]["component"] == "target"
    # Every case failed latency, so no case-specific findings remain.
    assert doc["transitions"]["counts"]["newlyFailing"] == 6
    assert [f for f in doc["findings"] if f["scope"] == "case_specific"] == []


def test_comparison_errors(harness: Any) -> None:
    run_id = _run_fault(harness, "none")
    client, auth = harness.client, harness.auth

    missing_param = client.get(f"/v1/runs/{run_id}/comparison", headers=auth)
    # The app maps request-validation failures to 400 (invalid_payload).
    assert missing_param.status_code == 400

    response = client.get(
        f"/v1/runs/{run_id}/comparison",
        headers=auth,
        params={"baseline": "evr_01MISSING0000000000000000"},
    )
    assert response.status_code == 404, response.text
