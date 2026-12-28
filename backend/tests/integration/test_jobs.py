"""The Postgres queue: enqueue, claim, execute, retry and lease recovery."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from tracelab_core.clock import now

from tests.factories import trace
from tracelab_server.db.models import Job
from tracelab_server.db.session import session_scope
from tracelab_server.jobs import queue, worker
from tracelab_server.tenancy.service import bootstrap


def test_enqueue_and_worker_reprices_a_trace(client: TestClient, auth: dict[str, str]) -> None:
    client.post("/v1/ingest", json={"traces": [trace("trc_a")]}, headers=auth)
    response = client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "trc_a"}}, headers=auth
    )
    assert response.status_code == 202
    job_id = response.json()["id"]

    assert worker.run_once(worker_id="test-worker") == 1
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "succeeded"
        assert job.attempts == 1


def test_reprice_uses_the_price_book_and_keeps_unknown_models(
    client: TestClient, auth: dict[str, str]
) -> None:
    payload = trace("trc_a")
    payload["spans"][0]["costUsd"] = 0  # deliberately wrong
    payload["spans"].append(
        {
            "id": "spn_unknown",
            "traceId": "trc_a",
            "name": "mystery",
            "type": "llm",
            "startTime": "2026-12-27T10:00:09.000Z",
            "endTime": "2026-12-27T10:00:10.000Z",
            "status": "ok",
            "model": "not-a-real-model",
            "usage": {"input": 1000, "output": 1000},
            "costUsd": None,
        }
    )
    client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)
    client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "trc_a"}}, headers=auth
    )
    worker.run_once(worker_id="test-worker")

    spans = client.get("/v1/traces/trc_a", headers=auth).json()["trace"]["spans"]
    prices = {span["id"]: span.get("costUsd") for span in spans}
    assert prices["spn_trc_a_1"] == 0.0075
    # Unknown is not silently free: the key is absent, exactly as the reference
    # reports it (a null and an absent field both mean "we do not know").
    assert "costUsd" not in next(span for span in spans if span["id"] == "spn_unknown")


def test_unknown_job_kind_is_refused(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post("/v1/jobs", json={"kind": "nope"}, headers=auth)
    assert response.status_code == 400


def test_claim_leases_and_recovers_an_abandoned_job(
    client: TestClient, auth: dict[str, str]
) -> None:
    client.post("/v1/ingest", json={"traces": [trace("trc_a")]}, headers=auth)
    enqueued = client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "trc_a"}}, headers=auth
    )
    assert enqueued.status_code == 202

    with session_scope() as session:
        leased = queue.claim(session, worker_id="worker-a")
        assert len(leased) == 1
        job = leased[0]
        assert job.status == "running"
        assert job.locked_by == "worker-a"
        # Simulate a worker that died: the lease is now expired.
        job.locked_at = now() - timedelta(seconds=600)
        job_id = job.id

    with session_scope() as session:
        recovered = queue.claim(session, worker_id="worker-b")
        assert [job.id for job in recovered] == [job_id]
        assert recovered[0].locked_by == "worker-b"


def test_failures_are_retried_then_buried(client: TestClient, auth: dict[str, str]) -> None:
    # Written straight to the queue: the API now refuses a job whose target it
    # cannot resolve inside the caller's organisation, and this test is about the
    # queue's retry-then-bury path, which must still work for a handler that
    # fails for any reason.
    with session_scope() as session:
        queue.enqueue(session, kind="trace.reprice", payload={}, org_id=None)

    for attempt in range(1, 6):
        with session_scope() as session:
            jobs = queue.claim(session, worker_id="worker-a")
            if not jobs:
                job = session.scalars(select(Job)).one()
                job.run_at = now()
                session.flush()
                jobs = queue.claim(session, worker_id="worker-a")
            assert len(jobs) == 1
            queue.fail(session, jobs[0], "RuntimeError: boom")
        with session_scope() as session:
            job = session.scalars(select(Job)).one()
            if attempt < 5:
                assert job.status == "queued", attempt
                job.run_at = now()
            else:
                assert job.status == "failed"
                assert "boom" in (job.last_error or "")


def test_jobs_are_scoped_to_the_org(client: TestClient, auth: dict[str, str]) -> None:
    """A tenant sees its own jobs, and cannot aim one at another tenant.

    The previous version of this test only asserted that the enqueuing tenant
    saw its own job - it passed while the worker happily rewrote a foreign
    trace's cost from a job enqueued by a different organisation.
    """
    client.post("/v1/ingest", json={"traces": [trace("trc_mine")]}, headers=auth)
    response = client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "trc_mine"}}, headers=auth
    )
    assert response.status_code == 202

    listing = client.get("/v1/jobs", headers=auth).json()["items"]
    assert len(listing) == 1
    assert listing[0]["kind"] == "trace.reprice"
    assert listing[0]["status"] == "queued"

    # A second organisation, with its own project and key.
    with session_scope() as session:
        outsider = bootstrap(session, org_slug="other", project_slug="other-project")
    other = {"authorization": f"Bearer {outsider['api_key']}"}

    forged = client.post(
        "/v1/jobs",
        json={"kind": "trace.reprice", "payload": {"traceId": "trc_mine"}},
        headers=other,
    )
    assert forged.status_code == 404, forged.text
    assert client.get("/v1/jobs", headers=other).json()["items"] == []

    recost = client.post(
        "/v1/jobs",
        json={"kind": "project.recost", "payload": {"projectId": "parity"}},
        headers=other,
    )
    assert recost.status_code == 404, recost.text


def test_worker_refuses_a_forged_cross_tenant_job(client: TestClient, auth: dict[str, str]) -> None:
    """Defence in depth: the handler re-resolves the target, not just the API."""
    payload = trace("trc_victim")
    payload["spans"][0]["costUsd"] = 999
    client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)

    with session_scope() as session:
        outsider = bootstrap(session, org_slug="attacker", project_slug="attacker-project")
        # A job written by something other than this API: operator, old build, bug.
        job = queue.enqueue(
            session,
            kind="trace.reprice",
            payload={"traceId": "trc_victim"},
            org_id=outsider["org_id"],
        )
        job_id = job.id

    assert worker.run_once(worker_id="test-worker") == 1
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed", "a scope violation must not be retried"
        assert "another organisation" in (job.last_error or "")

    cost = client.get("/v1/traces/trc_victim", headers=auth).json()["trace"]["spans"][0]
    assert cost["costUsd"] == 999, "the worker must not touch another tenant's span"
