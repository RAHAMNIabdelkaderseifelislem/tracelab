"""Derived values that the API contract exposes.

``to_trace_list_item`` and ``stats`` are ports of the reference implementation
in ``apps/api/src/store.ts`` (the in-memory store is documented there as "the
reference implementation every other backend must match"). Keeping the formulas
literally identical is the whole point of the parity fixture, so this module is
deliberately boring: no caching, no rounding of its own beyond the reference's.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from tracelab_core.cost import round_half_up, sum_cost


def _parse_ms(value: str | None) -> float:
    """Milliseconds since epoch, or NaN-style sentinel when unparseable."""
    if not value:
        return math.nan
    from tracelab_core.clock import parse_iso

    try:
        parsed: datetime = parse_iso(value)
    except ValueError:
        return math.nan
    return parsed.timestamp() * 1000


def to_trace_list_item(trace: dict[str, Any]) -> dict[str, Any]:
    """Derive the list-row summary for a trace."""
    spans: list[dict[str, Any]] = trace.get("spans") or []
    starts = [
        ms for ms in (_parse_ms(span.get("startTime")) for span in spans) if not math.isnan(ms)
    ]
    ends = [
        ms
        for ms in (_parse_ms(span.get("endTime") or span.get("startTime")) for span in spans)
        if not math.isnan(ms)
    ]
    started_at = _parse_ms(trace.get("timestamp"))
    if not math.isnan(started_at):
        first = min([started_at, *starts]) if starts else started_at
    else:
        first = min(starts) if starts else math.nan
    last = max(ends) if ends else first
    duration_ms = max(0, round(last - first)) if spans and not math.isnan(first) else 0

    total_tokens = 0
    for span in spans:
        usage = span.get("usage") or {}
        total = usage.get("total")
        if total is None:
            total = (usage.get("input") or 0) + (usage.get("output") or 0)
        total_tokens += int(total)

    models: list[str] = []
    for span in spans:
        model = span.get("model")
        if isinstance(model, str) and model and model not in models:
            models.append(model)

    has_error = any(span.get("status") == "error" for span in spans) or bool(
        (trace.get("metadata") or {}).get("error")
    )

    return {
        "id": trace["id"],
        "projectId": trace["projectId"],
        "name": trace["name"],
        "timestamp": trace["timestamp"],
        "sessionId": trace.get("sessionId"),
        "userId": trace.get("userId"),
        "tags": trace.get("tags") or [],
        "spanCount": len(spans),
        "durationMs": duration_ms,
        "totalCostUsd": sum_cost(spans),
        "totalTokens": total_tokens,
        "status": "error" if has_error else "ok",
        "models": models,
    }


def percentile(sorted_values: list[int], p: float) -> int:
    """Linear-interpolated percentile, rounded half-up like ``Math.round``."""
    if not sorted_values:
        return 0
    rank = (min(100.0, max(0.0, p)) / 100.0) * (len(sorted_values) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    lo = float(sorted_values[lower])
    hi = float(sorted_values[upper])
    # math.floor already returns an int; no cast needed.
    return math.floor(lo + (hi - lo) * (rank - lower) + 0.5)


def project_stats(
    *,
    project_id: str,
    window_hours: int,
    traces: list[dict[str, Any]],
    scores: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate statistics over a window, matching the reference formulas.

    ``traces`` are full trace documents (with spans) inside the window; ``scores``
    are the project's scores inside the window.
    """
    items = [to_trace_list_item(trace) for trace in traces]
    latencies = sorted(item["durationMs"] for item in items)

    model_counts: dict[str, dict[str, Any]] = {}
    for trace in traces:
        for span in trace.get("spans") or []:
            model = span.get("model")
            if not model:
                continue
            entry = model_counts.setdefault(model, {"count": 0, "costUsd": 0.0})
            entry["count"] += 1
            entry["costUsd"] += float(span.get("costUsd") or 0)

    score_buckets: dict[str, list[float]] = {}
    for score in scores:
        score_buckets.setdefault(score["name"], []).append(float(score["value"]))

    error_trace_count = sum(1 for item in items if item["status"] == "error")
    models: list[dict[str, Any]] = [
        {"model": model, "count": int(entry["count"]), "costUsd": float(entry["costUsd"])}
        for model, entry in model_counts.items()
    ]
    models.sort(key=lambda row: -int(row["count"]))
    score_rows: list[dict[str, Any]] = [
        {"name": name, "count": len(values), "avg": sum(values) / len(values)}
        for name, values in score_buckets.items()
    ]
    score_rows.sort(key=lambda row: -int(row["count"]))

    return {
        "projectId": project_id,
        "windowHours": window_hours,
        "traceCount": len(items),
        "spanCount": sum(item["spanCount"] for item in items),
        "errorTraceCount": error_trace_count,
        "errorRate": 0 if not items else error_trace_count / len(items),
        "totalCostUsd": round_half_up(sum(item["totalCostUsd"] for item in items), 8),
        "totalTokens": sum(item["totalTokens"] for item in items),
        "p50LatencyMs": percentile(latencies, 50),
        "p95LatencyMs": percentile(latencies, 95),
        "models": models,
        "scores": score_rows,
    }
