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
    client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "trc_a"}}, headers=auth
    )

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
    client.post("/v1/jobs", json={"kind": "trace.reprice", "payload": {}}, headers=auth)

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
    client.post(
        "/v1/jobs", json={"kind": "trace.reprice", "payload": {"traceId": "x"}}, headers=auth
    )
    listing = client.get("/v1/jobs", headers=auth).json()["items"]
    assert len(listing) == 1
    assert listing[0]["kind"] == "trace.reprice"
    assert listing[0]["status"] == "queued"
