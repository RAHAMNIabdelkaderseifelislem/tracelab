"""The role x route permission matrix, asserted exhaustively (v0.8.0 done-criterion).

Two assertions:
1. Coverage: every mutating route in the OpenAPI surface is classified in
   EXPECTED_MINIMUMS below (an unclassified new route fails this test), and
   the implementation matrix equals the expected one (drift fails).
2. Behaviour: for each classified route, credentials below the minimum role
   get 403 *before* the handler (payloads here are deliberately dummy — the
   guard runs ahead of validation), and the minimum role passes the guard
   (400/404 downstream is fine; 403 is not).

Bootstrap keys are admin, so the whole pre-0.8 test suite rides on the
admin row of this matrix.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tracelab_server.api.rbac import MATRIX
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import create_api_key

#: Independent copy of the intended matrix. If rbac.MATRIX and this disagree,
#: one of them is wrong — that disagreement is the test.
EXPECTED_MINIMUMS: dict[tuple[str, str], str] = {
    ("POST", "/v1/ingest"): "annotator",
    ("POST", "/v1/ingest/otlp/v1/traces"): "annotator",
    ("POST", "/v1/scores"): "annotator",
    ("POST", "/v1/jobs"): "annotator",
    ("POST", "/v1/credentials"): "admin",
    ("DELETE", "/v1/credentials/{credential_id}"): "admin",
    ("POST", "/v1/credentials/{credential_id}/verify"): "annotator",
    ("POST", "/v1/targets"): "admin",
    ("PATCH", "/v1/targets/{target_id}"): "admin",
    ("POST", "/v1/targets/{target_id}/probe"): "annotator",
    ("POST", "/v1/targets/{target_id}/authorize-adversarial"): "admin",
    ("POST", "/v1/datasets"): "annotator",
    ("POST", "/v1/datasets/{dataset_id}/versions"): "annotator",
    ("DELETE", "/v1/datasets/{dataset_id}/versions/{version}"): "admin",
    ("POST", "/v1/datasets/{dataset_id}/versions/{version}/splits"): "annotator",
    ("POST", "/v1/datasets/{dataset_id}/promote"): "annotator",
    ("POST", "/v1/runs"): "annotator",
    ("POST", "/v1/runs/{run_id}/cancel"): "annotator",
    ("PUT", "/v1/runs/{run_id}/cases/{case_id}/labels/{metric}"): "annotator",
    ("POST", "/v1/runs/{run_id}/diagnosis"): "annotator",
    ("POST", "/v1/runs/{run_id}/cases/{case_id}/diagnose"): "annotator",
    ("POST", "/v1/runs/{run_id}/cases/{case_id}/replay"): "annotator",
    ("POST", "/v1/baselines"): "admin",
    ("DELETE", "/v1/baselines/{baseline_id}"): "admin",
    ("POST", "/v1/prompts"): "admin",
    ("DELETE", "/v1/prompts/{prompt_id}"): "admin",
    ("POST", "/v1/prompts/{prompt_id}/versions"): "admin",
    ("PUT", "/v1/prompts/{prompt_id}/aliases/{alias}"): "admin",
    ("POST", "/v1/prompts/{prompt_id}/render"): "viewer",
    ("POST", "/v1/configs"): "admin",
    ("POST", "/v1/metrics/versions"): "admin",
    ("POST", "/v1/auth/logout"): "viewer",
    ("POST", "/v1/members"): "admin",
    ("PATCH", "/v1/members/{member_id}"): "admin",
    ("DELETE", "/v1/members/{member_id}"): "admin",
    ("GET", "/v1/members"): "admin",
    ("POST", "/v1/api-keys"): "admin",
    ("DELETE", "/v1/api-keys/{key_id}"): "admin",
    ("POST", "/v1/api-keys/{key_id}/rotate"): "admin",
    ("GET", "/v1/api-keys"): "admin",
    ("GET", "/v1/audit"): "admin",
    ("GET", "/v1/audit/export"): "admin",
    ("GET", "/v1/retention/policy"): "admin",
    ("PUT", "/v1/retention/policy"): "admin",
    ("POST", "/v1/retention/dry-run"): "annotator",
    ("POST", "/v1/retention/apply"): "admin",
    ("POST", "/v1/alerts/rules"): "admin",
    ("PUT", "/v1/alerts/rules/{rule_id}"): "admin",
    ("DELETE", "/v1/alerts/rules/{rule_id}"): "admin",
    ("POST", "/v1/alerts/rules/{rule_id}/test"): "admin",
    ("POST", "/v1/alerts/evaluate"): "admin",
    ("POST", "/v1/adversarial/packs/{pack}/materialize"): "annotator",
}

_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# Public by design: login mints the credential other routes require.
_PUBLIC_MUTATING = {("POST", "/v1/auth/login")}
_RANK = {"viewer": 0, "annotator": 1, "admin": 2}


@pytest.fixture
def role_headers(tenant: dict[str, str]) -> dict[str, dict[str, str]]:
    with session_scope() as session:
        keys = {
            role: create_api_key(
                session,
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                name=f"matrix-{role}",
                role=role,
            )
            for role in ("viewer", "annotator")
        }
    return {
        **{role: {"authorization": "Bearer key"} for role, key in keys.items()},
        "viewer": {"authorization": f"Bearer {keys['viewer']}"},
        "annotator": {"authorization": f"Bearer {keys['annotator']}"},
        "admin": {"authorization": f"Bearer {tenant['api_key']}"},
    }


def _openapi_routes(client: TestClient) -> set[tuple[str, str]]:
    spec: dict[str, Any] = client.app.openapi()  # type: ignore[attr-defined]
    routes: set[tuple[str, str]] = set()
    for path, operations in spec["paths"].items():
        for method in operations:
            routes.add((method.upper(), path))
    return routes


def test_matrix_matches_implementation() -> None:
    implemented = {(method, template): minimum for method, template, minimum in MATRIX}
    assert implemented == EXPECTED_MINIMUMS


def test_every_mutating_route_is_classified(client: TestClient) -> None:
    routes = _openapi_routes(client)
    mutating = {route for route in routes if route[0] in _MUTATING}
    unclassified = mutating - set(EXPECTED_MINIMUMS) - _PUBLIC_MUTATING
    assert not unclassified, f"unclassified mutating routes: {sorted(unclassified)}"
    # No stale entries either: every classified route must actually ship
    # (the materialize route shipped with the adversarial packs in v0.8.0).
    shipped = {route for route in EXPECTED_MINIMUMS if route in routes}
    assert shipped == set(EXPECTED_MINIMUMS)


@pytest.mark.parametrize(
    "method,template,minimum",
    [(m, t, r) for (m, t), r in sorted(EXPECTED_MINIMUMS.items())],
)
def test_role_matrix_behaviour(
    client: TestClient,
    role_headers: dict[str, dict[str, str]],
    method: str,
    template: str,
    minimum: str,
) -> None:
    routes = _openapi_routes(client)
    if (method, template) not in routes:
        pytest.skip(f"route {method} {template} ships in a later stage")
    path = re.sub(r"\{[^}]+\}", "x1", template)
    for role, headers in role_headers.items():
        response = client.request(method, path, headers=headers, json={})
        if _RANK[role] < _RANK[minimum]:
            assert response.status_code == 403, (
                f"{role} on {method} {path}: expected 403, got {response.status_code}"
            )
            assert response.json()["error"] == "forbidden"
        else:
            assert response.status_code != 403, (
                f"{role} on {method} {path}: guard refused a credential at {minimum}"
            )


def test_viewer_can_read_but_not_write(
    client: TestClient, role_headers: dict[str, dict[str, str]]
) -> None:
    viewer = role_headers["viewer"]
    assert client.get("/v1/runs", headers=viewer).status_code == 200
    assert client.get("/v1/datasets", headers=viewer).status_code == 200
    assert client.get("/v1/traces", headers=viewer).status_code == 200
    # Reads that are admin-only stay admin-only even though they are GETs.
    assert client.get("/v1/members", headers=viewer).status_code == 403
    assert client.get("/v1/audit", headers=viewer).status_code == 403
