#!/usr/bin/env python3
"""Recorded gate proof (v0.7.0): a seeded regression blocks CI, the fix unblocks it.

Boots a throwaway Tracelab server (SQLite) and the demo agent, then:

1. clean run -> promoted to baseline ``mainline``
2. clean candidate -> ``tracelab gate`` exits 0 (control passes)
3. ``hallucinate`` candidate -> gate exits 1 (seeded regression blocks)
4. fault removed -> candidate -> gate exits 0 (unblocked after the fix)

Everything crosses real HTTP, including the gate subprocess. Reports land
in ``out/`` next to this script. Run with the backend venv:

    cd examples/gate-regression
    ../../backend/.venv/bin/python run_demo.py

The ``tracelab`` console script is invoked as ``python -m
tracelab_server.cli gate`` so the demo works from a source checkout
without reinstalling; installed deployments run the identical command
as ``tracelab gate``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKEND = REPO / "backend"
DEMO_DIR = REPO / "examples" / "demo-agent"
OUT_DIR = HERE / "out"

API_KEY = "tl_gate_demo_key"
METRICS = ["status.ok", "output.exact", "facts.covered", "latency.budget"]


def _bin(name: str) -> str:
    candidate = BACKEND / ".venv" / "bin" / name
    if candidate.exists():
        return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise SystemExit(f"cannot find {name}; run from the backend venv")
    return found


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Sink:
    """Captures the demo's OTLP batches so they can be replayed into the
    server's real ingest path (the same trick the test suites use)."""

    def __init__(self) -> None:
        self.records: list[tuple[bytes, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length)
                outer.records.append((body, self.headers.get("content-type", "application/json")))
                self.send_response(200)
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> Sink:
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()

    def trace_ids_of(self, body: bytes) -> set[str]:
        try:
            doc = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return set()
        return {
            span["traceId"]
            for resource in doc.get("resourceSpans", [])
            for scope in resource.get("scopeSpans", [])
            for span in scope.get("spans", [])
        }


def _start_demo(sink_port: int) -> tuple[subprocess.Popen[str], str]:
    env = {
        **os.environ,
        "TRACELAB_OTLP_URL": f"http://127.0.0.1:{sink_port}/v1/ingest/otlp/v1/traces",
        "TRACELAB_API_KEY": "tl_not_a_real_key",
    }
    process = subprocess.Popen(
        [sys.executable, "serve.py", "--port", "0"],
        cwd=str(DEMO_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    assert process.stdout is not None
    line = process.stdout.readline()
    match = re.search(r"http://[^:]+:(\d+)", line)
    if match is None:
        process.terminate()
        raise SystemExit(f"demo agent did not announce a port: {line!r}")
    return process, f"http://127.0.0.1:{match.group(1)}"


def _start_server(db_path: Path, port: int) -> subprocess.Popen[str]:
    env = {
        **os.environ,
        "TRACELAB_DATABASE_URL": f"sqlite+pysqlite:///{db_path}",
        "TRACELAB_BOOTSTRAP_API_KEY": API_KEY,
        "TRACELAB_ALLOW_PRIVATE_TARGETS": "1",
        "TRACELAB_HOST": "127.0.0.1",
        "TRACELAB_PORT": str(port),
    }
    for args in (["upgrade"], ["ensure"]):
        result = subprocess.run(
            [_bin("tracelab-db"), *args],
            cwd=str(BACKEND),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            detail = f"{result.stdout}{result.stderr}"
            raise SystemExit(f"tracelab-db {' '.join(args)} failed:\n{detail}")
        print(result.stdout.strip())
    log_path = db_path.parent / "server.log"
    process = subprocess.Popen(
        [_bin("tracelab-api")],
        cwd=str(BACKEND),
        env=env,
        stdout=log_path.open("w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        text=True,
    )
    process._gate_demo_log = log_path  # type: ignore[attr-defined]
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=2).status_code == 200:
                return process
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    process.terminate()
    raise SystemExit("tracelab server did not become healthy")


def _wait_run(client: httpx.Client, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        body = client.get(f"/v1/runs/{run_id}").json()
        if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
            return body
        time.sleep(0.1)
    raise SystemExit(f"run {run_id} did not finish")


def _replay_spans(client: httpx.Client, sink: Sink, run_id: str) -> None:
    cases = client.get(f"/v1/runs/{run_id}/cases").json()["items"]
    case_trace_ids = {case["traceId"] for case in cases if case.get("traceId")}
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if case_trace_ids <= set().union(*(sink.trace_ids_of(b) for b, _ in sink.records)):
            break
        time.sleep(0.1)
    for body, content_type in sink.records:
        if sink.trace_ids_of(body) & case_trace_ids:
            response = client.post(
                "/v1/ingest/otlp/v1/traces",
                content=body,
                headers={"content-type": content_type},
            )
            assert response.status_code == 200, response.text


def main() -> int:
    OUT_DIR.mkdir(exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="tracelab-gate-demo-"))
    expectations: list[bool] = []

    def banner(title: str) -> None:
        print(f"\n=== {title} ===")

    with Sink() as sink:
        demo_process, demo_url = _start_demo(sink.port)
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        server_process = None
        try:
            print(f"demo agent : {demo_url}")
            print(f"tracelab   : {base_url} (sqlite throwaway at {workdir})")
            server_process = _start_server(workdir / "gate-demo.db", port)
            client = httpx.Client(
                base_url=base_url,
                headers={"Authorization": f"Bearer {API_KEY}"},
                timeout=30.0,
            )

            banner("setup: dataset + target from the demo agent example")
            dataset = client.post(
                "/v1/datasets",
                json={
                    "name": "demo-golden",
                    "format": "jsonl",
                    "content": (DEMO_DIR / "golden.jsonl").read_text(encoding="utf-8"),
                },
            )
            assert dataset.status_code == 201, dataset.text
            dataset_version_id = dataset.json()["version"]["id"]
            print(f"dataset version {dataset_version_id} ({dataset.json()['itemCount']} items)")

            target = client.post(
                "/v1/targets",
                json={
                    "name": "demo-agent",
                    "environment": "sandbox",
                    "connectorKind": "http_json",
                    "config": {
                        "url": f"{demo_url}/run",
                        "method": "POST",
                        "body": {"input": "{{input}}"},
                        "response": {
                            "outputPath": "$.output",
                            "textPath": "$.output.text",
                            "toolCallsPath": "$.toolCalls",
                            "usagePath": "$.usage",
                            "costPath": "$.costUsd",
                            "stepsPath": "$.steps",
                            "contextPath": "$.context",
                        },
                    },
                    "declaredComponents": [
                        {
                            "id": "router",
                            "name": "Router",
                            "kind": "agent",
                            "description": "classifies the question",
                        },
                        {
                            "id": "retriever",
                            "name": "Retriever",
                            "kind": "retriever",
                            "description": "reads policy docs",
                        },
                        {
                            "id": "order-agent",
                            "name": "Order agent",
                            "kind": "agent",
                            "description": "calls lookup_order",
                        },
                        {
                            "id": "writer",
                            "name": "Writer",
                            "kind": "agent",
                            "description": "composes the answer",
                        },
                    ],
                    "declaredEdges": [
                        {"from": "router", "to": "retriever", "relation": "retrieves"},
                        {"from": "router", "to": "order-agent", "relation": "delegates"},
                        {"from": "retriever", "to": "writer", "relation": "supplies"},
                        {"from": "order-agent", "to": "writer", "relation": "supplies"},
                    ],
                },
            )
            assert target.status_code == 201, target.text
            target_id = target.json()["id"]
            probe = client.post(f"/v1/targets/{target_id}/probe", json={})
            assert probe.json()["ok"] is True, probe.text
            target_version_id = client.get(f"/v1/targets/{target_id}").json()["versions"][-1]["id"]
            print(f"target version {target_version_id} (probe ok)")

            def run_with_fault(fault: str) -> str:
                switched = httpx.post(f"{demo_url}/faults", json={"fault": fault}, timeout=5)
                assert switched.is_success, switched.text
                sink.records.clear()
                created = client.post(
                    "/v1/runs",
                    json={
                        "datasetVersionId": dataset_version_id,
                        "targetVersionId": target_version_id,
                        "metrics": METRICS,
                        "metricParams": {"latency.budget": {"maxMs": 400}},
                        "concurrency": 1,
                        "retries": 0,
                    },
                )
                assert created.status_code == 202, created.text
                run_id = str(created.json()["id"])
                _wait_run(client, run_id)
                _replay_spans(client, sink, run_id)
                return run_id

            def gate(candidate_id: str, label: str, expected: int) -> None:
                banner(f"gate: {label} (expecting exit {expected})")
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "tracelab_server.cli",
                        "gate",
                        "--run",
                        candidate_id,
                        "--baseline",
                        "mainline",
                        "--base-url",
                        base_url,
                        "--api-key",
                        API_KEY,
                        "--json-out",
                        str(OUT_DIR / f"{label}.json"),
                        "--html-out",
                        str(OUT_DIR / f"{label}.html"),
                    ],
                    cwd=str(BACKEND),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                print(result.stdout, end="")
                if result.stderr:
                    print(result.stderr, end="", file=sys.stderr)
                print(f"exit code: {result.returncode}")
                ok = result.returncode == expected
                expectations.append(ok)
                print(f"{'OK  ' if ok else 'MISS'} expectation met: {label}")

            banner("step 1: clean run becomes the baseline")
            baseline_id = run_with_fault("none")
            promoted = client.post("/v1/baselines", json={"name": "mainline", "runId": baseline_id})
            assert promoted.status_code == 201, promoted.text
            print(f"baseline 'mainline' -> {baseline_id}")

            banner("step 2: control candidate (no fault)")
            control_id = run_with_fault("none")
            gate(control_id, "control", 0)

            banner("step 3: seeded regression candidate (hallucinate fault)")
            regressed_id = run_with_fault("hallucinate")
            gate(regressed_id, "regression", 1)

            banner("step 4: fault removed (the fix), candidate again")
            fixed_id = run_with_fault("none")
            gate(fixed_id, "fixed", 0)
        finally:
            demo_process.terminate()
            if server_process is not None:
                server_process.terminate()
                try:
                    server_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server_process.kill()
                succeeded = len(expectations) == 3 and all(expectations)
                log_path = getattr(server_process, "_gate_demo_log", None)
                if not succeeded and log_path is not None and log_path.exists():
                    tail = log_path.read_text(encoding="utf-8").splitlines()[-30:]
                    print("\n--- tracelab server log (tail) ---\n" + "\n".join(tail))

    banner("summary")
    if all(expectations) and len(expectations) == 3:
        print("all expectations met: control 0, regression 1, fixed 0")
        return 0
    print(f"expectations missed: {expectations}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
