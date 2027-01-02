"""Audit log (v0.8.0, M17): exactly one event per successful mutation,
attributable to member/key/bootstrap; failures and reads record nothing;
exports are admin-only and project-scoped.
"""

from __future__ import annotations

import csv
import io
import json

from fastapi.testclient import TestClient

from tracelab_server.db.models import AuditEvent
from tracelab_server.db.session import session_scope


def _audit_items(client: TestClient, auth: dict[str, str]) -> list[dict]:
    response = client.get("/v1/audit?limit=200", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_successful_mutations_are_audited_exactly_once(
    client: TestClient, auth: dict[str, str]
) -> None:
    before = len(_audit_items(client, auth))
    created = client.post(
        "/v1/members",
        headers=auth,
        json={"email": "audited@example.com", "password": "password-123"},
    )
    assert created.status_code == 201
    after = len(_audit_items(client, auth))
    assert after == before + 1
    event = _audit_items(client, auth)[0]
    assert event["method"] == "POST"
    assert event["path"] == "/v1/members"
    assert event["statusCode"] == 201
    assert event["actorKind"] == "key"
    assert event["role"] == "admin"
    # No body, no secret material in the event.
    assert "password" not in json.dumps(event)


def test_failed_mutations_and_reads_record_nothing(
    client: TestClient, auth: dict[str, str]
) -> None:
    before = len(_audit_items(client, auth))
    assert client.post("/v1/runs", headers=auth, json={}).status_code == 400
    assert client.get("/v1/runs", headers=auth).status_code == 200
    assert client.get("/v1/audit", headers=auth).status_code == 200
    assert len(_audit_items(client, auth)) == before


def test_login_is_attributed_to_the_member(client: TestClient, auth: dict[str, str]) -> None:
    client.post(
        "/v1/members",
        headers=auth,
        json={
            "email": "person@example.com",
            "password": "correct-horse-9",
            "role": "annotator",
        },
    )
    logged = client.post(
        "/v1/auth/login", json={"email": "person@example.com", "password": "correct-horse-9"}
    )
    assert logged.status_code == 200
    events = _audit_items(client, auth)
    login_events = [e for e in events if e["path"] == "/v1/auth/login"]
    assert len(login_events) == 1
    assert login_events[0]["actorKind"] == "member"
    assert login_events[0]["role"] == "annotator"
    assert login_events[0]["memberId"] == logged.json()["member"]["id"]
    assert login_events[0]["targetId"] == logged.json()["member"]["id"]


def test_export_jsonl_and_csv(client: TestClient, auth: dict[str, str]) -> None:
    client.post(
        "/v1/members",
        headers=auth,
        json={"email": "exp@example.com", "password": "password-123"},
    )
    jsonl = client.get("/v1/audit/export?format=jsonl", headers=auth)
    assert jsonl.status_code == 200
    lines = [line for line in jsonl.text.splitlines() if line.strip()]
    assert lines
    decoded = [json.loads(line) for line in lines]
    assert decoded[-1]["path"] == "/v1/members"
    # Chronological: timestamps non-decreasing.
    stamps = [row["createdAt"] for row in decoded]
    assert stamps == sorted(stamps)

    csv_response = client.get("/v1/audit/export?format=csv", headers=auth)
    assert csv_response.status_code == 200
    header, *rows = csv_response.text.splitlines()
    assert header.startswith("id,createdAt,actorKind")
    assert len(rows) == len(lines)


def test_csv_export_neutralises_formula_injection(
    client: TestClient, auth: dict[str, str], tenant: dict[str, str]
) -> None:
    """A cell starting with =, +, -, @ would execute as a formula when the
    export is opened in a spreadsheet; CSV rows prefix it with a quote so
    it stays inert text. JSONL is not escaped (JSON cannot be a formula)."""
    with session_scope() as session:
        session.add(
            AuditEvent(
                id="aud_csv_formula_test",
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                actor_kind="key",
                method="POST",
                path="=2+2",
                status_code=201,
            )
        )
    exported = client.get("/v1/audit/export?format=csv", headers=auth)
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert any(row["path"] == "'=2+2" for row in rows)

    jsonl = client.get("/v1/audit/export?format=jsonl", headers=auth)
    decoded = [json.loads(line) for line in jsonl.text.splitlines() if line.strip()]
    assert any(row["path"] == "=2+2" for row in decoded)


def test_target_id_comes_from_path_params(client: TestClient, auth: dict[str, str]) -> None:
    created = client.post(
        "/v1/members",
        headers=auth,
        json={"email": "target@example.com", "password": "password-123"},
    )
    member_id = created.json()["id"]
    assert client.delete(f"/v1/members/{member_id}", headers=auth).status_code == 204
    events = _audit_items(client, auth)
    deletes = [e for e in events if e["method"] == "DELETE"]
    assert deletes and deletes[0]["targetId"] == member_id
    assert deletes[0]["path"] == "/v1/members/{member_id}"
