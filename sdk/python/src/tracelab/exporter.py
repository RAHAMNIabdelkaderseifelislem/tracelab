"""Exporters.

The SDK's contract with the host application is: **never raise, never block the
request path**. An exporter therefore has three jobs — batch, retry once, and
swallow failure with a log line. Losing telemetry is bad; taking down someone's
production traffic because the observability backend is down is worse.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Protocol, Self

logger = logging.getLogger("tracelab")

#: How many flushes a score may wait for the trace it measures. Three is enough
#: for the "score in a `finally:` block" pattern, which is the case this exists
#: for; after that the trace is treated as lost and the scores go out anyway.
_PENDING_TRACE_FLUSHES = 3


class Transport(Protocol):
    """Sends one JSON payload to a path. Tests inject their own."""

    def __call__(self, path: str, payload: dict[str, Any]) -> None: ...


class HttpTransport:
    """Minimal HTTP transport: standard library only, no dependency budget."""

    def __init__(self, endpoint: str, api_key: str | None, timeout: float = 5.0) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def __call__(self, path: str, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.endpoint}{path}",
            data=body,
            method="POST",
            headers={
                "content-type": "application/json",
                "user-agent": "tracelab-python/0.2.0",
                **({"authorization": f"Bearer {self.api_key}"} if self.api_key else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            response.read()


class Exporter:
    """Batching exporter with a background flush thread."""

    def __init__(
        self,
        transport: Transport,
        *,
        max_batch_size: int = 50,
        flush_interval: float = 2.0,
        enabled: bool = True,
    ) -> None:
        self._transport = transport
        self._max_batch_size = max(1, max_batch_size)
        self._flush_interval = max(0.1, flush_interval)
        self._enabled = enabled
        self._lock = threading.Lock()
        self._traces: list[dict[str, Any]] = []
        self._scores: list[dict[str, Any]] = []
        # Trace ids this process has queued but the server has not accepted yet.
        # A score for such a trace must wait: the server answers 404 for a trace
        # it has never seen, and the SDK's contract is to swallow that - so the
        # score would be lost, not retried.
        self._pending_traces: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.dropped = 0
        self.sent = 0

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if not self._enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="tracelab-exporter", daemon=True)
        self._thread.start()

    def stop(self, *, flush: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if flush:
            self.flush()

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def _run(self) -> None:
        while not self._stop.wait(self._flush_interval):
            self.flush()

    # -- producer side -----------------------------------------------------
    def enqueue_trace(self, trace: dict[str, Any]) -> None:
        if not self._enabled:
            return
        with self._lock:
            self._traces.append(trace)
            self._pending_traces[str(trace.get("id", ""))] = 0
            ready = len(self._traces) >= self._max_batch_size
        self.start()
        if ready:
            self.flush()

    def enqueue_score(self, score: dict[str, Any], *, waiting_on: str | None = None) -> None:
        """Queue a score. ``waiting_on`` names a trace still open in this process."""
        if not self._enabled:
            return
        with self._lock:
            if waiting_on:
                # -1: open, not yet enqueued. It must not decay, because the
                # trace can legitimately stay open for many flush intervals.
                self._pending_traces.setdefault(waiting_on, -1)
            self._scores.append(score)
            ready = len(self._scores) >= self._max_batch_size
        self.start()
        if ready:
            self.flush()

    # -- consumer side -----------------------------------------------------
    def flush(self) -> None:
        with self._lock:
            traces, scores = self._traces, self._scores
            self._traces, self._scores = [], []
        sent_ok = True
        if traces:
            sent_ok = self._send("/v1/ingest", {"traces": traces}, count=len(traces))
            if sent_ok:
                with self._lock:
                    for trace in traces:
                        self._pending_traces.pop(str(trace.get("id", "")), None)

        # A score may be produced while its trace is still open (the example
        # scores in a `finally:` block): hold it back rather than let the server
        # answer 404 and the SDK drop it. `_pending_traces` also decays, so a
        # trace that will never be accepted cannot pin its scores forever.
        held: list[dict[str, Any]] = []
        with self._lock:
            waiting = [s for s in scores if str(s.get("traceId")) in self._pending_traces]
            ready = [s for s in scores if str(s.get("traceId")) not in self._pending_traces]
            for trace_id in list(self._pending_traces):
                if self._pending_traces[trace_id] < 0:
                    continue  # still open in this process; age means nothing
                self._pending_traces[trace_id] += 1
                if self._pending_traces[trace_id] > _PENDING_TRACE_FLUSHES:
                    self._pending_traces.pop(trace_id)
            held = [s for s in waiting if str(s.get("traceId")) in self._pending_traces]
            ready.extend(s for s in waiting if str(s.get("traceId")) not in self._pending_traces)

        if ready:
            self._send("/v1/scores", {"scores": ready}, count=len(ready))
        if held:
            with self._lock:
                # Front of the queue: these are older than anything enqueued
                # from here on, and a later flush must send them first.
                self._scores[:0] = held

    def _send(self, path: str, payload: dict[str, Any], *, count: int) -> bool:
        """Send one payload, retrying once. Returns whether it was accepted."""
        for attempt in (1, 2):
            try:
                self._transport(path, payload)
                self.sent += count
                return True
            except (urllib.error.URLError, OSError, TimeoutError) as exc:  # network-shaped
                if attempt == 2:
                    self.dropped += count
                    logger.warning("tracelab: dropped %d event(s) after retry: %s", count, exc)
            except Exception as exc:  # noqa: BLE001 - a broken transport must not surface
                self.dropped += count
                logger.warning("tracelab: dropping %d event(s), transport failed: %s", count, exc)
                return False
            time.sleep(0.1)
        return False


class InMemoryTransport:
    """Transport for tests and notebooks: records payloads instead of sending."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, path: str, payload: dict[str, Any]) -> None:
        self.calls.append((path, payload))

    @property
    def traces(self) -> list[dict[str, Any]]:
        return [
            trace for path, body in self.calls if path == "/v1/ingest" for trace in body["traces"]
        ]

    @property
    def scores(self) -> list[dict[str, Any]]:
        return [
            score for path, body in self.calls if path == "/v1/scores" for score in body["scores"]
        ]
