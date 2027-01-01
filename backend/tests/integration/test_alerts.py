"""Alert rules and signed webhooks (v0.8.1, #7).

Covers: rule CRUD with the secret shown exactly once, tenant isolation,
viewer read-only access, threshold evaluation over seeded runs/scores/
spans, HMAC signature verification against the delivered bytes, bounded
retries, and — the acceptance criterion — idempotent evaluation per
window (no duplicate pages) plus test-fire not consuming the alert slot.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from tracelab_core.ids import new_id

from tracelab_server.config import reset_settings_cache
from tracelab_server.core import ssrf
from tracelab_server.db.models import Span, Trace
from tracelab_server.db.models_eval import CaseScore, Run, RunCase
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import bootstrap, create_api_key


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


class _ReceiverHandler(BaseHTTPRequestHandler):
    received: ClassVar[list[dict[str, Any]]] = []
    scripted: ClassVar[list[int]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        _ReceiverHandler.received.append({"body": body, "headers": dict(self.headers)})
        status = _ReceiverHandler.scripted.pop(0) if _ReceiverHandler.scripted else 200
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def receiver() -> Iterator[Any]:
    _ReceiverHandler.received = []
    _ReceiverHandler.scripted = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ReceiverHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _hook_url(receiver: Any) -> str:
    return f"http://127.0.0.1:{receiver.server_address[1]}/hook"


@pytest.fixture
def versions(client: TestClient, auth: dict[str, str]) -> tuple[str, str]:
    """A target version + dataset version to hang seeded runs on."""
    dataset = client.post(
        "/v1/datasets",
        headers=auth,
        json={"name": "alerts-golden", "format": "jsonl", "content": '{"input": "hi"}\n'},
    )
    assert dataset.status_code == 201, dataset.text
    dataset_version_id = dataset.json()["version"]["id"]
    target = client.post(
        "/v1/targets",
        headers=auth,
        json={
            "name": "alerts-target",
            "environment": "sandbox",
            "connectorKind": "http_json",
            "config": {
                "url": "http://127.0.0.1:9/run",
                "method": "POST",
                "body": {"query": "{{input}}"},
                "response": {"outputPath": "$.output"},
            },
        },
    )
    assert target.status_code == 201, target.text
    detail = client.get(f"/v1/targets/{target.json()['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"]), dataset_version_id


def _seed_run(
    tenant: dict[str, str],
    versions: tuple[str, str],
    *,
    status: str,
    cost: float = 0.0,
    scores: list[float] | None = None,
) -> str:
    target_version_id, dataset_version_id = versions
    run_id = new_id("evr")
    with session_scope() as session:
        session.add(
            Run(
                id=run_id,
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                target_version_id=target_version_id,
                dataset_version_id=dataset_version_id,
                status=status,
                config={},
                metrics=["output.exact"],
                total_cost_usd=cost,
            )
        )
        session.flush()
        if scores is not None:
            case_id = new_id("rca")
            session.add(
                RunCase(
                    id=case_id,
                    run_id=run_id,
                    org_id=tenant["org_id"],
                    project_id=tenant["project_id"],
                    line_no=1,
                    status="succeeded",
                    input={"input": "hi"},
                )
            )
            session.flush()
            for value in scores:
                session.add(
                    CaseScore(
                        id=new_id("csc"),
                        run_id=run_id,
                        run_case_id=case_id,
                        org_id=tenant["org_id"],
                        project_id=tenant["project_id"],
                        metric="output.exact",
                        metric_version="1.1.0",
                        kind="deterministic",
                        aggregation="binary",
                        value=value,
                        passed=value >= 0.5,
                    )
                )
    return run_id


def _seed_spans(tenant: dict[str, str], durations_ms: list[float]) -> None:
    trace_id = new_id("trc")
    now = datetime.now(UTC)
    with session_scope() as session:
        session.add(
            Trace(
                id=trace_id,
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                name="alert-span-seed",
                timestamp=now,
            )
        )
        session.flush()
        for duration in durations_ms:
            session.add(
                Span(
                    id=new_id("spn"),
                    org_id=tenant["org_id"],
                    project_id=tenant["project_id"],
                    trace_id=trace_id,
                    name="llm-call",
                    type="llm",
                    start_time=now,
                    duration_ms=duration,
                )
            )


def _create_rule(
    client: TestClient, auth: dict[str, str], receiver: Any, **overrides: Any
) -> dict[str, Any]:
    payload = {
        "name": "error-rate-high",
        "metricKind": "error_rate",
        "comparator": "gt",
        "threshold": 0.25,
        "windowMinutes": 60,
        "webhookUrl": _hook_url(receiver),
    }
    payload.update(overrides)
    response = client.post("/v1/alerts/rules", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"].startswith("alr_")
    assert body["signingSecret"].startswith("whsec_")  # shown exactly once, here
    return body


def _expected_signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_rule_crud_secret_once_and_isolation(
    client: TestClient, auth: dict[str, str], receiver: Any, tenant: dict[str, str]
) -> None:
    created = _create_rule(client, auth, receiver)
    rule_id = created["id"]
    secret = created["signingSecret"]

    fetched = client.get(f"/v1/alerts/rules/{rule_id}", headers=auth)
    assert fetched.status_code == 200
    assert "signingSecret" not in fetched.json()  # never readable again
    assert fetched.json()["hasSigningSecret"] is True

    listed = client.get("/v1/alerts/rules", headers=auth).json()["items"]
    assert [row["id"] for row in listed] == [rule_id]

    updated = client.put(f"/v1/alerts/rules/{rule_id}", headers=auth, json={"threshold": 0.5})
    assert updated.status_code == 200, updated.text
    assert updated.json()["threshold"] == 0.5
    assert "signingSecret" not in updated.json()

    with session_scope() as session:
        other = bootstrap(session, project_slug="alerts-other-project")
    other_auth = {"Authorization": f"Bearer {other['api_key']}"}
    assert client.get(f"/v1/alerts/rules/{rule_id}", headers=other_auth).status_code == 404
    assert client.get("/v1/alerts/rules", headers=other_auth).json()["items"] == []

    deleted = client.delete(f"/v1/alerts/rules/{rule_id}", headers=auth)
    assert deleted.status_code == 204
    assert client.get(f"/v1/alerts/rules/{rule_id}", headers=auth).status_code == 404
    assert secret  # silence unused-variable lint in strict modes


def test_viewer_can_read_but_not_write(
    client: TestClient, auth: dict[str, str], receiver: Any, tenant: dict[str, str]
) -> None:
    created = _create_rule(client, auth, receiver)
    with session_scope() as session:
        secret = create_api_key(
            session,
            org_id=tenant["org_id"],
            project_id=tenant["project_id"],
            name="alerts-viewer",
            role="viewer",
        )
    viewer = {"Authorization": f"Bearer {secret}"}
    assert client.get("/v1/alerts/rules", headers=viewer).status_code == 200
    assert client.get("/v1/alerts/deliveries", headers=viewer).status_code == 200
    refused = client.post("/v1/alerts/rules", headers=viewer, json={"name": "nope"})
    assert refused.status_code == 403
    assert client.post(f"/v1/alerts/rules/{created['id']}/test", headers=viewer).status_code == 403


def test_error_rate_evaluation_fires_signed_once_per_window(
    client: TestClient,
    auth: dict[str, str],
    receiver: Any,
    tenant: dict[str, str],
    versions: tuple[str, str],
) -> None:
    created = _create_rule(client, auth, receiver)
    secret = created["signingSecret"]
    # 1 failed of 2 terminal runs in-window -> error_rate 0.5 > 0.25.
    _seed_run(tenant, versions, status="failed")
    _seed_run(tenant, versions, status="succeeded")

    first = client.post("/v1/alerts/evaluate", headers=auth)
    assert first.status_code == 200, first.text
    assert len(first.json()["fired"]) == 1
    delivery = first.json()["fired"][0]
    assert delivery["status"] == "delivered"
    assert delivery["value"] == 0.5
    assert delivery["attempts"] == 1

    # Idempotent per window: a second pass in the same window pages nothing.
    second = client.post("/v1/alerts/evaluate", headers=auth)
    assert second.json()["fired"] == []
    assert len(_ReceiverHandler.received) == 1

    # The delivered bytes carry a verifiable signature and the rule facts.
    hit = _ReceiverHandler.received[0]
    headers = {k.lower(): v for k, v in hit["headers"].items()}
    assert headers["x-tracelab-signature"] == _expected_signature(secret, hit["body"])
    assert headers["x-tracelab-delivery-id"] == delivery["id"]
    payload = json.loads(hit["body"])
    assert payload["type"] == "tracelab.alert.fired"
    assert payload["rule"]["id"] == created["id"]
    assert payload["value"] == 0.5

    deliveries = client.get("/v1/alerts/deliveries", headers=auth).json()["items"]
    assert len(deliveries) == 1
    assert deliveries[0]["kind"] == "alert"


def test_rule_below_threshold_does_not_fire(
    client: TestClient,
    auth: dict[str, str],
    receiver: Any,
    tenant: dict[str, str],
    versions: tuple[str, str],
) -> None:
    _create_rule(client, auth, receiver)
    _seed_run(tenant, versions, status="succeeded")
    _seed_run(tenant, versions, status="succeeded")
    response = client.post("/v1/alerts/evaluate", headers=auth)
    assert response.json()["fired"] == []
    assert _ReceiverHandler.received == []


def test_score_avg_and_p95_latency_rules(
    client: TestClient,
    auth: dict[str, str],
    receiver: Any,
    tenant: dict[str, str],
    versions: tuple[str, str],
) -> None:
    _create_rule(
        client,
        auth,
        receiver,
        name="quality-dropped",
        metricKind="score_avg",
        metricName="output.exact",
        comparator="lt",
        threshold=0.5,
    )
    _create_rule(
        client,
        auth,
        receiver,
        name="slow-window",
        metricKind="p95_latency",
        comparator="gt",
        threshold=250,
    )
    _seed_run(tenant, versions, status="succeeded", scores=[0.2])
    _seed_spans(tenant, [100.0, 200.0, 300.0])

    fired = client.post("/v1/alerts/evaluate", headers=auth).json()["fired"]
    assert len(fired) == 2
    by_value = {round(d["value"], 3) for d in fired}
    assert by_value == {0.2, 300.0}


def test_test_fire_does_not_consume_the_window_alert(
    client: TestClient,
    auth: dict[str, str],
    receiver: Any,
    tenant: dict[str, str],
    versions: tuple[str, str],
) -> None:
    created = _create_rule(client, auth, receiver)
    _seed_run(tenant, versions, status="failed")

    test = client.post(f"/v1/alerts/rules/{created['id']}/test", headers=auth)
    assert test.status_code == 200, test.text
    assert test.json()["kind"] == "test"
    assert test.json()["status"] == "delivered"

    fired = client.post("/v1/alerts/evaluate", headers=auth).json()["fired"]
    assert len(fired) == 1
    assert fired[0]["kind"] == "alert"
    assert len(_ReceiverHandler.received) == 2
    payload = json.loads(_ReceiverHandler.received[0]["body"])
    assert payload["type"] == "tracelab.alert.test"


def test_delivery_retries_are_bounded(
    client: TestClient, auth: dict[str, str], receiver: Any
) -> None:
    created = _create_rule(client, auth, receiver)

    _ReceiverHandler.scripted = [500, 500, 500, 500]
    failed = client.post(f"/v1/alerts/rules/{created['id']}/test", headers=auth).json()
    assert failed["status"] == "failed"
    assert failed["attempts"] == 3
    assert failed["lastStatusCode"] == 500

    _ReceiverHandler.scripted = [500, 200]
    recovered = client.post(f"/v1/alerts/rules/{created['id']}/test", headers=auth).json()
    assert recovered["status"] == "delivered"
    assert recovered["attempts"] == 2


def test_delivery_dials_validated_addresses_not_a_fresh_resolution(
    client: TestClient,
    auth: dict[str, str],
    receiver: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS-rebinding regression: delivery dials the guard's addresses only.

    The rule's hostname does not exist (``.test`` never resolves), so the
    POST can reach the receiver solely by dialling the pinned candidate the
    SSRF guard returned — a fresh resolution at dial time would fail DNS
    and record a failed delivery. The configured name must still arrive in
    the Host header.
    """
    port = receiver.server_address[1]
    host = "hooks.example.test"

    def fake_resolve(url: str, **kwargs: Any) -> list[ssrf.ResolvedTarget]:
        return [
            ssrf.ResolvedTarget(
                url=url,
                scheme="http",
                host=host,
                port=port,
                ip="127.0.0.1",
                path="/hook",
                query="",
            )
        ]

    monkeypatch.setattr(ssrf, "resolve_all", fake_resolve)
    created = client.post(
        "/v1/alerts/rules",
        headers=auth,
        json={
            "name": "pinned-delivery",
            "metricKind": "error_rate",
            "comparator": "gt",
            "threshold": 0.5,
            "windowMinutes": 60,
            "webhookUrl": f"http://{host}:{port}/hook",
        },
    )
    assert created.status_code == 201, created.text

    fired = client.post(f"/v1/alerts/rules/{created.json()['id']}/test", headers=auth)
    assert fired.status_code == 200, fired.text
    assert fired.json()["status"] == "delivered"
    assert len(_ReceiverHandler.received) == 1
    assert _ReceiverHandler.received[0]["headers"]["Host"] == f"{host}:{port}"


def test_invalid_rule_shapes_are_400(
    client: TestClient, auth: dict[str, str], receiver: Any
) -> None:
    url = _hook_url(receiver)
    bad_kind = client.post(
        "/v1/alerts/rules",
        headers=auth,
        json={
            "name": "x",
            "metricKind": "score_avg",  # metricName missing
            "comparator": "gt",
            "threshold": 1,
            "windowMinutes": 60,
            "webhookUrl": url,
        },
    )
    assert bad_kind.status_code == 400, bad_kind.text
    bad_metric = client.post(
        "/v1/alerts/rules",
        headers=auth,
        json={
            "name": "x",
            "metricKind": "nonsense",
            "comparator": "gt",
            "threshold": 1,
            "windowMinutes": 60,
            "webhookUrl": url,
        },
    )
    assert bad_metric.status_code == 400, bad_metric.text


def test_no_measurement_no_fire(client: TestClient, auth: dict[str, str], receiver: Any) -> None:
    """A window with no terminal runs has no error rate — never silently 0."""
    _create_rule(client, auth, receiver, comparator="lt", threshold=0.9)
    fired = client.post("/v1/alerts/evaluate", headers=auth).json()["fired"]
    assert fired == []
    assert _ReceiverHandler.received == []
