"""Expose the demo agent as a target TraceLab can call.

    python serve.py                 # http://127.0.0.1:8099
    python serve.py --fault hallucinate
    python serve.py --port 0        # ask the OS, prints the port it got

Endpoints:

    POST /run      {"input": "..."} → {output, toolCalls, usage, costUsd, steps}
    GET  /health                      → {"ok": true, "fault": "none"}
    GET  /faults                      → the fault list and the active one
    POST /faults   {"fault": "slow"}  → switch it while a run is in flight

Transport faults are injected here rather than in ``agents.run`` because that is
where they live in a real system: the agent code is fine and the wire is not.

Stdlib only, on purpose: ``python serve.py`` must work in a fresh clone with no
install step, since that is the first minute of the ten.
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agents import DEFAULT_FAULT, FAULTS, run, to_wire
from tracing import NullTracer, Tracer

#: Set from the command line, mutated by POST /faults. Guarded because a run is
#: served by a thread per request.
_STATE: dict[str, Any] = {"fault": DEFAULT_FAULT, "requests": 0}
_LOCK = threading.Lock()


def _next_request_number() -> int:
    with _LOCK:
        _STATE["requests"] = int(_STATE["requests"]) + 1
        return int(_STATE["requests"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return {}

    def log_message(self, *_args: Any) -> None:
        # Quiet by default: the demo prints its own narration, and a wall of
        # access logs makes the interesting lines impossible to find.
        return

    # -- routes -----------------------------------------------------------
    def do_GET(self) -> None:
        if self.path.startswith("/health"):
            # Tracing is optional, so the demo says which mode it is in rather than
            # leaving a user to guess why no spans arrived.
            self._send(
                200,
                {
                    "ok": True,
                    "fault": _STATE["fault"],
                    "tracing": {
                        "enabled": bool(os.environ.get("TRACELAB_OTLP_URL")),
                        "endpoint": os.environ.get("TRACELAB_OTLP_URL"),
                    },
                },
            )
            return
        if self.path.startswith("/faults"):
            self._send(
                200,
                {
                    "active": _STATE["fault"],
                    "faults": [
                        {"name": fault.name, "layer": fault.layer, "summary": fault.summary}
                        for fault in FAULTS.values()
                    ],
                },
            )
            return
        self._send(404, {"error": "not_found", "path": self.path})

    def do_POST(self) -> None:
        if self.path.startswith("/faults"):
            payload = self._read_json()
            fault = payload.get("fault")
            if fault not in FAULTS:
                self._send(
                    400,
                    {"error": "unknown_fault", "message": f"try one of {sorted(FAULTS)}"},
                )
                return
            with _LOCK:
                _STATE["fault"] = fault
            self._send(200, {"active": fault})
            return
        if not self.path.startswith("/run"):
            self._send(404, {"error": "not_found", "path": self.path})
            return

        payload = self._read_json()
        question = payload.get("input") or payload.get("query") or ""
        # The traceparent TraceLab sent names the test case. Continuing it is the
        # entire join: without it these spans would describe a tree attached to
        # nothing, and the case would stay L0 however instrumented the agent is.
        tracer = (
            Tracer.for_request(self.headers.get("traceparent"))
            if os.environ.get("TRACELAB_OTLP_URL")
            else NullTracer()
        )
        with _LOCK:
            fault = str(_STATE["fault"])
        number = _next_request_number()

        # Transport faults, in the order a real outage tends to produce them.
        if fault == "auth":
            self._send(401, {"error": "unauthorized", "message": "the demo agent wants a key"})
            return
        if fault == "rate_limit":
            body = json.dumps(
                {"error": "rate_limited", "message": "too many requests; retry in a minute"}
            ).encode()
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.send_header("retry-after", "60")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if fault == "flaky" and number % 2 == 0:
            self._send(500, {"error": "server_error", "message": "every second request fails"})
            return
        if fault == "bad_json":
            body = b"<html>this is not the JSON you are looking for</html>"
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if fault == "timeout":
            # Longer than the target's timeout, so the client gives up first and
            # the case is recorded as `timeout` rather than as a slow success.
            time.sleep(30)
            self._send(504, {"error": "timeout"})
            return

        started = time.perf_counter()
        reply = run(str(question), fault=fault, tracer=tracer)
        if fault == "slow":
            time.sleep(0.6)
        wire = to_wire(reply)
        if fault == "empty_response":
            # A well-formed 200 whose mapped output is empty: the contract reads,
            # the success looks successful, and there is nothing in it.
            wire["output"] = {"text": ""}
        wire["latencyMs"] = round((time.perf_counter() - started) * 1000, 1)
        self._send(200, wire)
        # After the reply, on purpose: an exporter that delays the answer would be
        # measuring itself, not the agent, and TraceLab's level is derived on read —
        # spans that land a moment late still belong to the case.
        if tracer.flush() is False and tracer.send_errors:
            print(f"tracing: {tracer.send_errors[-1]}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--fault", default=DEFAULT_FAULT, choices=sorted(FAULTS))
    parser.add_argument(
        "--once",
        metavar="QUESTION",
        help="answer one question on stdout and exit, without serving",
    )
    args = parser.parse_args()

    if args.once:
        print(json.dumps(to_wire(run(args.once, fault=args.fault)), indent=2))
        return 0

    _STATE["fault"] = args.fault
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    host, port = server.server_address[:2]
    # flush: this line is how a caller (a test, a script, a human in a pipe) learns
    # the port, and Python buffers stdout when it is not a terminal.
    print(f"demo-agent listening on http://{host}:{port} (fault: {args.fault})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
