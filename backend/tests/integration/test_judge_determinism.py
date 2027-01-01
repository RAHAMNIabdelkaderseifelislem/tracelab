"""Judge provenance + determinism invariant (v0.7.0 stage 5, criterion 5).

"A judge score is labelled ``model_graded`` with model, prompt version,
params and parsing rules; deleting the judge leaves deterministic
results byte-identical."

Provenance shipped in v0.5.0 (asserted in ``test_runs_api``); this test
adds the determinism half: the same deterministic metrics, run with
and without a judge — and again after physically deleting the judge's
score rows — serialize byte-identically. A judge must never be able to
move a deterministic number.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from tests.eval_helpers import echo_target, make_dataset, make_target, start_run, wait_for
from tests.server_helpers import LocalServer, json_reply
from tracelab_server.config import reset_settings_cache
from tracelab_server.db.models import CaseScore
from tracelab_server.db.session import session_scope

DETERMINISTIC_METRICS = ["status.ok", "output.exact"]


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


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _deterministic_projection(client: TestClient, auth: dict[str, str], run_id: str) -> str:
    """The deterministic scores of a run as one canonical JSON string.

    Case ids differ between runs, so rows key on the case input — the
    values themselves (metric, value, passed) are the results.
    """
    cases = client.get(f"/v1/runs/{run_id}/cases", headers=auth).json()["items"]
    rows = [
        {
            "input": str(case["input"]),
            "metric": score["metric"],
            "value": score["value"],
            "passed": score["passed"],
        }
        for case in cases
        for score in case["scores"]
        if score["kind"] == "deterministic"
    ]
    rows.sort(key=lambda row: (row["input"], row["metric"]))
    return json.dumps(rows, sort_keys=True)


def test_deleting_the_judge_leaves_deterministic_results_byte_identical(
    client: TestClient,
    auth: dict[str, str],
    server: LocalServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    judge_server = LocalServer(
        lambda _r: json_reply({"choices": [{"message": {"content": "SCORE: 1\nWHY: correct"}}]})
    )
    monkeypatch.setenv("TRACELAB_JUDGE_API_KEY", "sk-judge-test")
    reset_settings_cache()
    try:
        target = make_target(client, auth, server)
        dataset = make_dataset(client, auth)
        dataset_version_id = dataset["version"]["id"]
        target_version_id = _target_version_id(client, auth, target)

        # Run A: deterministic metrics plus a configured judge.
        run_a = wait_for(
            client,
            auth,
            start_run(
                client,
                auth,
                dataset_version_id=dataset_version_id,
                target_version_id=target_version_id,
                metrics=[*DETERMINISTIC_METRICS, "judge.correctness"],
                judge={
                    "provider": "openai",
                    "model": "gpt-4o-mini",
                    "baseUrl": judge_server.url,
                },
            ).json()["id"],
        )
        assert run_a["status"] == "succeeded"

        # Every judge score is labelled and carries its full provenance:
        # model, prompt version, params, parsing rule, rubric hash.
        cases = client.get(f"/v1/runs/{run_a['id']}/cases", headers=auth).json()["items"]
        judge_scores = [
            score for case in cases for score in case["scores"] if score["kind"] == "model_graded"
        ]
        assert judge_scores
        assert {score["metric"] for score in judge_scores} == {"judge.correctness"}
        for score in judge_scores:
            provenance = score["provenance"]
            assert provenance["model"] == "gpt-4o-mini"
            assert provenance["promptVersion"] == "judge.correctness@1"
            assert isinstance(provenance["params"], dict)
            assert provenance["parsingRule"]
            assert provenance["rubricHash"]
        assert "sk-judge-test" not in json.dumps(judge_scores)

        with_judge = _deterministic_projection(client, auth, run_a["id"])

        # Run B: the judge deleted from the request entirely.
        run_b = wait_for(
            client,
            auth,
            start_run(
                client,
                auth,
                dataset_version_id=dataset_version_id,
                target_version_id=target_version_id,
                metrics=DETERMINISTIC_METRICS,
            ).json()["id"],
        )
        assert run_b["status"] == "succeeded"
        assert _deterministic_projection(client, auth, run_b["id"]) == with_judge

        # Run A again, after deleting the judge's rows from storage:
        # the deterministic remainder is still byte-identical.
        with session_scope() as session:
            session.execute(
                delete(CaseScore).where(
                    CaseScore.run_id == run_a["id"], CaseScore.kind == "model_graded"
                )
            )
        assert _deterministic_projection(client, auth, run_a["id"]) == with_judge
    finally:
        judge_server.close()
