"""Derived values (`toTraceListItem`, percentiles, stats) versus the reference."""

from __future__ import annotations

from tracelab_server.core.shaping import percentile, project_stats, to_trace_list_item

TRACE = {
    "id": "trc_1",
    "projectId": "parity",
    "name": "chat",
    "timestamp": "2026-12-27T10:00:00.000Z",
    "tags": ["prod"],
    "metadata": None,
    "spans": [
        {
            "id": "spn_1",
            "startTime": "2026-12-27T10:00:00.000Z",
            "endTime": "2026-12-27T10:00:01.000Z",
            "status": "ok",
            "model": "gpt-4o",
            "usage": {"input": 100, "output": 50},
            "costUsd": 0.001,
        },
        {
            "id": "spn_2",
            "startTime": "2026-12-27T10:00:01.000Z",
            "endTime": "2026-12-27T10:00:02.500Z",
            "status": "error",
            "model": "gpt-4o",
            "usage": {"input": 10, "output": 5},
            "costUsd": 0.0005,
        },
        {
            "id": "spn_3",
            "startTime": "2026-12-27T10:00:00.500Z",
            "endTime": None,
            "status": "unset",
            "model": None,
            "usage": None,
            "costUsd": None,
        },
    ],
}


def test_list_item_derives_the_same_fields() -> None:
    item = to_trace_list_item(TRACE)
    assert item["spanCount"] == 3
    assert item["durationMs"] == 2500
    assert item["totalCostUsd"] == 0.0015
    assert item["totalTokens"] == 165
    assert item["status"] == "error"
    assert item["models"] == ["gpt-4o"]


def test_trace_level_error_metadata_flips_status() -> None:
    trace = {**TRACE, "spans": [], "metadata": {"error": "boom"}}
    item = to_trace_list_item(trace)
    assert item["status"] == "error"
    assert item["durationMs"] == 0


def test_percentiles_interpolate_and_round_like_javascript() -> None:
    assert percentile([], 50) == 0
    assert percentile([10], 95) == 10
    assert percentile([10, 20], 50) == 15
    assert percentile([0, 100], 95) == 95
    assert percentile([1, 2, 3, 4], 50) == 3  # 2.5 rounds half-up, not to even


def test_stats_aggregate_matches_the_reference_formulas() -> None:
    result = project_stats(
        project_id="parity",
        window_hours=24,
        traces=[TRACE],
        scores=[
            {"name": "helpfulness", "value": 0.5},
            {"name": "helpfulness", "value": 1.0},
        ],
    )
    assert result["traceCount"] == 1
    assert result["spanCount"] == 3
    assert result["errorTraceCount"] == 1
    assert result["errorRate"] == 1.0
    assert result["totalCostUsd"] == 0.0015
    assert result["totalTokens"] == 165
    assert result["p50LatencyMs"] == 2500
    assert result["models"] == [{"model": "gpt-4o", "count": 2, "costUsd": 0.0015}]
    assert result["scores"] == [{"name": "helpfulness", "count": 2, "avg": 0.75}]
