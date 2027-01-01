"""Benchmark pipeline smoke: two faults measured end to end.

The full benchmark (``tools/benchmark/run_benchmark.py``) is a manual,
recorded measurement — its numbers are published in
``docs/benchmarks/v0.7.0-results.md`` and are not asserted in CI (latency
faults make exact accuracies machine-dependent). What CI does prove here
is the measurement pipeline itself: fault switching, span replay,
per-case diagnosis, corpus roles and scoring agree on the two faults
whose behaviour the v0.6.0 suite already pinned down.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(
    0, str(Path(__file__).resolve().parents[3] / "tools" / "benchmark")
)

import corpus  # noqa: E402
import scoring  # noqa: E402

from tests.integration.test_demo_agent_example import DemoServer, _dataset, _target  # noqa: E402
from tests.integration.test_diagnosis_demo import METRICS, _replay_spans, _wait  # noqa: E402
from tests.server_helpers import LocalServer, json_reply  # noqa: E402
from tracelab_server.config import reset_settings_cache  # noqa: E402

_GOLDEN_INPUTS = [
    "How long do refunds take?",
    "When will my order arrive?",
    "How much is the Pro plan?",
    "What is the status of order A-1001?",
    "What is the status of order A-9999?",
    "Can I pay with bitcoin?",
]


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
        dataset_id = _dataset(client, auth)
        target_version_id = _target(client, auth, demo)
        sink.requests.clear()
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


def _measure(harness: Any, fault: str) -> list[dict[str, Any]]:
    client, auth = harness.client, harness.auth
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
    harness.sink.requests.clear()

    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    by_input = {str(c["input"]): c for c in cases}
    expectation = corpus.FAULTS[fault]
    records = []
    for idx, text in enumerate(_GOLDEN_INPUTS):
        case = by_input[text]
        diag = client.get(
            f"/v1/runs/{run_id}/cases/{case['id']}/diagnosis", headers=auth
        ).json()
        ranked = [
            [f["kind"], (f["suspects"][0]["component"] if f.get("suspects") else None)]
            for f in diag.get("findings") or []
        ]
        role = (
            "affected"
            if isinstance(expectation.affected, tuple) and idx in expectation.affected
            else "control"
        )
        records.append(
            {
                "fault": fault,
                "item": idx,
                "split": "heldout" if idx in corpus.HELDOUT_ITEMS else "tune",
                "role": role,
                "verdict": diag.get("verdict"),
                "ranked": {"rules": ranked, "model": None, "both": None},
            }
        )
    return records


def test_benchmark_pipeline_measures_control_and_loop(harness: Any) -> None:
    records = _measure(harness, "none") + _measure(harness, "loop")
    assert len(records) == 12

    # The clean control stays silent: every none record is a control with
    # no rules findings (false-positive probe of the whole pipeline).
    none_records = [r for r in records if r["fault"] == "none"]
    assert all(r["role"] == "control" for r in none_records)
    assert all(r["ranked"]["rules"] == [] for r in none_records)

    # The loop fault lands top-1 on both order items (pinned since v0.6.0).
    results = scoring.aggregate(records)
    loop_rules = results["faults"]["loop"]["modes"]["rules"]["all"]
    assert loop_rules["n"] == 2
    assert loop_rules["top1_kind"] == 1.0
    assert results["overall"]["rules"]["false_positive_rate"]["all"] == 0.0
    assert results["overall"]["model"] == "unavailable"
