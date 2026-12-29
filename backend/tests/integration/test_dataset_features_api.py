"""Duplicates, splits, promotion, lineage and the metric pinning guard.

Each of these is a v0.3.0 release blocker: a dataset feature that was specified and
is now implemented, so the tests are the record that "implemented" means the API
does it and says what it did.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROWS = (
    "\n".join(
        [
            json.dumps({"input": "capital of France?", "expectedOutput": "Paris", "tags": ["geo"]}),
            json.dumps({"input": "2 + 2?", "expectedOutput": "4"}),
            json.dumps({"input": "who wrote Dune?", "expectedOutput": "Frank Herbert"}),
            json.dumps({"input": "capital of France?", "expectedOutput": "Paris", "tags": ["geo"]}),
            json.dumps({"input": "capital of France?", "expectedOutput": "Paris", "tags": ["geo"]}),
        ]
    )
    + "\n"
)


def make_dataset(client: TestClient, auth: dict[str, str], **overrides: Any) -> dict[str, Any]:
    payload = {"name": "golden", "format": "jsonl", "content": ROWS}
    payload.update(overrides)
    response = client.post("/v1/datasets", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Duplicate detection (PR-M08-08)
# ---------------------------------------------------------------------------


def test_duplicate_lines_are_dropped_and_reported(client: TestClient, auth: dict[str, str]) -> None:
    body = make_dataset(client, auth)
    assert body["itemCount"] == 3
    report = body["version"]["report"]
    assert report["duplicateCount"] == 2
    assert report["duplicates"] == [
        {"line": 4, "duplicateOf": 1},
        {"line": 5, "duplicateOf": 1},
    ]


def test_the_surviving_items_keep_their_file_line_numbers(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A dropped duplicate must not renumber the rows that were kept: the operator's
    editor and our error messages have to agree."""
    dataset_id = make_dataset(client, auth)["id"]
    items = client.get(
        f"/v1/datasets/{dataset_id}/versions/1?includeItems=true", headers=auth
    ).json()["items"]
    assert [item["lineNo"] for item in items] == [1, 2, 3]


# ---------------------------------------------------------------------------
# Splits (PR-M08-06)
# ---------------------------------------------------------------------------


def test_splits_are_assigned_deterministically(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = make_dataset(client, auth, content=_many_rows(40))["id"]
    body = {
        "seed": 11,
        "splits": [{"name": "dev", "weight": 0.5}, {"name": "holdout", "weight": 0.5}],
    }

    first = client.post(f"/v1/datasets/{dataset_id}/versions/1/splits", headers=auth, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["counts"]["dev"] + first.json()["counts"]["holdout"] == 40

    items_first = {
        item["lineNo"]: item["split"]
        for item in client.get(
            f"/v1/datasets/{dataset_id}/versions/1?includeItems=true", headers=auth
        ).json()["items"]
    }
    # Assigning again with the same seed reproduces the same assignment.
    client.post(f"/v1/datasets/{dataset_id}/versions/1/splits", headers=auth, json=body)
    items_second = {
        item["lineNo"]: item["split"]
        for item in client.get(
            f"/v1/datasets/{dataset_id}/versions/1?includeItems=true", headers=auth
        ).json()["items"]
    }
    assert items_first == items_second

    # A different seed moves some items, which is what makes the seed meaningful.
    client.post(
        f"/v1/datasets/{dataset_id}/versions/1/splits",
        headers=auth,
        json={**body, "seed": 12},
    )
    items_third = {
        item["lineNo"]: item["split"]
        for item in client.get(
            f"/v1/datasets/{dataset_id}/versions/1?includeItems=true", headers=auth
        ).json()["items"]
    }
    assert items_third != items_first


def test_a_run_can_be_restricted_to_a_split(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = make_dataset(client, auth, content=_many_rows(20))["id"]
    client.post(
        f"/v1/datasets/{dataset_id}/versions/1/splits",
        headers=auth,
        json={
            "seed": 3,
            "splits": [{"name": "dev", "weight": 0.5}, {"name": "holdout", "weight": 0.5}],
        },
    )
    counts = client.get(f"/v1/datasets/{dataset_id}/versions/1/splits", headers=auth).json()[
        "counts"
    ]
    dataset_version_id = client.get(f"/v1/datasets/{dataset_id}", headers=auth).json()["versions"][
        0
    ]["id"]

    target_version_id = _target(client, auth)
    response = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": dataset_version_id,
            "targetVersionId": target_version_id,
            "metrics": ["status.ok"],
            "split": "holdout",
        },
    )
    assert response.status_code == 202, response.text
    assert response.json()["totalCases"] == counts["holdout"]

    missing = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": dataset_version_id,
            "targetVersionId": target_version_id,
            "metrics": ["status.ok"],
            "split": "test",
        },
    )
    assert missing.status_code == 400
    assert missing.json()["issues"][0]["path"] == "split"
    assert "'test'" in missing.json()["issues"][0]["message"]


def test_split_names_are_restricted(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = make_dataset(client, auth)["id"]
    response = client.post(
        f"/v1/datasets/{dataset_id}/versions/1/splits",
        headers=auth,
        json={"seed": 1, "splits": [{"name": "mine", "weight": 1.0}]},
    )
    assert response.status_code == 400
    assert "dev" in response.json()["issues"][0]["message"]


# ---------------------------------------------------------------------------
# Promotion and lineage (PR-M08-07, PR-M08-09)
# ---------------------------------------------------------------------------


def test_a_trace_can_be_promoted_into_a_new_version(
    client: TestClient, auth: dict[str, str]
) -> None:
    from sqlalchemy import select

    from tracelab_server.db.models import Project, Trace
    from tracelab_server.db.session import session_scope
    from tracelab_server.tenancy.service import AuthContext

    dataset_id = make_dataset(client, auth)["id"]
    trace_id = _insert_trace(client, auth)

    response = client.post(
        f"/v1/datasets/{dataset_id}/promote",
        headers=auth,
        json={
            "items": [
                {
                    "traceId": trace_id,
                    "input": "why did checkout fail?",
                    "expectedOutput": "because the card expired",
                    "tags": ["production"],
                }
            ]
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["currentVersion"] == 2
    assert body["itemCount"] == 4  # three kept from v1 plus the promoted one

    items = client.get(
        f"/v1/datasets/{dataset_id}/versions/2?includeItems=true", headers=auth
    ).json()["items"]
    promoted = items[-1]
    assert promoted["sourceTraceId"] == trace_id
    assert "promoted" in promoted["tags"]
    assert promoted["lineNo"] == 4

    lineage = client.get(f"/v1/datasets/{dataset_id}/lineage", headers=auth).json()
    assert [row["version"] for row in lineage["versions"]] == [1, 2]
    assert lineage["versions"][1]["promotedItems"][0]["sourceTraceId"] == trace_id
    del Project, AuthContext, select, session_scope, Trace


def test_promoting_an_unknown_trace_is_refused(client: TestClient, auth: dict[str, str]) -> None:
    dataset_id = make_dataset(client, auth)["id"]
    response = client.post(
        f"/v1/datasets/{dataset_id}/promote",
        headers=auth,
        json={"items": [{"traceId": "trc_doesnotexist", "input": "q", "expectedOutput": "a"}]},
    )
    assert response.status_code == 400
    assert "no trace" in response.json()["issues"][0]["message"].lower()
    # Nothing was written.
    assert client.get(f"/v1/datasets/{dataset_id}", headers=auth).json()["currentVersion"] == 1


def test_lineage_lists_the_runs_that_used_a_version(
    client: TestClient, auth: dict[str, str]
) -> None:
    dataset_id = make_dataset(client, auth)["id"]
    dataset_version_id = client.get(f"/v1/datasets/{dataset_id}", headers=auth).json()["versions"][
        0
    ]["id"]
    target_version_id = _target(client, auth)
    run = client.post(
        "/v1/runs",
        headers=auth,
        json={
            "datasetVersionId": dataset_version_id,
            "targetVersionId": target_version_id,
            "metrics": ["status.ok"],
        },
    )
    assert run.status_code == 202, run.text

    lineage = client.get(f"/v1/datasets/{dataset_id}/lineage", headers=auth).json()
    assert lineage["versions"][0]["runs"][0]["id"] == run.json()["id"]


# ---------------------------------------------------------------------------
# Metric pinning (PR-M07-01)
# ---------------------------------------------------------------------------


def test_publishing_the_catalog_twice_is_idempotent(
    client: TestClient, auth: dict[str, str]
) -> None:
    first = client.post("/v1/metrics/versions", headers=auth, json={})
    assert first.status_code == 201, first.text
    assert len(first.json()["created"]) >= 13
    second = client.post("/v1/metrics/versions", headers=auth, json={})
    assert second.status_code == 201
    assert second.json()["created"] == []
    assert len(second.json()["alreadyPinned"]) >= 13

    listed = client.get("/v1/metrics/versions", headers=auth).json()["items"]
    assert {row["metric"] for row in listed} >= {"status.ok", "judge.correctness"}


def test_republishing_a_version_with_new_logic_is_a_conflict(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard, exercised the way it would actually break: same id and version,
    different implementation."""
    from tracelab_server.evaluation import metrics as metrics_module

    assert (
        client.post(
            "/v1/metrics/versions", headers=auth, json={"metricIds": ["status.ok"]}
        ).status_code
        == 201
    )

    original = metrics_module.REGISTRY["status.ok"]
    tampered = metrics_module.MetricSpec(
        id=original.id,
        summary=original.summary,
        kind=original.kind,
        evaluate=lambda view, params: metrics_module.Outcome.measured(1.0),
    )
    monkeypatch.setitem(metrics_module.REGISTRY, "status.ok", tampered)

    response = client.post("/v1/metrics/versions", headers=auth, json={"metricIds": ["status.ok"]})
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "evaluator_version_immutable"
    assert body["conflicts"][0]["metric"] == "status.ok"
    assert body["conflicts"][0]["pinnedHash"] != body["conflicts"][0]["currentHash"]


def test_pinning_a_metric_that_does_not_exist_is_a_400(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = client.post(
        "/v1/metrics/versions", headers=auth, json={"metricIds": ["nope.metric"]}
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _many_rows(count: int) -> str:
    return "".join(
        json.dumps({"input": f"question {index}", "expectedOutput": f"answer {index}"}) + "\n"
        for index in range(count)
    )


def _target(client: TestClient, auth: dict[str, str]) -> str:
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "echo",
            "environment": "sandbox",
            "connectorKind": "http_json",
            "config": {
                "url": "http://127.0.0.1:9/run",
                "method": "POST",
                "body": {"input": "{{input}}"},
                "response": {"outputPath": "$.output"},
            },
        },
    )
    assert response.status_code == 201, response.text
    target_id = response.json()["id"]
    detail = client.get(f"/v1/targets/{target_id}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _insert_trace(client: TestClient, auth: dict[str, str]) -> str:
    """One trace to promote. The project slug comes from the key, not from the test
    fixture's assumption: the conftest bootstraps `parity`."""
    me = client.get("/v1/whoami", headers=auth)
    project = me.json()["projectId"] if me.status_code == 200 else "parity"
    response = client.post(
        "/v1/ingest",
        headers=auth,
        json={
            "traces": [
                {
                    "id": "trc_promoteme",
                    "projectId": project,
                    "name": "checkout",
                    "timestamp": "2026-12-27T10:00:00Z",
                    "spans": [],
                }
            ]
        },
    )
    assert response.status_code in (200, 201, 202), response.text
    return "trc_promoteme"
