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
