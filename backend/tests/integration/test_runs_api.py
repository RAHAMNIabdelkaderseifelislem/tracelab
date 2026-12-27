"""End-to-end: register a target, upload a golden dataset, run it, read the evidence.

These tests talk to a real PostgreSQL (created and migrated per session) and a
real HTTP server standing in for the user's agentic system.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

ITEMS = [
    {"key": "case-fr", "input": {"question": "capital of France"}, "expected": "Paris"},
    {"key": "case-ml", "input": {"question": "capital of Mali"}, "expected": "Bamako"},
    # Deliberately wrong expectation: the target is right, the dataset is not.
    {"key": "case-wrong", "input": {"question": "capital of France"}, "expected": "Lyon"},
]


def register_target(client: TestClient, url: str, **overrides: Any) -> dict[str, Any]:
    payload = {
        "name": "support-agent",
        "endpointUrl": url,
        "architecture": {
            "description": "planner + retrieval + tools",
            "components": [{"name": "planner", "kind": "llm"}],
        },
    }
    payload.update(overrides)
    response = client.post("/v1/targets", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def create_dataset(client: TestClient, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    dataset = client.post("/v1/datasets", json={"name": "golden set"}).json()
    version = client.post(
        f"/v1/datasets/{dataset['id']}/versions",
        json={"items": items or ITEMS, "changelog": "first"},
    )
    assert version.status_code == 201, version.text
    return {"dataset": dataset, "version": version.json()}


def test_full_loop_records_level_unknowns_and_ranked_faults(
    client: TestClient, echo_target: Any, session_factory: Any
) -> None:
    # 1. Register and probe a real target ------------------------------------
    target = register_target(client, echo_target.url)
    assert target["observedLevel"] is None, "a declared level is not an observation"

    probed = client.post(f"/v1/targets/{target['id']}/probe")
    assert probed.status_code == 200, probed.text
    probed_body = probed.json()
    assert probed_body["observedLevel"] == "L0"
    assert probed_body["lastProbe"]["ok"] is True
    assert probed_body["lastProbe"]["httpStatus"] == 200

    # 2. Golden dataset with immutability + dedupe ---------------------------
    created = create_dataset(client)
    version = created["version"]
    assert version["rowCount"] == 3
    assert version["contentHash"].startswith("sha256:")

    duplicate = client.post(
        f"/v1/datasets/{created['dataset']['id']}/versions", json={"items": list(reversed(ITEMS))}
    )
    assert duplicate.json()["deduplicated"] is True
    assert duplicate.json()["version"] == version["version"], "order must not create a new version"

    # 3. Run it ---------------------------------------------------------------
    run_response = client.post(
        "/v1/runs",
        json={
            "name": "nightly",
            "targetId": target["id"],
            "datasetVersionId": version["id"],
            "metrics": ["status_ok", "exact_match", "latency_budget", "tool_call_present"],
            "config": {"latencyBudgetMs": 2000},
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()

    assert run["status"] == "completed", run
    assert run["observabilityLevel"] == "L0"
    assert run["caseCount"] == 3
    assert run["passedCount"] == 2, run
    assert run["failedCount"] == 1, run
    assert run["meanScore"] is not None

    summary = run["summary"]
    assert summary["levelCounts"] == {"L0": 3}
    # The L1 metric must be reported as unavailable *with a reason*, never zero.
    unavailable = {entry["id"]: entry for entry in summary["unavailableMetrics"]}
    assert "tool_call_present" in unavailable
    assert "L1" in unavailable["tool_call_present"]["reasons"][0]
    assert any("L0" in caveat for caveat in summary["caveats"])

    # 4. Run detail: coverage, cases, ranked faults ---------------------------
    detail = client.get(f"/v1/runs/{run['id']}").json()
    coverage = {row["id"]: row for row in detail["metricCoverage"]}
    assert coverage["tool_call_present"]["unavailable"] == 3
    assert coverage["tool_call_present"]["measured"] == 0
    assert coverage["exact_match"]["measured"] == 3

    statuses = {case["caseKey"]: case["status"] for case in detail["cases"]}
    assert statuses == {"case-fr": "pass", "case-ml": "pass", "case-wrong": "fail"}

    # One failing case out of three measured -> case-specific, not systematic.
    assert detail["likelyFaults"], "a failing case must produce a ranked fault"
    top = detail["likelyFaults"][0]
    assert top["component"] == "case.input"
    assert top["cases"] == 1
    assert top["level"] == "L0"
    assert top["evidence"]

    # 5. The failing case carries the case, the error/metric and the evidence -
    case = client.get(f"/v1/runs/{run['id']}/cases/case-wrong").json()
    assert case["status"] == "fail"
    assert case["input"] == {"question": "capital of France"}
    assert case["expected"] == "Lyon", "the expectation is shown so a human can judge it"
    assert case["output"] == "Paris"
    assert case["evidence"]["request"]["input"] == {"question": "capital of France"}
    assert case["evidence"]["response"]["httpStatus"] == 200
    scores = {score["metricId"]: score for score in case["scores"]}
    assert scores["exact_match"]["value"] == 0.0
    assert scores["exact_match"]["passed"] is False
    assert scores["tool_call_present"]["value"] is None
    assert scores["tool_call_present"]["unavailableReason"]
    assert case["findings"][0]["component"] == "case.input"
    assert case["findings"][0]["evidence"]

    # 6. Persisted state respects the "unknown has a reason" invariant --------
    with session_factory() as session:
        nulls_without_reason = session.execute(
            text(
                "SELECT count(*) FROM run_scores WHERE value IS NULL AND unavailable_reason IS NULL"
            )
        ).scalar_one()
        assert nulls_without_reason == 0
        audited = session.execute(
            text("SELECT count(*) FROM audit_logs WHERE action LIKE 'run.%'")
        ).scalar_one()
        assert audited == 2, "run.create and run.complete are both audited"


def test_l1_target_unlocks_metadata_metrics(client: TestClient, l1_target: Any) -> None:
    target = register_target(client, l1_target.url, name="l1-agent")
    client.post(f"/v1/targets/{target['id']}/probe")
    created = create_dataset(
        client,
        [
            {
                "key": "case-fr",
                "input": {"question": "capital of France"},
                "expected": "Paris",
                "metadata": {"expectedTool": "lookup_country"},
            },
        ],
    )
    run = client.post(
        "/v1/runs",
        json={
            "name": "l1 run",
            "targetId": target["id"],
            "datasetVersionId": created["version"]["id"],
            "metrics": ["status_ok", "exact_match", "tool_call_present", "token_budget"],
            "config": {"tokenBudget": 100},
        },
    ).json()

    assert run["observabilityLevel"] == "L1", run
    assert run["passedCount"] == 1
    detail = client.get(f"/v1/runs/{run['id']}").json()
    case = detail["cases"][0]
    scores = {score["metricId"]: score for score in case["scores"]}
    assert scores["tool_call_present"]["value"] == 1.0
    assert scores["token_budget"]["value"] == 1.0
    assert case["evidence"]["response"]["metadataKeys"] == ["steps", "toolCalls", "usage"]


def test_target_outage_is_classified_and_evidence_is_kept(
    client: TestClient, echo_target: Any
) -> None:
    target = register_target(client, echo_target.url, name="flaky")
    created = create_dataset(
        client,
        [
            {"key": "case-fr", "input": {"question": "capital of France"}, "expected": "Paris"},
        ],
    )
    echo_target.responder = lambda payload: (503, {"error": "upstream down"})

    run = client.post(
        "/v1/runs",
        json={
            "name": "outage",
            "targetId": target["id"],
            "datasetVersionId": created["version"]["id"],
            "metrics": ["status_ok"],
        },
    ).json()

    assert run["status"] == "completed_with_errors"
    assert run["errorCount"] == 1
    case = client.get(f"/v1/runs/{run['id']}/cases/case-fr").json()
    assert case["error"]["kind"] == "server_error"
    assert case["httpStatus"] == 503
    findings = case["findings"]
    assert findings[0]["component"] == "target.application"
    assert findings[0]["confidence"] >= 0.6
    assert "503" in findings[0]["hypothesis"]


def test_unreachable_target_reports_transport_error(client: TestClient) -> None:
    target = register_target(client, "http://127.0.0.1:9/run", name="dark")
    created = create_dataset(
        client,
        [
            {"key": "case-fr", "input": {"question": "capital of France"}, "expected": "Paris"},
        ],
    )
    run = client.post(
        "/v1/runs",
        json={
            "name": "unreachable",
            "targetId": target["id"],
            "datasetVersionId": created["version"]["id"],
            "metrics": ["status_ok"],
        },
    ).json()
    case = client.get(f"/v1/runs/{run['id']}/cases/case-fr").json()
    assert case["status"] == "error"
    assert case["error"]["kind"] in ("transport_error", "timeout")
    assert case["findings"][0]["component"] in ("network", "target.endpoint")


def test_metric_catalog_states_level_requirements(client: TestClient) -> None:
    catalog = client.get("/v1/metrics/catalog").json()
    ids = {item["id"] for item in catalog["items"]}
    assert {"exact_match", "status_ok", "tool_call_present"} <= ids
    tool = next(item for item in catalog["items"] if item["id"] == "tool_call_present")
    assert tool["requiresLevel"] == "L1"
    assert catalog["catalogVersion"] == "1"


def test_unknown_metric_is_rejected_not_ignored(client: TestClient, echo_target: Any) -> None:
    target = register_target(client, echo_target.url, name="typo")
    created = create_dataset(client)
    response = client.post(
        "/v1/runs",
        json={
            "name": "typo",
            "targetId": target["id"],
            "datasetVersionId": created["version"]["id"],
            "metrics": ["exact_matc"],
        },
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_payload"


def test_authentication_is_required_and_errors_are_uniform(client: TestClient) -> None:
    anonymous = TestClient(client.app)
    response = anonymous.get("/v1/targets")
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "unauthorized"
    assert body["requestId"]
    assert response.headers["x-request-id"] == body["requestId"]


def test_unknown_target_is_404_not_403(client: TestClient) -> None:
    response = client.get("/v1/targets/tgt_01JABCDEFGHJKMNPQRSTVWXYZ0")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_create_run_validates_references(client: TestClient) -> None:
    response = client.post(
        "/v1/runs",
        json={
            "name": "bad",
            "targetId": "tgt_01JABCDEFGHJKMNPQRSTVWXYZ0",
            "datasetVersionId": "dsv_01JABCDEFGHJKMNPQRSTVWXYZ0",
            "metrics": ["status_ok"],
        },
    )
    assert response.status_code == 404


def test_readyz_reports_schema_revision(client: TestClient) -> None:
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["schemaRevision"]

    capabilities = client.get("/v1/meta/capabilities").json()
    assert capabilities["observabilityLevels"][0]["id"] == "L0"
    assert capabilities["incompleteFeatures"], "unfinished features must be declared in the API"


def test_probe_records_failure_without_blaming_the_agent(
    client: TestClient, echo_target: Any
) -> None:
    target = register_target(client, echo_target.url, name="probe-me")
    echo_target.responder = lambda payload: (401, {"detail": "bad token"})
    probed = client.post(f"/v1/targets/{target['id']}/probe").json()
    assert probed["lastProbe"]["ok"] is False
    assert probed["lastProbe"]["kind"] == "auth_failed"
    assert probed["observedLevel"] is None


def test_openapi_documents_the_contract_including_auth(client: TestClient) -> None:
    document = client.get("/openapi.json").json()
    assert document["openapi"].startswith("3.1")
    assert len(document["paths"]) >= 14
    schemes = document["components"]["securitySchemes"]
    assert "HTTPBearer" in schemes
    # Only discovery routes are public; everything that reads or writes tenant
    # data must show auth in the contract, so a generated client cannot forget it.
    public = {"/healthz", "/readyz", "/version", "/v1/meta/capabilities", "/v1/metrics/catalog"}
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            if method not in {"get", "post", "patch", "delete"}:
                continue
            if path in public:
                assert "security" not in operation, f"{path} must stay public"
            else:
                assert operation.get("security"), f"{path} {method} must require auth"
