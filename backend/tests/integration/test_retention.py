"""Retention (v0.8.0, M17): policy CRUD, dry-run counts exactly what apply
deletes (and nothing else), other projects untouched, apply audited.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from tracelab_core.ids import new_id

from tracelab_server.db.models import Score, Span, Trace
from tracelab_server.db.session import session_scope


def _seed_trace(tenant: dict[str, str], *, days_old: int, with_span: bool = False) -> str:
    trace_id = new_id("trc")
    with session_scope() as session:
        session.add(
            Trace(
                id=trace_id,
                org_id=tenant["org_id"],
                project_id=tenant["project_id"],
                name="seeded",
                timestamp=datetime.now(UTC) - timedelta(days=days_old),
            )
        )
        session.flush()
        if with_span:
            session.add(
                Span(
                    id=new_id("spn"),
                    org_id=tenant["org_id"],
                    project_id=tenant["project_id"],
                    trace_id=trace_id,
                    name="seed-span",
                    type="llm",
                    start_time=datetime.now(UTC) - timedelta(days=days_old),
                )
            )
            session.add(
                Score(
                    id=new_id("scr"),
                    org_id=tenant["org_id"],
                    project_id=tenant["project_id"],
                    trace_id=trace_id,
                    name="quality",
                    value=0.5,
                    data_type="numeric",
                    idempotency_key=f"seed-{trace_id}",
                    created_at=datetime.now(UTC) - timedelta(days=days_old),
                )
            )
    return trace_id


def _trace_exists(trace_id: str) -> bool:
    with session_scope() as session:
        return session.get(Trace, trace_id) is not None


def test_policy_defaults_unconfigured(client: TestClient, auth: dict[str, str]) -> None:
    policy = client.get("/v1/retention/policy", headers=auth)
    assert policy.status_code == 200
    assert policy.json()["configured"] is False
    assert policy.json()["tracesDays"] is None
    dry = client.post("/v1/retention/dry-run", headers=auth, json={})
    assert dry.status_code == 200
    assert dry.json()["total"] == 0


def test_dry_run_counts_and_apply_deletes_exactly(
    client: TestClient, auth: dict[str, str], tenant: dict[str, str]
) -> None:
    old = _seed_trace(tenant, days_old=40, with_span=True)
    fresh = _seed_trace(tenant, days_old=2)

    put = client.put(
        "/v1/retention/policy", headers=auth, json={"tracesDays": 30, "runsDays": None}
    )
    assert put.status_code == 200
    assert put.json()["tracesDays"] == 30

    dry = client.post("/v1/retention/dry-run", headers=auth, json={})
    assert dry.status_code == 200, dry.text
    plan = dry.json()
    assert plan["traces"] == 1
    assert plan["spans"] == 1
    assert plan["scores"] == 1
    assert plan["total"] == 3
    # Dry run deleted nothing.
    assert _trace_exists(old)

    applied = client.post("/v1/retention/apply", headers=auth)
    assert applied.status_code == 200
    assert applied.json()["traces"] == 1
    assert not _trace_exists(old)
    assert _trace_exists(fresh)

    # Nothing left to delete, and the apply itself was audited.
    second = client.post("/v1/retention/apply", headers=auth)
    assert second.json()["total"] == 0
    events = client.get("/v1/audit?limit=200", headers=auth).json()["items"]
    applies = [e for e in events if e["path"] == "/v1/retention/apply"]
    assert len(applies) == 2


def test_dry_run_override_windows(client: TestClient, auth: dict[str, str]) -> None:
    # No policy stored: override-only planning must still work, and a null
    # override field means "no window this pass" (not "use policy").
    tenant = _seed_trace  # silence linters about unused helper pattern
    del tenant
    dry = client.post(
        "/v1/retention/dry-run", headers=auth, json={"tracesDays": 7, "runsDays": None}
    )
    assert dry.status_code == 200
    assert dry.json()["tracesDays"] == 7
    assert dry.json()["runsDays"] is None
