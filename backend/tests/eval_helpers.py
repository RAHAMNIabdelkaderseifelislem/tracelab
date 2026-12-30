"""Shared helpers for the evaluation-run integration tests.

Extracted when v0.4.0 needed a second test module that starts runs: two copies of
"create a target, import a dataset, start a run, wait for it" is how a suite drifts
into testing two slightly different products.
"""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi.testclient import TestClient

from tests.server_helpers import LocalServer, json_reply

DATASET = (
    "\n".join(
        [
            json.dumps(
                {
                    "input": "capital of France?",
                    "expectedOutput": "Paris is the capital of France.",
                    "expectedTools": ["search"],
                }
            ),
            json.dumps(
                {
                    "input": "2 + 2?",
                    "expectedOutput": "Paris is the capital of France.",
                    "expectedTools": ["search"],
                }
            ),
            json.dumps(
                {"input": "who wrote Dune?", "expectedOutput": "Paris is the capital of France."}
            ),
        ]
    )
    + "\n"
)


def echo_target(_request: Any) -> tuple[int, bytes, dict[str, str]]:
    return json_reply(
        {
            "output": {"text": "Paris is the capital of France."},
            "toolCalls": [{"name": "search", "arguments": {"q": "capital"}}],
            "usage": {"input": 10, "output": 5},
            "costUsd": 0.0001,
            "steps": 2,
        }
    )


def make_target(
    client: TestClient,
    auth: dict[str, str],
    server: LocalServer,
    *,
    name: str = "demo",
    environment: str = "sandbox",
) -> dict[str, Any]:
    response = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": name,
            "environment": environment,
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
                    "costPath": "$.costUsd",
                    "stepsPath": "$.steps",
                },
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_dataset(
    client: TestClient, auth: dict[str, str], *, name: str = "golden", content: str = DATASET
) -> dict[str, Any]:
    response = client.post(
        "/v1/datasets",
        headers=auth,
        json={"name": name, "format": "jsonl", "content": content},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"dataset": body, "version": body["version"]}


def wait_for(
    client: TestClient, auth: dict[str, str], run_id: str, timeout: float = 120.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/v1/runs/{run_id}", headers=auth).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
            return body
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish: {body['status']}")


def start_run(client: TestClient, auth: dict[str, str], **overrides: Any) -> Any:
    payload: dict[str, Any] = {
        "datasetVersionId": overrides.pop("dataset_version_id"),
        "targetVersionId": overrides.pop("target_version_id"),
        "metrics": ["status.ok"],
        "concurrency": 2,
        "retries": 0,
    }
    payload.update(overrides)
    return client.post("/v1/runs", headers=auth, json=payload)
