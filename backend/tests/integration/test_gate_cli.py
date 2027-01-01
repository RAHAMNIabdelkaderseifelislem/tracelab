"""``tracelab gate`` end to end (v0.7.0): exit codes against real runs.

Baseline/candidate runs come from the demo agent through the public API
(the same harness shape as the diagnosis/comparison suites); the gate
CLI itself is driven with its HTTP fetchers swapped for TestClient
ones, so everything except the literal socket is the shipped path.
The socket path is proven by the recorded run in
``examples/gate-regression/``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_demo_agent_example import DemoServer, _dataset, _target
from tests.integration.test_diagnosis_demo import _wait
from tracelab_server.config import reset_settings_cache
from tracelab_server.gate import cli as gate_cli
from tracelab_server.gate.cli import run_gate

METRICS = ["status.ok", "output.exact", "facts.covered", "latency.budget"]


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def harness(client: TestClient, auth: dict[str, str]) -> Any:
    demo = DemoServer(env={"TRACELAB_API_KEY": "tl_not_a_real_key"})
    try:
        yield SimpleNamespace(
            client=client,
            auth=auth,
            demo=demo,
            dataset_id=_dataset(client, auth),
            target_version_id=_target(client, auth, demo),
        )
    finally:
        demo.close()


def _run_fault(harness: Any, fault: str) -> str:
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
    return run_id


def _fetchers(client: TestClient, auth: dict[str, str]) -> tuple[Any, Any]:
    def resolve(name: str) -> str:
        response = client.get("/v1/baselines", headers=auth, params={"name": name})
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert items, f"baseline {name!r} missing"
        return str(items[0]["runId"])

    def fetch(baseline_run_id: str, candidate_run_id: str) -> dict[str, Any]:
        response = client.get(
            f"/v1/runs/{candidate_run_id}/comparison",
            headers=auth,
            params={"baseline": baseline_run_id},
        )
        assert response.status_code == 200, response.text
        return response.json()

    return fetch, resolve


def _promote(harness: Any, name: str, run_id: str) -> None:
    response = harness.client.post(
        "/v1/baselines", headers=harness.auth, json={"name": name, "runId": run_id}
    )
    assert response.status_code == 201, response.text


def test_control_run_passes_against_named_baseline(harness: Any) -> None:
    baseline = _run_fault(harness, "none")
    _promote(harness, "mainline", baseline)
    candidate = _run_fault(harness, "none")

    fetch, resolve = _fetchers(harness.client, harness.auth)
    report = run_gate(
        fetch_comparison=fetch,
        resolve_baseline=resolve,
        baseline_ref="mainline",
        candidate_id=candidate,
    )
    assert report["verdict"] == "pass"
    assert report["exitCode"] == 0
    assert report["baselineRunId"] == baseline


def test_seeded_regression_blocks(harness: Any) -> None:
    baseline = _run_fault(harness, "none")
    candidate = _run_fault(harness, "hallucinate")

    fetch, resolve = _fetchers(harness.client, harness.auth)
    report = run_gate(
        fetch_comparison=fetch,
        resolve_baseline=resolve,
        baseline_ref=baseline,  # by run id, no name promotion needed
        candidate_id=candidate,
    )
    assert report["verdict"] == "regression"
    assert report["exitCode"] == 1
    assert any("output.exact" in reason for reason in report["reasons"])


def test_undersized_candidate_is_inconclusive(harness: Any) -> None:
    baseline = _run_fault(harness, "none")
    candidate = _run_fault(harness, "none")

    fetch, resolve = _fetchers(harness.client, harness.auth)
    report = run_gate(
        fetch_comparison=fetch,
        resolve_baseline=resolve,
        baseline_ref=baseline,
        candidate_id=candidate,
        min_measured=7,  # the demo dataset has 6 items: nothing is comparable
    )
    assert report["verdict"] == "inconclusive"
    assert report["exitCode"] == 2


def test_cli_main_exit_codes_and_reports(
    harness: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    baseline = _run_fault(harness, "none")
    _promote(harness, "mainline", baseline)
    candidate = _run_fault(harness, "hallucinate")

    fetch, resolve = _fetchers(harness.client, harness.auth)
    monkeypatch.setattr(gate_cli, "http_fetchers", lambda base_url, api_key: (fetch, resolve))
    json_out = tmp_path / "gate.json"
    html_out = tmp_path / "gate.html"

    code = gate_cli.main(
        [
            "--run",
            candidate,
            "--baseline",
            "mainline",
            "--api-key",
            "tl_test",
            "--json-out",
            str(json_out),
            "--html-out",
            str(html_out),
        ]
    )
    assert code == 1  # regression
    out = capsys.readouterr().out
    assert "REGRESSION (exit 1)" in out

    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["verdict"] == "regression"
    assert report["candidateRunId"] == candidate
    assert "REGRESSION" in html_out.read_text(encoding="utf-8")


def test_cli_main_without_api_key_is_gate_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TRACELAB_API_KEY", raising=False)
    code = gate_cli.main(["--run", "evr_X", "--baseline", "mainline"])
    assert code == 3
    assert "no API key" in capsys.readouterr().err


def test_cli_main_bad_thresholds_are_gate_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRACELAB_API_KEY", "tl_test")
    assert gate_cli.main(["--run", "evr_X", "--baseline", "b", "--max-drop", "-1"]) == 3
    assert gate_cli.main(["--run", "evr_X", "--baseline", "b", "--min-measured", "0"]) == 3
    # Missing required flags are usage-shaped errors, also exit 3 (not 2,
    # which means inconclusive).
    assert gate_cli.main(["--run", "evr_X"]) == 3


def test_cli_main_malformed_payload_is_gate_error_not_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A payload shape the gate cannot judge (version skew) exits 3.

    Before the fix this raised KeyError out of ``main``: a traceback
    exits 1, which CI would read as a regression verdict.
    """

    def fetch(baseline_run_id: str, candidate_run_id: str) -> dict[str, Any]:
        # delta present but means missing: evaluate() cannot judge this.
        return {
            "metrics": [
                {
                    "metric": "m",
                    "delta": 0.1,
                    "baselineMeasured": 6,
                    "candidateMeasured": 6,
                }
            ],
            "findings": [],
        }

    def resolve(name: str) -> str:
        return "evr_BASELINE"

    monkeypatch.setattr(gate_cli, "http_fetchers", lambda base_url, api_key: (fetch, resolve))
    code = gate_cli.main(
        ["--run", "evr_CANDIDATE", "--baseline", "mainline", "--api-key", "tl_test"]
    )
    assert code == 3
    assert "unexpected comparison payload" in capsys.readouterr().err
