"""Payload builders. One place to change a timestamp format or a span shape."""

from __future__ import annotations

from typing import Any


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
    start_time = start or f"2026-12-27T10:00:0{index}.000Z"
    return {
        "id": f"spn_{trace_id}_{index}",
        "traceId": trace_id,
        "name": name or f"step-{index}",
        "type": "llm" if model else "tool",
        "startTime": start_time,
        "endTime": f"2026-12-27T10:00:0{index + 1}.000Z",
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
    timestamp: str = "2026-12-27T10:00:00.000Z",
) -> dict[str, Any]:
    return {
        "id": trace_id,
        "projectId": "parity",
        "name": name,
        "timestamp": timestamp,
        "tags": tags or [],
        "sessionId": "ses_1",
        "userId": "usr_1",
        "spans": [span(trace_id, index, model=model) for index in range(1, spans + 1)],
    }


def error_trace(trace_id: str) -> dict[str, Any]:
    payload = trace(trace_id, name="broken", timestamp="2026-12-27T10:01:00.000Z")
    payload["spans"][0]["status"] = "error"
    payload["spans"][0]["error"] = {"type": "ValueError", "message": "boom"}
    return payload
