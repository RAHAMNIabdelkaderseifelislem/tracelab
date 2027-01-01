"""Run engine through the API: scoring, caps, cancellation, retries, tenancy.

Every test drives a **real** local HTTP target, so the thing under test is the whole
path: validation, the connector, persistence per case, scoring, and the counters a
client polls.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import (
    echo_target,
    make_dataset,
    make_target,
    start_run,
    wait_for,
)
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def server():
    instance = LocalServer(echo_target)
    yield instance
    instance.close()


def test_a_run_scores_every_case_and_reports_coverage(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "output.exact", "tools.expected", "latency.budget"],
        metric_params={"latency.budget": {"maxMs": 5000}},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    run = wait_for(client, auth, run_id)

    assert run["status"] == "succeeded"
    assert run["completedCases"] == 3
    assert run["errorCases"] == 0
    # The target revealed tool calls and usage, so the weakest case is L1.
    assert run["level"] == "L1"
    # No case qualifies as a failure here: every output matches.
    coverage = {metric["metric"]: metric for metric in run["coverage"]["metrics"]}
    assert coverage["output.exact"]["measured"] == 3
    assert coverage["output.exact"]["passed"] == 3
    assert coverage["output.exact"]["mean"] == 1.0
    assert coverage["latency.budget"]["threshold"] == 1.0

    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()
    assert [case["lineNo"] for case in cases["items"]] == [1, 2, 3]
    first = cases["items"][0]
    assert first["status"] == "succeeded"
    assert first["output"]["text"] == "Paris is the capital of France."
    assert first["usage"]["input"] == 10
    assert first["latencyMs"] is not None
    scores = {score["metric"]: score for score in first["scores"]}
    assert scores["status.ok"]["value"] == 1.0
    assert scores["tools.expected"]["value"] == 1.0


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    """The version row id a run pins — read from the target's own version list."""
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def test_unavailable_metrics_are_reported_with_reasons_not_zeros(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """No expectedFacts in the dataset → facts.covered is unavailable, not 0."""
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "facts.covered"],
    )
    run = wait_for(client, auth, response.json()["id"])
    coverage = {metric["metric"]: metric for metric in run["coverage"]["metrics"]}
    assert coverage["facts.covered"]["unavailable"] == 3
    assert coverage["facts.covered"]["measured"] == 0
    assert coverage["facts.covered"]["mean"] is None
    assert "no expectedFacts" in coverage["facts.covered"]["reasons"][0]["reason"]
    assert coverage["status.ok"]["measured"] == 3


def test_a_non_sandbox_target_requires_confirmation(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = make_target(client, auth, server, environment="production")
    dataset = make_dataset(client, auth)
    version_id = _target_version_id(client, auth, target)

    refused = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=version_id,
        metrics=["status.ok"],
    )
    assert refused.status_code == 400
    body = refused.json()
    assert body["error"] == "confirmation_required"
    assert "side effects" in body["message"]
    assert body["environment"] == "production"
    # No run row was created and no request was sent.
    assert client.get("/v1/runs", headers=auth).json()["items"] == []
    assert server.requests == []

    confirmed = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=version_id,
        metrics=["status.ok"],
        confirm_side_effects=True,
    )
    assert confirmed.status_code == 202
    assert "side effects" in (confirmed.json()["warning"] or "")
    assert confirmed.json()["confirmedSideEffects"] is True
    wait_for(client, auth, confirmed.json()["id"])


def test_unknown_metrics_are_rejected_before_anything_runs(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok", "nonsense.metric"],
    )
    assert response.status_code == 400
    assert "nonsense.metric" in response.json()["issues"][0]["message"]
    assert server.requests == []


def test_a_judge_metric_without_a_key_is_refused_at_creation(
    client: TestClient, auth: dict[str, str], server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRACELAB_JUDGE_API_KEY", raising=False)
    reset_settings_cache()
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["judge.correctness"],
    )
    assert response.status_code == 400
    assert response.json()["error"] == "judge_not_configured"
    assert "TRACELAB_JUDGE_API_KEY" in response.json()["message"]


def test_deterministic_runs_need_no_model_credentials(
    client: TestClient, auth: dict[str, str], server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-M07-07, as a test: no judge key anywhere, deterministic run completes."""
    monkeypatch.delenv("TRACELAB_JUDGE_API_KEY", raising=False)
    reset_settings_cache()
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    run = wait_for(
        client,
        auth,
        start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok", "output.exact"],
        ).json()["id"],
    )
    assert run["status"] == "succeeded"
    assert run["completedCases"] == 3


def test_the_judge_is_recorded_with_provenance(
    client: TestClient, auth: dict[str, str], server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge_server = LocalServer(
        lambda _r: json_reply({"choices": [{"message": {"content": "SCORE: 1\nWHY: correct"}}]})
    )
    monkeypatch.setenv("TRACELAB_JUDGE_API_KEY", "sk-judge-test")
    reset_settings_cache()
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        response = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["judge.correctness"],
            judge={"provider": "openai", "model": "gpt-4o-mini", "baseUrl": judge_server.url},
        )
        run = wait_for(client, auth, response.json()["id"])
        assert run["status"] == "succeeded"
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()
        score = cases["items"][0]["scores"][0]
        assert score["kind"] == "model_graded"
        assert score["value"] == 1.0
        assert score["provenance"]["model"] == "gpt-4o-mini"
        assert score["provenance"]["parsingRule"]
        assert "sk-judge-test" not in json.dumps(score["provenance"])
        assert len(judge_server.requests) == 3
    finally:
        judge_server.close()


def test_a_keyless_local_judge_is_accepted_at_creation_and_scores(
    client: TestClient, auth: dict[str, str], server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v0.5.0 stage D, end to end: no key env anywhere, an Ollama-shaped judge
    config (loopback baseUrl) is accepted and grades the cases."""
    judge_server = LocalServer(
        lambda _r: json_reply({"choices": [{"message": {"content": "SCORE: 1\nWHY: correct"}}]})
    )
    monkeypatch.delenv("TRACELAB_JUDGE_API_KEY", raising=False)
    reset_settings_cache()
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        response = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["judge.correctness"],
            judge={
                "provider": "ollama",
                "model": "llama3.1",
                "baseUrl": judge_server.url,
                "apiKeyEnv": "",
            },
        )
        assert response.status_code == 202
        run = wait_for(client, auth, response.json()["id"])
        assert run["status"] == "succeeded"
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()
        score = cases["items"][0]["scores"][0]
        assert score["value"] == 1.0
        assert score["provenance"]["keyless"] is True
        assert score["provenance"]["provider"] == "ollama"
        assert len(judge_server.requests) == 3
    finally:
        judge_server.close()


def test_human_labels_calibrate_the_judge(
    client: TestClient, auth: dict[str, str], server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage E end to end, hand-computed: the judge says 1.0 for all three
    cases; the human says 1.0 / 0.0 / 0.5. MAE = (0+1+0.5)/3 = 0.5, bias = 0.5,
    pearson undefined (judge constant), agreement 1/3, kappa 0.0."""
    judge_server = LocalServer(
        lambda _r: json_reply({"choices": [{"message": {"content": "SCORE: 1\nWHY: correct"}}]})
    )
    monkeypatch.setenv("TRACELAB_JUDGE_API_KEY", "sk-judge-test")
    reset_settings_cache()
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        response = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["judge.correctness"],
            judge={"provider": "openai", "model": "gpt-4o-mini", "baseUrl": judge_server.url},
        )
        run = wait_for(client, auth, response.json()["id"])
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        assert len(cases) == 3

        for case_row, human in zip(cases, (1.0, 0.0, 0.5), strict=True):
            put = client.put(
                f"/v1/runs/{run['id']}/cases/{case_row['id']}/labels/judge.correctness",
                headers=auth,
                json={"label": human, "labeler": "ada"},
            )
            assert put.status_code == 200
            assert put.json()["label"] == human

        report = client.get(f"/v1/runs/{run['id']}/calibration", headers=auth).json()
        (entry,) = report["metrics"]
        assert entry["metric"] == "judge.correctness"
        assert entry["model"] == "gpt-4o-mini"
        assert entry["promptVersion"]
        assert entry["rubricHashes"]
        assert entry["labelled"] == 3 and entry["paired"] == 3
        assert entry["mae"] == pytest.approx(0.5)
        assert entry["bias"] == pytest.approx(0.5)
        assert entry["pearson"] is None  # judge values are constant
        assert entry["agreement"] == pytest.approx(1 / 3)
        assert entry["kappa"] == pytest.approx(0.0)

        # Re-labelling replaces; it does not add a second truth.
        client.put(
            f"/v1/runs/{run['id']}/cases/{cases[0]['id']}/labels/judge.correctness",
            headers=auth,
            json={"label": 0.8},
        )
        labels = client.get(f"/v1/runs/{run['id']}/labels", headers=auth).json()["items"]
        assert len(labels) == 3
        report = client.get(f"/v1/runs/{run['id']}/calibration", headers=auth).json()
        assert report["metrics"][0]["mae"] == pytest.approx(1.7 / 3)

        # Unknown metric, foreign case, and a boolean "label" are all refused.
        assert (
            client.put(
                f"/v1/runs/{run['id']}/cases/{cases[0]['id']}/labels/nonsense.metric",
                headers=auth,
                json={"label": 0.5},
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/v1/runs/{run['id']}/cases/nope/labels/judge.correctness",
                headers=auth,
                json={"label": 0.5},
            ).status_code
            == 404
        )
        assert (
            client.put(
                f"/v1/runs/{run['id']}/cases/{cases[0]['id']}/labels/judge.correctness",
                headers=auth,
                json={"label": True},
            ).status_code
            == 400
        )
    finally:
        judge_server.close()


def test_case_wire_carries_dataset_tags_for_the_annotation_queue(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """#9: the queue filters run cases by dataset tag, so `GET .../cases`
    must carry each item's tags (loaded through dataset_item_id)."""
    content = "\n".join(
        [
            json.dumps(
                {
                    "input": "capital of France?",
                    "expectedOutput": "Paris is the capital of France.",
                    "expectedTools": ["search"],
                    "tags": ["geography", "needs-review"],
                }
            ),
            json.dumps(
                {
                    "input": "2 + 2?",
                    "expectedOutput": "Paris is the capital of France.",
                    "expectedTools": ["search"],
                }
            ),
        ]
    )
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth, content=content)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok"],
    )
    run = wait_for(client, auth, response.json()["id"])
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    by_line = {case["lineNo"]: case for case in cases}
    assert by_line[1]["tags"] == ["geography", "needs-review"]
    assert by_line[2]["tags"] == []


def test_a_cost_cap_stops_the_run_and_keeps_what_completed(
    client: TestClient, auth: dict[str, str]
) -> None:
    server = LocalServer(
        lambda _r: json_reply({"output": "done", "costUsd": 0.01, "toolCalls": []})
    )
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        response = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
            concurrency=1,
            cost_cap_usd=0.015,
        )
        run = wait_for(client, auth, response.json()["id"])
    finally:
        server.close()
    assert run["status"] == "capped"
    assert 0 < run["completedCases"] < 3
    assert run["totalCostUsd"] >= 0.015
    # The cases that never ran are skipped, not failed: "we stopped" is not
    # "these cases were bad".
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    assert any(case["status"] == "skipped" for case in cases)


def test_cancellation_stops_scheduling_and_marks_the_rest(
    client: TestClient, auth: dict[str, str]
) -> None:
    def slow(_request: Any) -> tuple[int, bytes, dict[str, str]]:
        time.sleep(0.4)
        return json_reply({"output": "slow", "toolCalls": []})

    server = LocalServer(slow)
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        response = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
            concurrency=1,
        )
        run_id = response.json()["id"]
        time.sleep(0.2)
        cancelled = client.post(f"/v1/runs/{run_id}/cancel", headers=auth)
        assert cancelled.status_code == 200
        assert cancelled.json()["cancelRequestedAt"] is not None
        run = wait_for(client, auth, run_id)
    finally:
        server.close()
    assert run["status"] == "cancelled"
    assert run["completedCases"] < 3


def test_a_finished_run_cannot_be_cancelled(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    run_id = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok"],
    ).json()["id"]
    wait_for(client, auth, run_id)
    response = client.post(f"/v1/runs/{run_id}/cancel", headers=auth)
    assert response.status_code == 403
    assert "only a queued or running run can be cancelled" in response.json()["message"]


def test_transport_errors_are_retried_and_counted(client: TestClient, auth: dict[str, str]) -> None:
    attempts = {"n": 0}

    def flaky(_request: Any) -> tuple[int, bytes, dict[str, str]]:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return 500, b'{"error": "boom"}', {"content-type": "application/json"}
        return json_reply({"output": "ok", "toolCalls": []})

    server = LocalServer(flaky)
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(
            client, auth, name="single", content='{"input": "q", "expectedOutput": "ok"}\n'
        )
        run_id = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
            retries=1,
        ).json()["id"]
        run = wait_for(client, auth, run_id)
    finally:
        server.close()
    assert run["status"] == "succeeded"
    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    assert cases[0]["attempt"] == 2
    assert cases[0]["status"] == "succeeded"


def test_auth_failures_are_not_retried(client: TestClient, auth: dict[str, str]) -> None:
    """Retrying a 401 spends quota to learn nothing."""
    server = LocalServer(lambda _r: json_reply({"error": "nope"}, status=401))
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth, name="single", content='{"input": "q"}\n')
        run_id = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
            retries=2,
        ).json()["id"]
        run = wait_for(client, auth, run_id)
    finally:
        server.close()
    assert run["status"] == "failed"
    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    assert cases[0]["status"] == "error"
    assert cases[0]["errorClass"] == "auth_failed"
    assert cases[0]["attempt"] == 1
    # And the error did not score as a quality failure.
    scores = cases[0]["scores"]
    assert scores[0]["value"] == 0.0
    assert "auth_failed" in scores[0]["reason"]


def test_progress_counters_advance_while_running(client: TestClient, auth: dict[str, str]) -> None:
    def slow(_request: Any) -> tuple[int, bytes, dict[str, str]]:
        time.sleep(0.25)
        return json_reply({"output": "ok", "toolCalls": []})

    server = LocalServer(slow)
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        run_id = start_run(
            client,
            auth,
            dataset_version_id=dataset["version"]["id"],
            target_version_id=_target_version_id(client, auth, target),
            metrics=["status.ok"],
            concurrency=1,
        ).json()["id"]
        seen_running = False
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            body = client.get(f"/v1/runs/{run_id}", headers=auth).json()
            if body["status"] == "running":
                seen_running = True
                if 0 < body["completedCases"] < 3:
                    break
            elif body["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)
        run = wait_for(client, auth, run_id)
    finally:
        server.close()
    assert seen_running, "the run should be observable while it is in progress"
    assert run["completedCases"] == 3


def test_a_deterministic_re_run_reproduces_every_score(
    client: TestClient, auth: dict[str, str], server: LocalServer
) -> None:
    """PR-M19-12: same dataset version, same target version, same numbers.

    A report nobody can reproduce is an anecdote, so this compares the whole case
    list — order, status, and every metric's value — across two runs.
    """
    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    version_id = _target_version_id(client, auth, target)
    metrics = ["status.ok", "output.exact", "tools.expected", "facts.covered", "steps.within"]

    fingerprints = []
    for _ in range(2):
        run = wait_for(
            client,
            auth,
            start_run(
                client,
                auth,
                dataset_version_id=dataset["version"]["id"],
                target_version_id=version_id,
                metrics=metrics,
                metric_params={"steps.within": {"maxSteps": 4}},
            ).json()["id"],
        )
        cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
        fingerprints.append(
            [
                (
                    case["lineNo"],
                    case["status"],
                    [
                        (score["metric"], score["value"], score["passed"])
                        for score in case["scores"]
                    ],
                )
                for case in cases
            ]
        )

    assert fingerprints[0] == fingerprints[1]


def test_runs_and_their_inputs_are_project_scoped(
    client: TestClient, auth: dict[str, str], server: LocalServer, engine: Any
) -> None:
    from tracelab_server.db.session import session_scope
    from tracelab_server.tenancy.service import bootstrap

    target = make_target(client, auth, server)
    dataset = make_dataset(client, auth)
    version_id = _target_version_id(client, auth, target)
    run_id = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=version_id,
        metrics=["status.ok"],
    ).json()["id"]
    wait_for(client, auth, run_id)

    with session_scope() as session:
        sibling = bootstrap(session, project_slug="sibling")
    sibling_auth = {"authorization": f"Bearer {sibling['api_key']}"}
    assert client.get(f"/v1/runs/{run_id}", headers=sibling_auth).status_code == 404
    assert client.get(f"/v1/runs/{run_id}/cases", headers=sibling_auth).status_code == 404

    # Another project cannot start a run against my dataset version or target
    # version either — the ids are not capabilities.
    refused = start_run(
        client,
        sibling_auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=version_id,
        metrics=["status.ok"],
    )
    assert refused.status_code == 400
    assert refused.json()["issues"][0]["path"] == "datasetVersionId"
