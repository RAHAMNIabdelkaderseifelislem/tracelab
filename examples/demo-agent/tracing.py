"""A dependency-free tracer for the demo agent.

What this file is for
--------------------
The demo agent is a black box to TraceLab unless it says what it did, and "says
what it did" means emitting spans. This is the smallest honest implementation of
that: stdlib only, no OpenTelemetry SDK, one class, one POST per request. It exists
so the example proves the Loop — the API accepts *our* spans and joins them to the
case — without asking a reader to install anything.

The three rules it follows are the three the product depends on:

1. **Continue the caller's trace.** The incoming ``traceparent`` header names the
   trace TraceLab opened for this test case. Reusing it is the whole join; minting
   our own id would produce a beautiful span tree attached to nothing.
2. **Name the component.** Every span carries ``tracelab.component.id``, which is
   what the architecture graph compares against the declared components.
3. **Emit OTLP/JSON, not a private shape.** The payload below is what any OTel
   exporter would send, so the endpoint that accepts this accepts them too.

Set ``TRACELAB_OTLP_URL`` (default: nothing — tracing is off) and
``TRACELAB_API_KEY``. A demo run without them behaves exactly as before: no spans,
``L0``, a working run. That is the release's first acceptance criterion, and this
file is careful not to break it.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from secrets import token_hex
from typing import Any, ClassVar

DEFAULT_SERVICE_NAME = "demo-agent"

#: Long enough to outlast a busy server: a span batch posted while a run is writing
#: can wait a few seconds for the database, and giving up sooner loses the evidence
#: that the whole feature exists to collect.
DEFAULT_TIMEOUT_SECONDS = 10.0

#: The codes OTLP tells an exporter to retry. Everything else is a report-and-drop:
#: a bad key retried forever is a load problem, not resilience.
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
RETRYABLE_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.25
MAX_BACKOFF_SECONDS = 5.0


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """``traceparent`` -> (trace_id, parent_span_id), or None when absent/invalid.

    Deliberately lenient about what it refuses and strict about what it accepts:
    version ``00`` only, 32/16 hex characters, no all-zero ids.
    """
    if not value:
        return None
    parts = value.strip().lower().split("-")
    if len(parts) != 4 or parts[0] != "00":
        return None
    trace_id, parent_id = parts[1], parts[2]
    if len(trace_id) != 32 or len(parent_id) != 16:
        return None
    if set(trace_id) == {"0"} or set(parent_id) == {"0"}:
        return None
    try:
        int(trace_id, 16)
        int(parent_id, 16)
    except ValueError:
        return None
    return trace_id, parent_id


@dataclass
class Span:
    name: str
    kind: str
    component_id: str
    span_id: str
    parent_id: str | None
    start_ns: int
    end_ns: int
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"
    message: str | None = None

    def to_otlp(self, trace_id: str) -> dict[str, Any]:
        attributes = [
            {"key": "tracelab.kind", "value": {"stringValue": self.kind}},
            {"key": "tracelab.component.id", "value": {"stringValue": self.component_id}},
        ]
        for key, value in self.attributes.items():
            attributes.append({"key": key, "value": _any_value(value)})
        span: dict[str, Any] = {
            "traceId": trace_id,
            "spanId": self.span_id,
            "name": self.name,
            "kind": 1,  # SPAN_KIND_INTERNAL
            "startTimeUnixNano": str(self.start_ns),
            "endTimeUnixNano": str(self.end_ns),
            "attributes": attributes,
            "status": {"code": 2 if self.status == "error" else 1},
        }
        if self.parent_id:
            span["parentSpanId"] = self.parent_id
        if self.message:
            span["status"]["message"] = self.message
        return span


def _any_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, dict)):
        return {"stringValue": json.dumps(value, sort_keys=True)}
    return {"stringValue": "" if value is None else str(value)}


class Tracer:
    """Collects spans for one request, then posts them as one OTLP batch."""

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        api_key: str | None = None,
        service_name: str = DEFAULT_SERVICE_NAME,
        traceparent: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        parsed = parse_traceparent(traceparent)
        self.parent_trace_id = parsed[0] if parsed else None
        self.parent_span_id = parsed[1] if parsed else None
        # A request without an upstream traceparent still gets a trace: the demo is
        # runnable on its own, and a span tree with a fresh root is better than none.
        self.trace_id = self.parent_trace_id or token_hex(16)
        self.endpoint = endpoint if endpoint is not None else os.environ.get("TRACELAB_OTLP_URL")
        self.api_key = api_key if api_key is not None else os.environ.get("TRACELAB_API_KEY")
        self.service_name = service_name
        self.timeout = timeout
        self.spans: list[Span] = []
        self._stack: list[str] = [self.parent_span_id] if self.parent_span_id else []
        self.send_errors: list[str] = []

    @classmethod
    def for_request(cls, traceparent: str | None, **kwargs: Any) -> Tracer:
        return cls(traceparent=traceparent, **kwargs)

    @contextmanager
    def span(self, name: str, *, kind: str, component: str, **attributes: Any) -> Iterator[Span]:
        span = Span(
            name=name,
            kind=kind,
            component_id=component,
            span_id=token_hex(8),
            parent_id=self._stack[-1] if self._stack else None,
            start_ns=time.time_ns(),
            end_ns=time.time_ns(),
            attributes=attributes,
        )
        self._stack.append(span.span_id)
        self.spans.append(span)
        try:
            yield span
        except Exception as exc:  # the demo records the failure and re-raises
            span.status = "error"
            span.message = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            span.end_ns = time.time_ns()
            self._stack.pop()

    def payload(self) -> dict[str, Any]:
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": self.service_name}},
                            # A hint for anyone reading the raw payload; the API takes
                            # the project from the key, never from the payload.
                            {"key": "tracelab.project", "value": {"stringValue": "demo"}},
                        ]
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "demo-agent.tracing", "version": "0.4.0"},
                            "spans": [span.to_otlp(self.trace_id) for span in self.spans],
                        }
                    ],
                }
            ]
        }

    def flush(self) -> bool:
        """Post the batch, retrying what OTLP says is worth retrying.

        A tracing failure must never fail the request that produced it: the demo
        still answers, and ``send_errors`` says what went wrong, which is the same
        rule the SDK follows (instrumentation never raises into the host).

        The retry policy is OTLP's, not an invention: ``429`` and the ``5xx`` codes
        an exporter is told to retry are retried with backoff (and ``Retry-After``
        honoured when the server sends one), while ``400``/``401``/``415`` are
        reported and dropped. Retrying a bad key forever turns a misconfiguration
        into a load problem, and the point of a small sender is that it behaves
        like the exporter it stands in for.
        """
        if not self.spans or not self.endpoint:
            return False
        body = json.dumps(self.payload()).encode()
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        for attempt in range(1, RETRYABLE_ATTEMPTS + 1):
            request = urllib.request.Request(
                self.endpoint, data=body, headers=headers, method="POST"
            )
            delay = RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    if response.status < 300:
                        return True
                    self.send_errors.append(f"HTTP {response.status} from {self.endpoint}")
                    return False
            except urllib.error.HTTPError as exc:
                if exc.code not in RETRYABLE_STATUS:
                    self.send_errors.append(f"HTTP {exc.code} from {self.endpoint}")
                    return False
                if attempt == RETRYABLE_ATTEMPTS:
                    self.send_errors.append(f"HTTP {exc.code} from {self.endpoint}")
                    return False
                retry_after = _retry_after_seconds(exc.headers.get("retry-after"))
                time.sleep(
                    min(retry_after if retry_after is not None else delay, MAX_BACKOFF_SECONDS)
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt == RETRYABLE_ATTEMPTS:
                    self.send_errors.append(f"{type(exc).__name__}: {exc}")
                    return False
                time.sleep(delay)
        return False


def _retry_after_seconds(value: str | None) -> float | None:
    """``Retry-After`` in its numeric form; the HTTP-date form is ignored."""
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        return None


class NullTracer:
    """A tracer that does nothing, so callers never branch on "is tracing on".

    The demo has to behave identically with and without tracing — that is the
    release's first acceptance criterion — and the cheapest way to guarantee that is
    to have one code path with a no-op implementation rather than an ``if tracer:``
    around every span.
    """

    trace_id: str | None = None
    spans: ClassVar[list[Span]] = []
    send_errors: ClassVar[list[str]] = []

    @contextmanager
    def span(self, name: str, *, kind: str, component: str, **attributes: Any) -> Iterator[None]:
        del name, kind, component, attributes
        yield None

    def flush(self) -> bool:
        return False

    def payload(self) -> dict[str, Any]:
        return {}
