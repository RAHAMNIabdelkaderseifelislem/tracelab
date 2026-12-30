"""The LangGraph example as an HTTP target TraceLab can call.

Same contract as the demo agent (``POST /run`` with ``{"input": ...}`` in,
the connector shape out), so the target registration in the README is the
same modulo the URL and the declared components. The difference is only in
how spans are produced: here a real OpenTelemetry SDK with the OTLP/HTTP
exporter, protobuf on the wire, flushed after every reply.

    pip install -r requirements.txt
    python serve.py --port 8795

With ``TRACELAB_OTLP_URL`` and ``TRACELAB_API_KEY`` set, each answer is
accompanied by the span tree in ``agent.py``. Without them the answers are
identical and the run is L0 — tracing stays optional instrumentation, never a
precondition for the target to work.

``--once`` answers one question on stdout (still flushing spans), which is
the quickest way to check the wiring by eye before registering anything.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agent import run, to_wire

TRACING_ENABLED = bool(os.environ.get("TRACELAB_OTLP_URL"))
_PROVIDER: Any = None


def _install_tracer_provider() -> Any:
    """The real SDK exporter, protobuf over HTTP — installed only when an
    endpoint is configured, so the untraced path creates no spans at all."""
    global _PROVIDER
    if _PROVIDER is not None or not TRACING_ENABLED:
        return _PROVIDER
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    headers = {}
    api_key = os.environ.get("TRACELAB_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    exporter = OTLPSpanExporter(
        endpoint=os.environ["TRACELAB_OTLP_URL"],
        headers=headers or None,
        timeout=10,
    )
    provider = TracerProvider(resource=Resource.create({"service.name": "langgraph-agent"}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _PROVIDER = provider
    return provider


def _flush() -> None:
    """Spans are evidence about a finished answer, so they go out after the
    reply, not before it: an exporter delay must never be part of the latency
    a run is scored on, and a lost flush would lose the whole case's graph."""
    if _PROVIDER is not None:
        _PROVIDER.force_flush(timeout_millis=10_000)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib name
        pass

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length") or 0)
        if length == 0:
            return {}
        try:
            parsed = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        if self.path.startswith("/health"):
            # Tracing is optional, so the example says which mode it is in
            # rather than leaving a user to guess why no spans arrived.
            self._send(
                200,
                {
                    "ok": True,
                    "tracing": {
                        "enabled": TRACING_ENABLED,
                        "endpoint": os.environ.get("TRACELAB_OTLP_URL"),
                        "format": "otlp/http-protobuf",
                    },
                },
            )
            return
        self._send(404, {"error": "not_found", "path": self.path})

    def do_POST(self) -> None:  # noqa: N802 - http.server's naming
        if not self.path.startswith("/run"):
            self._send(404, {"error": "not_found", "path": self.path})
            return
        payload = self._read_json()
        question = str(payload.get("input") or payload.get("query") or "")
        # The traceparent TraceLab sent names the test case. Continuing it is
        # the entire join: without it these spans would describe a tree
        # attached to nothing, and the case would stay L0 however
        # instrumented the graph is.
        started = time.perf_counter()
        reply = run(question, traceparent=self.headers.get("traceparent"))
        wire = to_wire(reply)
        wire["latencyMs"] = round((time.perf_counter() - started) * 1000, 1)
        self._send(200, wire)
        _flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8795)
    parser.add_argument("--once", metavar="QUESTION", help="answer one question and exit")
    args = parser.parse_args()

    _install_tracer_provider()

    if args.once:
        print(json.dumps(to_wire(run(args.once)), indent=2))
        _flush()
        return

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"langgraph-agent listening on http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover - interactive exit
        pass


if __name__ == "__main__":
    main()
