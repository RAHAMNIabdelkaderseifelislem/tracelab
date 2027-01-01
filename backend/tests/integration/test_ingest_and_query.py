"""The tracing loop, end to end, on both engines."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.factories import at_offset, error_trace, trace


def ingest(client: TestClient, auth: dict[str, str], *traces: dict[str, Any]) -> Any:
    response = client.post("/v1/ingest", json={"traces": list(traces)}, headers=auth)
    assert response.status_code == 202, response.text
    return response.json()


def test_ingest_is_idempotent(client: TestClient, auth: dict[str, str]) -> None:
    payload = trace("trc_a", name="chat", spans=2)
    assert ingest(client, auth, payload) == {"accepted": 1}
    assert ingest(client, auth, payload) == {"accepted": 1}

    listing = client.get("/v1/traces", headers=auth).json()
    assert len(listing["items"]) == 1
    assert listing["items"][0]["spanCount"] == 2


def test_late_spans_extend_an_existing_trace(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a", spans=1))
    base = trace("trc_a", spans=1)
    late = {
        **base,
        "spans": [
            dict(
                base["spans"][0],
                id="spn_late",
                name="late",
                startTime=at_offset(5),
                endTime=at_offset(6),
            )
        ],
    }
    ingest(client, auth, late)

    detail = client.get("/v1/traces/trc_a", headers=auth).json()["trace"]
    assert [span["id"] for span in detail["spans"]] == ["spn_trc_a_1", "spn_late"]


def test_list_rows_carry_the_derived_summary(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a", name="chat", spans=2, model="gpt-4o"))
    ingest(client, auth, error_trace("trc_b"))

    items = client.get("/v1/traces", headers=auth).json()["items"]
    assert [item["id"] for item in items] == ["trc_b", "trc_a"]  # newest first
    normal = next(item for item in items if item["id"] == "trc_a")
    assert normal["status"] == "ok"
    assert normal["spanCount"] == 2
    assert normal["models"] == ["gpt-4o"]
    assert normal["projectId"] == "parity"
    assert normal["durationMs"] == 3_000
    assert normal["totalTokens"] == 3_000


def test_filters_search_status_and_tags(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a", name="checkout flow", tags=["prod"]))
    ingest(client, auth, error_trace("trc_b"))
    ingest(client, auth, trace("trc_c", name="refund", tags=["prod", "beta"]))

    assert [
        i["id"] for i in client.get("/v1/traces?search=checkout", headers=auth).json()["items"]
    ] == ["trc_a"]
    assert [
        i["id"] for i in client.get("/v1/traces?status=error", headers=auth).json()["items"]
    ] == ["trc_b"]
    assert [i["id"] for i in client.get("/v1/traces?tags=prod", headers=auth).json()["items"]] == [
        "trc_a",
        "trc_c",
    ]
    assert [
        i["id"] for i in client.get("/v1/traces?tags=prod,beta", headers=auth).json()["items"]
    ] == ["trc_c"]
    # A `from` bound after every ingested trace (derived from the same
    # clock as the fixtures, so this cannot become a time bomb again).
    assert client.get(f"/v1/traces?from={at_offset(10_000)}", headers=auth).json()["items"] == []


def test_cursor_pagination_walks_every_trace_once(client: TestClient, auth: dict[str, str]) -> None:
    for index in range(5):
        ingest(client, auth, trace(f"trc_{index}", timestamp=at_offset(index)))

    seen: list[str] = []
    cursor = None
    for _ in range(5):
        params = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/v1/traces", params=params, headers=auth).json()
        seen.extend(item["id"] for item in page["items"])
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert seen == ["trc_4", "trc_3", "trc_2", "trc_1", "trc_0"]


def test_malformed_cursor_is_a_400(client: TestClient, auth: dict[str, str]) -> None:
    response = client.get("/v1/traces?cursor=%21%21", headers=auth)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_payload"


def test_trace_detail_and_missing_trace(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a"))
    body = client.get("/v1/traces/trc_a", headers=auth).json()
    assert body["trace"]["id"] == "trc_a"
    assert body["scores"] == []

    missing = client.get("/v1/traces/trc_missing", headers=auth)
    assert missing.status_code == 404
    assert missing.json() == {"error": "not_found", "message": "No trace trc_missing"}


def test_scores_are_idempotent_and_clamped(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a"))
    body = {"scores": [{"traceId": "trc_a", "name": "helpfulness", "value": 0.9}]}
    assert client.post("/v1/scores", json=body, headers=auth).status_code == 202
    assert client.post("/v1/scores", json=body, headers=auth).status_code == 202

    scores = client.get("/v1/traces/trc_a/scores", headers=auth).json()["items"]
    assert len(scores) == 1
    assert scores[0]["value"] == 0.9
    assert scores[0]["dataType"] == "numeric"
    assert scores[0]["source"] == "api"

    boolean = {"scores": [{"traceId": "trc_a", "name": "passed", "value": True}]}
    assert client.post("/v1/scores", json=boolean, headers=auth).status_code == 202
    passed = client.get("/v1/traces/trc_a/scores", headers=auth).json()["items"][-1]
    assert passed["value"] == 1.0
    assert passed["dataType"] == "boolean"


def test_score_for_a_missing_trace_is_a_404(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post(
        "/v1/scores",
        json={"scores": [{"traceId": "trc_nope", "name": "x", "value": 1}]},
        headers=auth,
    )
    assert response.status_code == 404


def test_stats_match_the_reference_formulas(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_a", spans=2, model="gpt-4o"))
    ingest(client, auth, error_trace("trc_b"))
    client.post(
        "/v1/scores",
        json={"scores": [{"traceId": "trc_a", "name": "helpfulness", "value": 0.5}]},
        headers=auth,
    )
    stats = client.get("/v1/stats", params={"windowHours": 24}, headers=auth).json()

    assert stats["projectId"] == "parity"
    assert stats["windowHours"] == 24
    assert stats["traceCount"] == 2
    assert stats["spanCount"] == 3
    assert stats["errorTraceCount"] == 1
    assert stats["errorRate"] == 0.5
    assert stats["totalTokens"] == 4_500
    # Added after a review mutation showed p50/p95 and total cost were not
    # asserted anywhere: switching p95 to p90 kept the suite green.
    # Durations here are 3000 ms (trc_a) and 1000 ms (trc_b): linear
    # interpolation gives 2000 and 2900, which is what the reference computes.
    assert stats["p50LatencyMs"] == 2_000
    assert stats["p95LatencyMs"] == 2_900
    assert stats["totalCostUsd"] == 0.003
    assert stats["models"] == [{"model": "gpt-4o", "count": 3, "costUsd": 0.003}]
    assert stats["scores"] == [{"name": "helpfulness", "count": 1, "avg": 0.5}]


def test_window_excludes_old_traces(client: TestClient, auth: dict[str, str]) -> None:
    ingest(client, auth, trace("trc_old", timestamp="2020-01-01T00:00:00.000Z"))
    stats = client.get("/v1/stats", headers=auth).json()
    assert stats["traceCount"] == 0
    assert stats["p50LatencyMs"] == 0
