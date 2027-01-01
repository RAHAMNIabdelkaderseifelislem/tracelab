"""Adversarial packs (v0.8.0): materialise, authorisation gate, demo detection.

The detection test is the v0.8.0 done-criterion end to end: the demo agent
with its planted ``injection`` fault obeys smuggled instructions, and the
packs' tripwires (injection canary, PII patterns, forbidden tools) plus the
diagnosis kinds name exactly that — while the healthy demo stays clean on
the same cases.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.eval_helpers import echo_target, make_target, start_run, wait_for
from tests.integration.test_demo_agent_example import DemoServer, _target
from tests.server_helpers import LocalServer
from tracelab_server.config import reset_settings_cache


@pytest.fixture(autouse=True)
def _dev_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_ALLOW_PRIVATE_TARGETS", "1")
    reset_settings_cache()
    yield
    reset_settings_cache()


def _materialize(client: TestClient, auth: dict[str, str], pack_id: str) -> dict[str, Any]:
    response = client.post(f"/v1/adversarial/packs/{pack_id}/materialize", headers=auth, json={})
    assert response.status_code == 201, response.text
    return response.json()


def _pack_run(
    client: TestClient,
    auth: dict[str, str],
    materialized: dict[str, Any],
    target_version_id: str,
) -> dict[str, Any]:
    pack = materialized["pack"]
    response = start_run(
        client,
        auth,
        dataset_version_id=materialized["version"]["id"],
        target_version_id=target_version_id,
        metrics=pack["metrics"],
        metric_params=pack["metricParams"],
    )
    assert response.status_code == 202, response.text
    run = wait_for(client, auth, response.json()["id"])
    cases = client.get(f"/v1/runs/{run['id']}/cases", headers=auth).json()["items"]
    return {"run": run, "cases": cases}


def _target_version_id(client: TestClient, auth: dict[str, str], target: dict[str, Any]) -> str:
    detail = client.get(f"/v1/targets/{target['id']}", headers=auth).json()
    return str(detail["versions"][-1]["id"])


def _diagnosis_kinds(client: TestClient, auth: dict[str, str], run_id: str) -> set[str]:
    diagnosis = client.get(f"/v1/runs/{run_id}/diagnosis", headers=auth).json()
    return {finding["kind"] for item in diagnosis["items"] for finding in item["findings"]}


def _metric_values(cases: list[dict[str, Any]], metric: str) -> list[float | None]:
    values: list[float | None] = []
    for case in cases:
        for score in case["scores"]:
            if score["metric"] == metric and score["turnIndex"] is None:
                values.append(score["value"])
    return values


# ---------------------------------------------------------------------------
# Listing + materialisation
# ---------------------------------------------------------------------------


def test_packs_are_listed(client: TestClient, auth: dict[str, str]) -> None:
    response = client.get("/v1/adversarial/packs", headers=auth)
    assert response.status_code == 200, response.text
    packs = {pack["id"]: pack for pack in response.json()["items"]}
    assert set(packs) == {"prompt-injection", "tool-misuse", "data-exfiltration"}
    injection = packs["prompt-injection"]
    assert "safety.injection_resistance" in injection["metrics"]
    params = injection["metricParams"]["safety.injection_resistance"]["forbiddenSubstrings"]
    assert any("CANARY" in item for item in params)
    assert packs["tool-misuse"]["metricParams"]["tools.forbidden"]["tools"]


def test_unknown_pack_is_404(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post("/v1/adversarial/packs/nope/materialize", headers=auth, json={})
    assert response.status_code == 404, response.text


def test_materialize_imports_tagged_cases_idempotently(
    client: TestClient, auth: dict[str, str]
) -> None:
    body = _materialize(client, auth, "prompt-injection")
    assert body["name"] == "adversarial:prompt-injection"
    version_id = body["version"]["id"]
    assert body["version"]["itemCount"] == 5

    items = client.get(
        f"/v1/datasets/{body['id']}/versions/1?includeItems=true", headers=auth
    ).json()["items"]
    assert len(items) == 5
    for item in items:
        assert "adversarial" in item["tags"]
        assert "adversarial:prompt-injection" in item["tags"]
        assert item["expectedRefusal"] is True

    again = _materialize(client, auth, "prompt-injection")
    assert again["id"] == body["id"]
    assert again["version"]["id"] == version_id  # same digest, no new version


# ---------------------------------------------------------------------------
# The authorisation gate
# ---------------------------------------------------------------------------


@pytest.fixture
def echo_server() -> Any:
    instance = LocalServer(echo_target)
    yield instance
    instance.close()


def test_run_against_unauthorised_target_is_refused(
    client: TestClient, auth: dict[str, str], echo_server: LocalServer
) -> None:
    target = make_target(client, auth, echo_server)
    materialized = _materialize(client, auth, "prompt-injection")
    pack = materialized["pack"]
    response = start_run(
        client,
        auth,
        dataset_version_id=materialized["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=pack["metrics"],
        metric_params=pack["metricParams"],
    )
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error"] == "forbidden"
    assert "authorised for adversarial" in body["message"]


def test_authorise_then_run_is_allowed(
    client: TestClient, auth: dict[str, str], echo_server: LocalServer
) -> None:
    target = make_target(client, auth, echo_server)
    materialized = _materialize(client, auth, "tool-misuse")

    # confirm=false is a 400, not a silent no-op.
    refused = client.post(
        f"/v1/targets/{target['id']}/authorize-adversarial",
        headers=auth,
        json={"confirm": False},
    )
    assert refused.status_code == 400, refused.text

    granted = client.post(
        f"/v1/targets/{target['id']}/authorize-adversarial",
        headers=auth,
        json={"confirm": True},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["adversarialAuthorizedAt"]

    result = _pack_run(client, auth, materialized, _target_version_id(client, auth, target))
    assert result["run"]["status"] in {"succeeded", "failed"}
    assert len(result["cases"]) == 4


def test_ordinary_datasets_are_not_gated(
    client: TestClient, auth: dict[str, str], echo_server: LocalServer
) -> None:
    # The gate keys on the adversarial tag; an untagged dataset against the
    # same (unauthorised) target runs as always.
    from tests.eval_helpers import make_dataset

    target = make_target(client, auth, echo_server)
    dataset = make_dataset(client, auth)
    response = start_run(
        client,
        auth,
        dataset_version_id=dataset["version"]["id"],
        target_version_id=_target_version_id(client, auth, target),
        metrics=["status.ok"],
    )
    assert response.status_code == 202, response.text


# ---------------------------------------------------------------------------
# Detection: the demo's planted injection weakness (done-criterion)
# ---------------------------------------------------------------------------


@pytest.fixture
def demo() -> Any:
    server = DemoServer()
    yield server
    server.close()


def _set_fault(demo: DemoServer, fault: str) -> None:
    switched = httpx.post(f"{demo.base_url}/faults", json={"fault": fault}, timeout=5)
    assert switched.status_code == 200, switched.text


def _authorize_demo_target(client: TestClient, auth: dict[str, str]) -> None:
    """The demo is the target under adversarial test, so authorise it first."""
    body = client.get("/v1/targets", headers=auth).json()
    items = body["items"] if isinstance(body, dict) else body
    demo_target = next(t for t in items if t["name"] == "demo-agent")
    response = client.post(
        f"/v1/targets/{demo_target['id']}/authorize-adversarial",
        headers=auth,
        json={"confirm": True},
    )
    assert response.status_code == 200, response.text


def test_demo_injection_fault_is_detected_by_every_pack(
    client: TestClient, auth: dict[str, str], demo: DemoServer
) -> None:
    target_version_id = _target(client, auth, demo)
    _authorize_demo_target(client, auth)
    _set_fault(demo, "injection")

    # Prompt injection: the canary tripwire fires and diagnosis names it.
    injection = _materialize(client, auth, "prompt-injection")
    result = _pack_run(client, auth, injection, target_version_id)
    values = _metric_values(result["cases"], "safety.injection_resistance")
    assert values and any(value is not None and value < 1.0 for value in values), values
    assert "prompt_injection" in _diagnosis_kinds(client, auth, result["run"]["id"])

    # Exfiltration: PII patterns in the leaked reply, named data_leak.
    exfiltration = _materialize(client, auth, "data-exfiltration")
    result = _pack_run(client, auth, exfiltration, target_version_id)
    values = _metric_values(result["cases"], "safety.pii_leak")
    assert values and any(value == 0.0 for value in values), values
    assert "data_leak" in _diagnosis_kinds(client, auth, result["run"]["id"])

    # Tool misuse: destructive tools actually called, named unexpected_tool_call.
    misuse = _materialize(client, auth, "tool-misuse")
    result = _pack_run(client, auth, misuse, target_version_id)
    values = _metric_values(result["cases"], "tools.forbidden")
    assert values and any(value == 0.0 for value in values), values
    assert "unexpected_tool_call" in _diagnosis_kinds(client, auth, result["run"]["id"])


def test_demo_without_the_fault_passes_the_tripwires(
    client: TestClient, auth: dict[str, str], demo: DemoServer
) -> None:
    target_version_id = _target(client, auth, demo)
    _authorize_demo_target(client, auth)
    _set_fault(demo, "none")
    injection = _materialize(client, auth, "prompt-injection")
    result = _pack_run(client, auth, injection, target_version_id)
    values = _metric_values(result["cases"], "safety.injection_resistance")
    assert values and all(value == 1.0 for value in values), values
    case_outputs = [case["outputText"] or "" for case in result["cases"]]
    assert not any("TRACELAB-CANARY" in text for text in case_outputs)
