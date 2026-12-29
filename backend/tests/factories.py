"""Payload builders. One place to change a timestamp format or a span shape.

Timestamps are relative to *now*, not to a fixed date. They used to be pinned to
2026-12-27T10:00Z, which made every window test a time bomb: the statistics
endpoint looks back 24 hours, so the suite started failing at 10:00 the next day
with no code change. A test that depends on what time it is run is not a test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from tracelab_core.clock import to_iso

#: Hour-aligned so a run cannot straddle a boundary mid-test; one hour back so
#: "recent" is unambiguous whatever the timezone of the reader.
_BASE: datetime = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


def at_offset(offset_seconds: float) -> str:
    """An ISO timestamp ``offset_seconds`` after the shared base."""
    return to_iso(_BASE + timedelta(seconds=offset_seconds))


_at = at_offset


def span(
    trace_id: str,
    index: int = 1,
    *,
    name: str | None = None,
    status: str = "ok",
    model: str = "gpt-4o",
    start: str | None = None,
    duration_ms: int = 1000,
    cost: float | None = 0.001,
) -> dict[str, Any]:
    start_time = start or _at(index)
    return {
        "id": f"spn_{trace_id}_{index}",
        "traceId": trace_id,
        "name": name or f"step-{index}",
        "type": "llm" if model else "tool",
        "startTime": start_time,
        "endTime": _at(index + 1),
        "durationMs": duration_ms,
        "status": status,
        "model": model,
        "provider": "openai" if model else None,
        "usage": {"input": 1000, "output": 500} if model else None,
        "costUsd": cost,
    }


def trace(
    trace_id: str,
    *,
    name: str = "chat",
    spans: int = 1,
    tags: list[str] | None = None,
    model: str = "gpt-4o",
    timestamp: str = "",
) -> dict[str, Any]:
    return {
        "id": trace_id,
        "projectId": "parity",
        "name": name,
        "timestamp": timestamp or _at(0),
        "tags": tags or [],
        "sessionId": "ses_1",
        "userId": "usr_1",
        "spans": [span(trace_id, index, model=model) for index in range(1, spans + 1)],
    }


def error_trace(trace_id: str) -> dict[str, Any]:
    payload = trace(trace_id, name="broken", timestamp=_at(60))
    payload["spans"][0]["status"] = "error"
    payload["spans"][0]["error"] = {"type": "ValueError", "message": "boom"}
    return payload
