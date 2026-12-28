"""SDK behaviour: nesting, redaction, batching and the never-raise contract."""

from __future__ import annotations

import threading
from typing import Any

import pytest

import tracelab
from tracelab.exporter import Exporter, InMemoryTransport


@pytest.fixture
def sdk() -> Any:
    transport = InMemoryTransport()
    client = tracelab.init(
        api_key="tl_test",
        project="parity",
        exporter=Exporter(transport, flush_interval=0.05, max_batch_size=3),
    )
    yield client, transport
    client.shutdown()


def test_trace_and_spans_are_nested_by_contextvars(sdk: Any) -> None:
    client, transport = sdk
    with tracelab.trace("checkout"), tracelab.generation("plan", model="gpt-4o") as generation:
        generation.set_usage(input=1000, output=500)
        with tracelab.span("tool", type="tool"):
            pass
    client.flush()

    trace = transport.traces[0]
    spans = {span["name"]: span for span in trace["spans"]}
    assert spans["plan"]["level"] == 0
    assert spans["tool"]["level"] == 1
    assert spans["tool"]["parentId"] == spans["plan"]["id"]
    assert spans["plan"]["costUsd"] == 0.0075


def test_secrets_are_redacted_before_export(sdk: Any) -> None:
    client, transport = sdk
    with tracelab.trace("checkout") as trace:
        trace.set_input({"api_key": "sk-super-secret", "note": "Bearer abcdefghijklmnop"})
        trace.set_metadata(password="hunter2")
    client.flush()

    exported = transport.traces[0]
    assert exported["input"] == {"api_key": "[REDACTED]", "note": "Bearer [REDACTED]"}
    assert exported["metadata"] == {"password": "[REDACTED]"}


def test_unknown_model_reports_no_cost(sdk: Any) -> None:
    client, transport = sdk
    with tracelab.trace("t"), tracelab.generation("g", model="not-a-model") as generation:
        generation.set_usage(input=10, output=10)
    client.flush()
    assert "costUsd" not in transport.traces[0]["spans"][0]


def test_scores_use_the_open_trace_and_the_open_span(sdk: Any) -> None:
    client, transport = sdk
    with tracelab.trace("t"), tracelab.generation("g", model="gpt-4o") as generation:
        tracelab.score("grounded", 1)
        span_id = generation.id
    client.flush()

    assert len(transport.scores) == 1
    assert transport.scores[0]["spanId"] == span_id
    assert transport.scores[0]["value"] == 1


def test_an_exception_is_recorded_and_still_propagates(sdk: Any) -> None:
    client, transport = sdk
    with pytest.raises(RuntimeError), tracelab.trace("t"), tracelab.span("boom"):
        raise RuntimeError("kaboom")
    client.flush()

    trace = transport.traces[0]
    assert trace["metadata"]["error"] == "kaboom"
    assert trace["spans"][0]["status"] == "error"
    assert trace["spans"][0]["error"]["type"] == "RuntimeError"


def test_a_broken_transport_never_raises(sdk: Any) -> None:
    def explode(_path: str, _payload: dict[str, Any]) -> None:
        raise RuntimeError("network down")

    client = tracelab.init(
        api_key="tl_test", project="parity", exporter=Exporter(explode, flush_interval=0.05)
    )
    with tracelab.trace("t"):
        pass
    client.flush()
    client.shutdown()
    assert client.exporter.dropped == 1


def test_spans_outside_a_trace_are_harmless(sdk: Any) -> None:
    _client, transport = sdk
    with tracelab.span("orphan") as span:
        span.set_output("ignored")
    tracelab.score("orphan-score", 1)
    tracelab.flush()
    assert transport.calls == []


def test_batching_flushes_when_the_batch_fills(sdk: Any) -> None:
    client, transport = sdk
    for index in range(3):
        with tracelab.trace(f"t{index}"):
            pass
    client.flush()
    assert len(transport.traces) == 3


def test_a_thread_inherits_the_context_when_handed_one(sdk: Any) -> None:
    client, _ = sdk
    captured: dict[str, str] = {}

    def work() -> None:
        with tracelab.span("worker") as span:
            captured["trace"] = span.trace_id
            captured["parent"] = span.parent_id or ""

    with tracelab.trace("t") as trace, tracelab.span("root") as root:
        ctx = tracelab.copy_context()
        thread = threading.Thread(target=ctx.run, args=(work,))
        thread.start()
        thread.join()
        root_id = root.id

    client.flush()
    assert captured["trace"] == trace.id
    assert captured["parent"] == root_id
