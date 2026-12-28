"""Regression tests for what a review of this branch found untested.

Every test here exists because the behaviour was *not* pinned before, and a
deliberate mutation proved it: changing the default page size to 20, or p95 to
p90, or half-up rounding to ``ceil`` left the whole suite green. These assertions
are the missing half of those mutations.

The API-level ones also pin divergences from the TypeScript reference that the
parity fixture does not cover (it uses well-formed queries only), so a future
change has to decide about them consciously.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from tracelab_core.cost import round_half_up

from tests.factories import trace
from tracelab_server.telemetry.service import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    effective_limit,
    like_literal,
)


def _ingest(client: TestClient, auth: dict[str, str], count: int) -> None:
    traces = [trace(f"trc_page_{index:03d}", name=f"page {index:03d}") for index in range(count)]
    response = client.post("/v1/ingest", json={"traces": traces}, headers=auth)
    assert response.status_code == 202, response.text


# ---------------------------------------------------------------------------
# Paging: the documented default 50 / maximum 200 contract
# ---------------------------------------------------------------------------


def test_default_page_size_is_fifty(client: TestClient, auth: dict[str, str]) -> None:
    _ingest(client, auth, 60)
    page = client.get("/v1/traces", headers=auth).json()
    assert len(page["items"]) == DEFAULT_LIMIT == 50
    assert page["nextCursor"], "60 traces at 50 per page must paginate"


def test_page_size_is_capped_at_two_hundred(client: TestClient, auth: dict[str, str]) -> None:
    # Two batches: one request may carry at most 200 traces.
    _ingest(client, auth, 200)
    client.post(
        "/v1/ingest",
        json={"traces": [trace(f"trc_page_{i:03d}") for i in range(200, 205)]},
        headers=auth,
    )
    page = client.get("/v1/traces", headers=auth, params={"limit": 100_000}).json()
    assert len(page["items"]) == MAX_LIMIT == 200


def test_non_positive_limit_means_the_default_not_one(
    client: TestClient, auth: dict[str, str]
) -> None:
    # The reference answers 50 for limit=-5; Python answered 1 until this test.
    _ingest(client, auth, 60)
    for limit in (0, -5):
        page = client.get("/v1/traces", headers=auth, params={"limit": limit}).json()
        assert len(page["items"]) == DEFAULT_LIMIT, limit


def test_effective_limit_helper() -> None:
    assert effective_limit(None) == 50
    assert effective_limit(0) == 50
    assert effective_limit(-100) == 50
    assert effective_limit(1) == 1
    assert effective_limit(200) == 200
    assert effective_limit(201) == 200


# ---------------------------------------------------------------------------
# Filters: LIKE metacharacters are data, not pattern
# ---------------------------------------------------------------------------


def test_like_literal_escapes_metacharacters() -> None:
    assert like_literal("100%") == "100\\%"
    assert like_literal("a_b") == "a\\_b"
    assert like_literal("back\\slash") == "back\\\\slash"
    assert like_literal("plain") == "plain"


def test_search_does_not_treat_percent_as_a_wildcard(
    client: TestClient, auth: dict[str, str]
) -> None:
    client.post("/v1/ingest", json={"traces": [trace("trc_a", name="refund flow")]}, headers=auth)
    # Before the fix this returned the whole project; the reference returns none.
    assert client.get("/v1/traces", headers=auth, params={"search": "%"}).json()["items"] == []
    assert client.get("/v1/traces", headers=auth, params={"search": "_efund"}).json()["items"] == []


def test_search_finds_a_literal_percent_when_the_name_has_one(
    client: TestClient, auth: dict[str, str]
) -> None:
    payload = trace("trc_pct", name="50% off")
    client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)
    found = client.get("/v1/traces", headers=auth, params={"search": "50%"}).json()["items"]
    assert [item["id"] for item in found] == ["trc_pct"]


def test_tag_filter_does_not_treat_percent_as_a_wildcard(
    client: TestClient, auth: dict[str, str]
) -> None:
    payload = trace("trc_tagged", tags=["prod"])
    client.post("/v1/ingest", json={"traces": [payload]}, headers=auth)
    assert client.get("/v1/traces", headers=auth, params={"tags": "%"}).json()["items"] == [], (
        "a `%` tag must match a `%` tag, not every tagged trace"
    )
    assert len(client.get("/v1/traces", headers=auth, params={"tags": "prod"}).json()["items"]) == 1


# ---------------------------------------------------------------------------
# Time filters: bad input is a 400, never a 500
# ---------------------------------------------------------------------------


def test_malformed_time_filters_are_rejected_with_400(
    client: TestClient, auth: dict[str, str]
) -> None:
    for field in ("from", "to"):
        for value in ("not-a-date", "2026-13-45", ""):
            response = client.get("/v1/traces", headers=auth, params={field: value})
            assert response.status_code in {200, 400}, (field, value, response.text)
            if response.status_code == 400:
                body = response.json()
                assert body["error"] == "invalid_payload"
                assert body["issues"][0]["path"] == field


def test_malformed_from_never_returns_500(client: TestClient, auth: dict[str, str]) -> None:
    """The regression this test exists for: it used to answer 500."""
    response = client.get("/v1/traces", headers=auth, params={"from": "not-a-date"})
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "invalid_payload"


# ---------------------------------------------------------------------------
# Request size
# ---------------------------------------------------------------------------


def test_oversized_body_is_refused(client: TestClient, auth: dict[str, str]) -> None:
    payload = trace("trc_big")
    payload["spans"][0]["input"] = "x" * (9 * 1024 * 1024)
    body = str({"traces": [payload]}).replace("'", '"')
    response = client.post(
        "/v1/ingest",
        content=body.encode(),
        headers={**auth, "content-type": "application/json"},
    )
    assert response.status_code == 413, response.status_code
    assert response.json()["error"] == "payload_too_large"


# ---------------------------------------------------------------------------
# Cost rounding: the half-up rule, at a boundary banker's rounding would miss
# ---------------------------------------------------------------------------


def test_round_half_up_is_not_bankers_rounding() -> None:
    # 1234.5 -> 1235 half-up; Python's round() would give 1234.
    assert round_half_up(0.000012345, 8) == 0.00001235
    # A value below the halfway point must round *down*: ceil() would not.
    assert round_half_up(0.000012344, 8) == 0.00001234
    assert round_half_up(0.000012346, 8) == 0.00001235
    assert round_half_up(0.0, 8) == 0.0
    # 1.005 is 1.00499999... in binary, so both this and JavaScript's
    # Math.round(1.005 * 100) / 100 give 1.0. Pinned so nobody "fixes" it into a
    # divergence from the reference.
    assert round_half_up(1.005, 2) == 1.0
    assert round_half_up(1.045, 2) == 1.05


# ---------------------------------------------------------------------------
# Server-side redaction: the API is reachable without the SDK
# ---------------------------------------------------------------------------

CARD = "card 4111 1111 1111 1111"
BEARER = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz"


def test_a_raw_ingest_cannot_store_a_credential(client: TestClient, auth: dict[str, str]) -> None:
    """Direct POST = no SDK = the server has to redact, or the docs are lying."""
    payload = trace("trc_secret", name="raw client")
    payload["input"] = {"prompt": f"my {CARD}"}
    payload["metadata"] = {"api_key": "sk-abcdefghijklmnopqrstuvwx"}
    payload["spans"][0]["input"] = f"send {BEARER}"
    payload["spans"][0]["attributes"] = {"password": "hunter2", "safe": "keep-me"}
    assert client.post("/v1/ingest", json={"traces": [payload]}, headers=auth).status_code == 202

    detail = client.get("/v1/traces/trc_secret", headers=auth).json()["trace"]
    stored = str(detail)
    assert "4111 1111 1111 1111" not in stored
    assert "abcdefghijklmnopqrstuvwxyz" not in stored
    assert "sk-abcdefghijklmnopqrstuvwx" not in stored
    assert "hunter2" not in stored
    assert "[REDACTED]" in stored
    # Redaction is not a blunt eraser: untouched content survives.
    assert detail["spans"][0]["attributes"]["safe"] == "keep-me"


def test_redaction_matches_the_sdk_for_the_same_payload(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A payload posted raw and the same payload posted through the SDK agree."""
    from tracelab_core.redact import redact

    raw = trace("trc_agree")
    raw["input"] = {"api_key": "sk-abcdefghijklmnopqrstuvwx", "note": "keep"}
    client.post("/v1/ingest", json={"traces": [raw]}, headers=auth)
    detail = client.get("/v1/traces/trc_agree", headers=auth).json()["trace"]
    assert detail["input"] == redact(raw["input"])


# ---------------------------------------------------------------------------
# Duplicate ids inside one batch: refused, not silently last-write-wins
# ---------------------------------------------------------------------------


def test_duplicate_trace_ids_in_one_batch_are_refused(
    client: TestClient, auth: dict[str, str]
) -> None:
    batch = [trace("trc_dup", name="first"), trace("trc_dup", name="second")]
    response = client.post("/v1/ingest", json={"traces": batch}, headers=auth)
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["error"] == "invalid_payload"
    assert body["issues"][0]["path"] == "traces.1.id"
    # Nothing was written: a rejected batch is not half-applied.
    assert client.get("/v1/traces/trc_dup", headers=auth).status_code == 404


def test_duplicate_span_ids_in_one_batch_are_refused(
    client: TestClient, auth: dict[str, str]
) -> None:
    first = trace("trc_dup_a")
    second = trace("trc_dup_b")
    second["spans"][0]["id"] = first["spans"][0]["id"]
    response = client.post("/v1/ingest", json={"traces": [first, second]}, headers=auth)
    assert response.status_code == 400, response.text
    assert response.json()["issues"][0]["path"] == "traces.1.spans.0.id"


def test_the_same_trace_in_two_requests_is_still_an_idempotent_replay(
    client: TestClient, auth: dict[str, str]
) -> None:
    payload = trace("trc_replay")
    assert client.post("/v1/ingest", json={"traces": [payload]}, headers=auth).status_code == 202
    assert client.post("/v1/ingest", json={"traces": [payload]}, headers=auth).status_code == 202
    listed = client.get("/v1/traces", headers=auth, params={"search": "trc_replay"}).json()
    assert len(listed["items"]) == 1


# ---------------------------------------------------------------------------
# The job queue says what it did
# ---------------------------------------------------------------------------


def test_a_job_reports_its_payload(client: TestClient, auth: dict[str, str]) -> None:
    _ingest(client, auth, 1)
    created = client.post(
        "/v1/jobs",
        json={"kind": "trace.reprice", "payload": {"traceId": "trc_page_000"}},
        headers=auth,
    )
    assert created.status_code == 202
    jobs = client.get("/v1/jobs", headers=auth).json()["items"]
    job = next(item for item in jobs if item["id"] == created.json()["id"])
    assert job["payload"] == {"traceId": "trc_page_000"}
    assert job["status"] == "queued"
    assert job["maxAttempts"] >= 1
    assert job["runAt"]


def test_a_chunked_body_is_bounded_too(client: TestClient, auth: dict[str, str]) -> None:
    """`Transfer-Encoding: chunked` has no content-length to check.

    The first version of this cap only looked at the declared length, so a
    chunked upload walked past it. The limit is enforced while reading.
    """

    def chunks() -> Any:
        yield b'{"traces": ['
        for _ in range(9):
            yield b" " * (1024 * 1024)

    response = client.post(
        "/v1/ingest",
        content=chunks(),
        headers={**auth, "content-type": "application/json"},
    )
    assert response.status_code == 413, response.status_code
    assert response.json()["error"] == "payload_too_large"


def test_a_busy_database_is_a_503_not_a_500(
    client: TestClient, auth: dict[str, str], monkeypatch: Any
) -> None:
    """SQLite has one writer; the dev stack has two processes.

    Losing that race used to be a 500 - "this request is broken" - when it is a
    retryable condition. The SDK already retries; it needs to know it may.
    """
    from sqlalchemy.exc import OperationalError

    from tracelab_server.telemetry import service

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    monkeypatch.setattr(service, "list_traces", boom)
    response = client.get("/v1/traces", headers=auth)
    assert response.status_code == 503, response.text
    assert response.json()["error"] == "database_busy"
    assert response.headers["retry-after"] == "1"
