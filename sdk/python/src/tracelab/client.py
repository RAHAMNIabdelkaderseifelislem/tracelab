"""TraceLab Python SDK.

    import tracelab

    tracelab.init(api_key=..., project="prod")
    with tracelab.trace("checkout") as t:
        with tracelab.generation("plan", model="gpt-4o") as g:
            g.set_output("...")
            g.set_usage(input=1200, output=300)

Design rules, in priority order:

1. **Never break the host application.** Every public entry point is wrapped: an
   exception inside the SDK is logged and swallowed, and a context manager always
   exits cleanly.
2. **Never leak a secret.** Inputs, outputs and attributes are redacted in-process
   before they are queued, using the same policy as the server.
3. **Never lie about cost.** A generation with an unknown model reports no cost
   rather than zero.
4. **Be predictable.** Nesting is tracked with :mod:`contextvars`, so it works in
   threads and asyncio tasks without passing handles around.
"""

from __future__ import annotations

import contextvars
import functools
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

from tracelab_core.clock import now, to_iso
from tracelab_core.cost import compute_cost_usd
from tracelab_core.ids import new_id
from tracelab_core.redact import redact

from tracelab.exporter import Exporter, HttpTransport

logger = logging.getLogger("tracelab")

F = TypeVar("F", bound=Callable[..., Any])

_current_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar(
    "tracelab_current_span", default=None
)
_current_trace: contextvars.ContextVar[Trace | None] = contextvars.ContextVar(
    "tracelab_current_trace", default=None
)


@dataclass
class Span:
    """One unit of work inside a trace."""

    id: str
    trace_id: str
    name: str
    type: str
    start_time: float
    parent_id: str | None = None
    level: int = 0
    model: str | None = None
    provider: str | None = None
    input: Any = None
    output: Any = None
    usage: dict[str, int] | None = None
    cost_usd: float | None = None
    status: str = "unset"
    error: dict[str, Any] | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    end_time: float | None = None

    # -- setters: all swallowed on failure ---------------------------------
    def set_input(self, value: Any) -> None:
        _safe(lambda: setattr(self, "input", value))

    def set_output(self, value: Any) -> None:
        _safe(lambda: setattr(self, "output", value))

    def set_usage(
        self,
        *,
        input: int | None = None,
        output: int | None = None,
        cache_read: int | None = None,
        cache_write: int | None = None,
    ) -> None:
        def _apply() -> None:
            usage: dict[str, int] = {}
            if input is not None:
                usage["input"] = int(input)
            if output is not None:
                usage["output"] = int(output)
            if cache_read is not None:
                usage["cacheRead"] = int(cache_read)
            if cache_write is not None:
                usage["cacheWrite"] = int(cache_write)
            self.usage = usage

        _safe(_apply)

    def set_attribute(self, key: str, value: Any) -> None:
        _safe(lambda: self.attributes.__setitem__(key, value))

    def set_error(self, error: BaseException | str) -> None:
        def _apply() -> None:
            if isinstance(error, BaseException):
                self.error = {"type": type(error).__name__, "message": str(error)}
            else:
                self.error = {"message": str(error)}
            self.status = "error"

        _safe(_apply)

    def to_wire(self) -> dict[str, Any]:
        """Redact, compute cost, and shape into the API contract."""
        duration_ms = None
        end = self.end_time if self.end_time is not None else time.perf_counter()
        duration_ms = max(0, round((end - self.start_time) * 1000))
        cost = self.cost_usd
        if cost is None and (self.model or self.usage):
            cost = compute_cost_usd(self.model, self.usage)
        payload: dict[str, Any] = {
            "id": self.id,
            "traceId": self.trace_id,
            "parentId": self.parent_id,
            "name": self.name,
            "type": self.type,
            "startTime": to_iso(self._started_at),
            "endTime": to_iso(self._ended_at),
            "durationMs": duration_ms,
            "status": self.status,
            "level": self.level,
        }
        optional = {
            "model": self.model,
            "provider": self.provider,
            "input": redact(self.input) if self.input is not None else None,
            "output": redact(self.output) if self.output is not None else None,
            "usage": self.usage,
            "costUsd": cost,
            "attributes": redact(self.attributes) if self.attributes else None,
            "error": self.error,
        }
        payload.update({key: value for key, value in optional.items() if value is not None})
        return payload

    #: Wall-clock bounds, set by the context managers (perf_counter for duration).
    _started_at: Any = None
    _ended_at: Any = None


@dataclass
class Trace:
    """An end-to-end request through the application."""

    id: str
    name: str
    started_at: Any
    project_id: str
    session_id: str | None = None
    user_id: str | None = None
    input: Any = None
    output: Any = None
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    release: str | None = None
    environment: str | None = None
    spans: list[Span] = field(default_factory=list)
    error: str | None = None

    def set_input(self, value: Any) -> None:
        _safe(lambda: setattr(self, "input", value))

    def set_output(self, value: Any) -> None:
        _safe(lambda: setattr(self, "output", value))

    def set_tag(self, *tags: str) -> None:
        _safe(lambda: self.tags.extend(tag for tag in tags if tag not in self.tags))

    def set_metadata(self, **values: Any) -> None:
        _safe(lambda: self.metadata.update(values))

    def to_wire(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "projectId": self.project_id,
            "name": self.name,
            "timestamp": to_iso(self.started_at),
            "tags": list(self.tags),
            "spans": [span.to_wire() for span in self.spans],
        }
        optional = {
            "sessionId": self.session_id,
            "userId": self.user_id,
            "input": redact(self.input) if self.input is not None else None,
            "output": redact(self.output) if self.output is not None else None,
            "metadata": redact(self.metadata) if self.metadata else None,
            "release": self.release,
            "environment": self.environment,
        }
        payload.update({key: value for key, value in optional.items() if value is not None})
        return payload


def _safe(action: Callable[[], Any]) -> Any:
    """Run an SDK action; log and swallow anything it raises."""
    try:
        return action()
    except Exception:
        logger.debug("tracelab: swallowed an internal error", exc_info=True)
        return None


class Client:
    """Configuration and export plumbing. One per process in practice."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        endpoint: str | None = None,
        project: str | None = None,
        enabled: bool = True,
        exporter: Exporter | None = None,
        sample_rate: float = 1.0,
        max_batch_size: int = 50,
        flush_interval: float = 2.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("TRACELAB_API_KEY")
        self.endpoint = endpoint or os.environ.get("TRACELAB_ENDPOINT", "http://127.0.0.1:8000")
        self.project = project or os.environ.get("TRACELAB_PROJECT", "default")
        self.enabled = enabled
        self.sample_rate = min(1.0, max(0.0, sample_rate))
        self._exporter = exporter or Exporter(
            HttpTransport(self.endpoint, self.api_key),
            max_batch_size=max_batch_size,
            flush_interval=flush_interval,
            enabled=enabled,
        )

    @property
    def exporter(self) -> Exporter:
        return self._exporter

    def flush(self) -> None:
        _safe(self._exporter.flush)

    def shutdown(self) -> None:
        _safe(lambda: self._exporter.stop(flush=True))

    # -- traces and spans --------------------------------------------------
    @contextmanager
    def trace(
        self,
        name: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        input: Any = None,
        release: str | None = None,
        environment: str | None = None,
        trace_id: str | None = None,
    ) -> Iterator[Trace]:
        """Open a trace. Exceptions propagate to the caller *after* the trace is
        recorded with an error status — observability must not change control flow."""
        parent = _current_trace.get()
        if parent is not None:
            # Nested trace() calls join the open trace instead of starting a new
            # one; a request has exactly one trace.
            yield parent
            return

        if not self._sampled():
            yield Trace(id="", name=name, started_at=now(), project_id=self.project)
            return

        current = Trace(
            id=trace_id or new_id("trc"),
            name=name,
            started_at=now(),
            project_id=self.project,
            session_id=session_id,
            user_id=user_id,
            tags=list(tags or []),
            metadata=dict(metadata or {}),
            input=input,
            release=release or os.environ.get("GIT_SHA"),
            environment=environment or os.environ.get("TRACELAB_ENV"),
        )
        trace_token = _current_trace.set(current)
        span_token = _current_span.set(None)
        try:
            yield current
        except BaseException as exc:
            # Bind the text before the lambda: the `except` name is unbound once
            # the block exits, and `_safe` must not be the thing that fails.
            message = str(exc) or type(exc).__name__
            _safe(lambda: current.set_metadata(error=message))
            raise
        finally:
            _current_trace.reset(trace_token)
            _current_span.reset(span_token)
            _safe(lambda: self._exporter.enqueue_trace(current.to_wire()))

    @contextmanager
    def span(
        self,
        name: str,
        *,
        type: str = "span",
        input: Any = None,
        model: str | None = None,
        provider: str | None = None,
        attributes: dict[str, Any] | None = None,
        span_id: str | None = None,
    ) -> Iterator[Span]:
        """Open a span. Without an enclosing trace it degrades to a no-op span
        object, so a mis-instrumented call site cannot crash a request."""
        parent_trace = _current_trace.get()
        parent_span = _current_span.get()
        if parent_trace is None or not self._sampled():
            yield Span(id="", trace_id="", name=name, type=type, start_time=time.perf_counter())
            return

        span = Span(
            id=span_id or new_id("spn"),
            trace_id=parent_trace.id,
            name=name,
            type=type,
            start_time=time.perf_counter(),
            parent_id=parent_span.id if parent_span else None,
            level=(parent_span.level + 1) if parent_span else 0,
            model=model,
            provider=provider,
            input=input,
            attributes=dict(attributes or {}),
        )
        span._started_at = now()
        token = _current_span.set(span)
        try:
            yield span
        except BaseException as exc:
            # Bind the error before the lambda; `exc` dies with the block.
            error = exc
            _safe(lambda: span.set_error(error))
            raise  # the caller's exception, not ours: observation never swallows
        finally:
            span.end_time = time.perf_counter()
            span._ended_at = now()
            if span.status == "unset":
                span.status = "ok"
            _current_span.reset(token)
            _safe(lambda: parent_trace.spans.append(span))

    def generation(
        self,
        name: str = "generation",
        *,
        model: str | None = None,
        provider: str | None = None,
        input: Any = None,
        **kwargs: Any,
    ) -> Any:
        """A span that represents a model call: sets ``type='llm'`` for you."""
        return self.span(
            name,
            type="llm",
            model=model,
            provider=provider,
            input=input,
            **kwargs,
        )

    # -- scores ------------------------------------------------------------
    def score(
        self,
        name: str,
        value: float | bool,
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
        comment: str | None = None,
        source: str = "api",
        evaluator_id: str | None = None,
    ) -> None:
        """Attach a measurement. Uses the open trace when ``trace_id`` is omitted."""

        def _apply() -> None:
            if not self._sampled():
                return
            open_trace = _current_trace.get()
            resolved = trace_id or (open_trace.id if open_trace is not None else None)
            if not resolved:
                logger.debug("tracelab: score(%s) dropped, no open trace", name)
                return
            payload: dict[str, Any] = {
                "traceId": resolved,
                "name": name,
                "value": value,
                "source": source,
            }
            open_span = _current_span.get()
            if span_id or (open_span is not None and open_span.id):
                payload["spanId"] = span_id or (open_span.id if open_span is not None else "")
            if comment:
                payload["comment"] = comment
            if evaluator_id:
                payload["evaluatorId"] = evaluator_id
            # When the score rides on the open trace, that trace may not be
            # exported yet (it is enqueued on `with` exit). Say so, so the
            # exporter holds the score instead of letting the API answer 404.
            still_open = open_trace.id if trace_id is None and open_trace is not None else None
            self._exporter.enqueue_score(payload, waiting_on=still_open)

        _safe(_apply)

    def _sampled(self) -> bool:
        if not self.enabled:
            return False
        if self.sample_rate >= 1.0:
            return True
        return (hash(new_id("trc")) % 10_000) / 10_000 < self.sample_rate


_client: Client | None = None


def init(**kwargs: Any) -> Client:
    """Configure the process-wide client. Subsequent calls replace it."""
    global _client
    _client = Client(**kwargs)
    return _client


def get_client() -> Client:
    global _client
    if _client is None:
        _client = Client()
    return _client


def flush() -> None:
    get_client().flush()


def shutdown() -> None:
    get_client().shutdown()


# -- module-level conveniences (what the example and most users call) -------


@contextmanager
def trace(name: str, **kwargs: Any) -> Iterator[Trace]:
    with get_client().trace(name, **kwargs) as active:
        yield active


@contextmanager
def span(name: str, **kwargs: Any) -> Iterator[Span]:
    with get_client().span(name, **kwargs) as active:
        yield active


def generation(name: str = "generation", **kwargs: Any) -> Any:
    return get_client().generation(name, **kwargs)


def score(name: str, value: float | bool, **kwargs: Any) -> None:
    get_client().score(name, value, **kwargs)


def observe(name: str | None = None, **span_kwargs: Any) -> Callable[[F], F]:
    """Decorator form: ``@tracelab.observe()`` traces a function call."""

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with span(name or func.__name__, **span_kwargs):
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


def copy_context() -> contextvars.Context:
    """Snapshot the tracing context so a raw thread can continue it.

    ``contextvars`` are copied automatically into ``asyncio`` tasks but not into
    threads started by hand. Pass this to ``threading.Thread(target=ctx.run,
    args=(work,))`` to keep one trace across a worker pool::

        ctx = tracelab.copy_context()
        thread = threading.Thread(target=ctx.run, args=(handle,))
    """
    return contextvars.copy_context()


def current_trace() -> Trace | None:
    return _current_trace.get()


def current_span() -> Span | None:
    return _current_span.get()
