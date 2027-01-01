#!/usr/bin/env python3
"""Fault-injection benchmark: one command reproduces the published numbers.

    cd backend && .venv/bin/python ../tools/benchmark/run_benchmark.py

For every demo fault (plus the clean control) this switches the demo
agent to the fault, runs the golden dataset through the real API, replays
the captured OTLP spans into ingestion, reads the per-case diagnosis and
scores it against the frozen corpus in ``corpus.py``. Writes
``v0.7.0-results.json`` (full records) and ``v0.7.0-results.md`` (the
published summary) to ``docs/benchmarks/``.

Model modes are measured only when a judge is configured:
``TRACELAB_BENCH_JUDGE='{"provider": ..., "model": ..., "apiKeyEnv": ...}'``
(a JudgeConfig wire object). Without it, model/both are recorded as
unavailable — never faked.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("TRACELAB_SECRET_KEY", base64.b64encode(b"\x05" * 32).decode())

import corpus  # noqa: E402
import freeze  # noqa: E402
import scoring  # noqa: E402

METRICS = [
    "status.ok",
    "output.exact",
    "facts.covered",
    "tools.expected",
    "tools.arguments",
    "tools.selection",
    "tools.redundant",
    "trajectory.loops",
    "retrieval.context_precision",
    "retrieval.context_recall",
    "latency.budget",
]

DECLARED_COMPONENTS = [
    {"id": "router", "name": "Router", "kind": "agent", "description": "classifies the question"},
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
    {"id": "writer", "name": "Writer", "kind": "agent", "description": "composes the answer"},
]
DECLARED_EDGES = [
    {"from": "router", "to": "retriever", "relation": "retrieves"},
    {"from": "router", "to": "order-agent", "relation": "delegates"},
    {"from": "retriever", "to": "writer", "relation": "supplies"},
    {"from": "order-agent", "to": "writer", "relation": "supplies"},
]


class _SinkHandler(BaseHTTPRequestHandler):
    batches: ClassVar[list[tuple[str, bytes]]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        _SinkHandler.batches.append((self.headers.get("content-type", ""), body))
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args: Any) -> None:  # quiet
        pass


class Sink:
    """Collects OTLP batches from the demo subprocess for replay."""

    def __init__(self) -> None:
        _SinkHandler.batches = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _SinkHandler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def batches(self) -> list[tuple[str, bytes]]:
        return _SinkHandler.batches

    def clear(self) -> None:
        _SinkHandler.batches.clear()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class Demo:
    """The demo agent as a subprocess, fault-switchable over HTTP."""

    def __init__(self, env: dict[str, str]) -> None:
        environment = {**os.environ, **env}
        self.process = subprocess.Popen(
            [sys.executable, "serve.py", "--port", "0"],
            cwd=str(ROOT / "examples" / "demo-agent"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=environment,
        )
        first = self.process.stdout.readline() if self.process.stdout else ""
        match = re.search(r"http://[^:]+:(\d+)", first)
        if match is None:
            self.close()
            raise SystemExit(f"demo agent did not start: {first!r}")
        self.base_url = f"http://127.0.0.1:{match.group(1)}"

    def switch(self, fault: str) -> None:
        import httpx

        response = httpx.post(f"{self.base_url}/faults", json={"fault": fault}, timeout=5)
        if not response.is_success:
            raise SystemExit(f"fault switch to {fault!r} failed: {response.text}")

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


def _ranked(findings: list[dict[str, Any]]) -> list[list[Any]]:
    ranked: list[list[Any]] = []
    for finding in findings:
        suspects = finding.get("suspects") or []
        component = suspects[0].get("component") if suspects else None
        ranked.append([finding["kind"], component])
    return ranked


def _trace_ids_of(body: bytes) -> set[str]:
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return set()
    out: set[str] = set()
    for resource in payload.get("resourceSpans", []):
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                if span.get("traceId"):
                    out.add(str(span["traceId"]))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--faults", help="comma-separated subset (default: all)")
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "docs" / "benchmarks"),
        help="where to write v0.7.0-results.{json,md}",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="check the corpus freeze manifest (CI) and exit",
    )
    parser.add_argument(
        "--refreeze-corpus",
        action="store_true",
        help="rewrite the freeze manifest for the corpus as-is, then exit (#39)",
    )
    args = parser.parse_args()

    if args.refreeze_corpus:
        freeze.write_manifest(ROOT)
        print(f"froze corpus in {freeze.MANIFEST_RELATIVE}")
        return 0
    problems = freeze.verify(ROOT)
    if args.verify_only:
        for problem in problems:
            print(f"FREEZE VIOLATION: {problem}")
        print("corpus freeze ok" if not problems else "corpus freeze FAILED")
        return 1 if problems else 0
    if problems:
        for problem in problems:
            print(f"FREEZE VIOLATION: {problem}")
        return 1

    judge_raw = os.environ.get("TRACELAB_BENCH_JUDGE")
    judge: dict[str, Any] | None = None
    if judge_raw:
        try:
            judge = json.loads(judge_raw)
        except ValueError as exc:
            raise SystemExit(f"TRACELAB_BENCH_JUDGE is not valid JSON: {exc}") from exc

    selected = (
        [f.strip() for f in args.faults.split(",") if f.strip()]
        if args.faults
        else list(corpus.FAULT_ORDER)
    )
    unknown = [f for f in selected if f not in corpus.FAULTS]
    if unknown:
        raise SystemExit(f"unknown faults: {unknown}; choose from {sorted(corpus.FAULTS)}")

    # --- server environment (mirrors backend/tests/conftest.py) ---
    tmpdir = Path(tempfile.mkdtemp(prefix="tracelab-benchmark-"))
    db_url = f"sqlite+pysqlite:///{tmpdir / 'benchmark.db'}"
    os.environ["TRACELAB_DATABASE_URL"] = db_url
    os.environ["TRACELAB_ALLOW_PRIVATE_TARGETS"] = "1"
    os.environ["TRACELAB_BOOTSTRAP_API_KEY"] = ""

    from fastapi.testclient import TestClient
    from tracelab_server.api.app import create_app
    from tracelab_server.config import reset_settings_cache
    from tracelab_server.db.base import Base
    from tracelab_server.db.session import create_db_engine, session_scope
    from tracelab_server.tenancy.service import bootstrap

    reset_settings_cache()
    engine = create_db_engine(db_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    with session_scope() as session:
        tenant = bootstrap(session, project_slug="benchmark")
    auth = {"authorization": f"Bearer {tenant['api_key']}"}

    golden_text = (ROOT / "examples" / "demo-agent" / "golden.jsonl").read_text()
    golden_items = [json.loads(line) for line in golden_text.splitlines() if line.strip()]
    inputs = [str(item["input"]) for item in golden_items]

    sink = Sink()
    demo = Demo(
        env={
            "TRACELAB_OTLP_URL": f"http://127.0.0.1:{sink.port}/v1/ingest/otlp/v1/traces",
            "TRACELAB_API_KEY": "tl_not_a_real_key",
        }
    )
    records: list[dict[str, Any]] = []
    try:
        with TestClient(create_app()) as client:

            def call(method: str, path: str, **kw: Any) -> Any:
                response = getattr(client, method)(path, headers=auth, **kw)
                if response.status_code >= 400:
                    raise SystemExit(
                        f"{method.upper()} {path} -> {response.status_code}: {response.text[:400]}"
                    )
                return response.json()

            target = call(
                "post",
                "/v1/targets",
                json={
                    "name": "demo-agent",
                    "description": "fault-injection benchmark target",
                    "environment": "sandbox",
                    "connectorKind": "http_json",
                    "timeoutMs": 3000,
                    "config": {
                        "url": f"{demo.base_url}/run",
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
                    "declaredComponents": DECLARED_COMPONENTS,
                    "declaredEdges": DECLARED_EDGES,
                },
            )
            call("post", f"/v1/targets/{target['id']}/probe", json={})
            detail = call("get", f"/v1/targets/{target['id']}")
            target_version_id = str(detail["versions"][-1]["id"])
            dataset = call(
                "post",
                "/v1/datasets",
                json={"name": "benchmark-golden", "format": "jsonl", "content": golden_text},
            )
            dataset_version_id = str(dataset["version"]["id"])
            sink.clear()  # the probe traced too; ignore it

            for fault in selected:
                started = time.monotonic()
                demo.switch(fault)
                run = call(
                    "post",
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
                run_id = str(run["id"])
                deadline = time.monotonic() + 300
                while True:
                    body = call("get", f"/v1/runs/{run_id}")
                    if body["status"] in {"succeeded", "failed", "cancelled", "capped"}:
                        break
                    if time.monotonic() > deadline:
                        raise SystemExit(f"run {run_id} ({fault}) did not finish")
                    time.sleep(0.2)

                cases = call("get", f"/v1/runs/{run_id}/cases")["items"]
                if fault in corpus.SPAN_FAULTS:
                    case_trace_ids = {c["traceId"] for c in cases if c.get("traceId")}
                    span_deadline = time.monotonic() + 120
                    while time.monotonic() < span_deadline:
                        seen = {tid for _ct, b in sink.batches for tid in _trace_ids_of(b)}
                        if case_trace_ids <= seen:
                            break
                        time.sleep(0.1)
                    for content_type, body_bytes in list(sink.batches):
                        if _trace_ids_of(body_bytes) & case_trace_ids:
                            response = client.post(
                                "/v1/ingest/otlp/v1/traces",
                                content=body_bytes,
                                headers={**auth, "content-type": content_type},
                            )
                            if response.status_code != 200:
                                raise SystemExit(
                                    f"span replay failed: {response.status_code} "
                                    f"{response.text[:300]}"
                                )
                sink.clear()

                by_input = {str(c["input"]): c for c in cases}
                expectation = corpus.FAULTS[fault]
                for idx, text in enumerate(inputs):
                    case = by_input[text]
                    diag = call("get", f"/v1/runs/{run_id}/cases/{case['id']}/diagnosis")
                    ranked_rules = _ranked(diag.get("findings") or [])
                    ranked_model: list[list[Any]] | None = None
                    ranked_both: list[list[Any]] | None = None
                    if judge is not None:
                        model_diag = call(
                            "post",
                            f"/v1/runs/{run_id}/cases/{case['id']}/diagnose",
                            json={"judge": judge},
                        )
                        ranked_model = _ranked(model_diag.get("modelFindings") or [])
                        ranked_both = ranked_rules + ranked_model
                    if expectation.affected == "observed":
                        role = "affected" if case.get("errorClass") == "server_error" else "control"
                    elif isinstance(expectation.affected, tuple) and idx in expectation.affected:
                        role = "affected"
                    else:
                        role = "control"
                    records.append(
                        {
                            "fault": fault,
                            "item": idx,
                            "split": "heldout" if idx in corpus.HELDOUT_ITEMS else "tune",
                            "role": role,
                            "verdict": diag.get("verdict"),
                            "ranked": {
                                corpus.MODE_RULES: ranked_rules,
                                corpus.MODE_MODEL: ranked_model,
                                corpus.MODE_BOTH: ranked_both,
                            },
                        }
                    )
                print(f"{fault}: done in {time.monotonic() - started:.1f}s", flush=True)
    finally:
        demo.close()
        sink.close()

    results = scoring.aggregate(records)
    try:
        git_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except Exception:
        git_sha = "unknown"
    meta = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha or "unknown",
        "judge_configured": judge is not None,
        "corpus_sha256": freeze.corpus_hashes(ROOT),
        "faults_run": selected,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v0.7.0-results.json").write_text(
        json.dumps({"meta": meta, "results": results, "records": records}, indent=2) + "\n"
    )
    (out_dir / "v0.7.0-results.md").write_text(scoring.render_markdown(results, meta))

    overall = results["overall"]["rules"]["all"]
    print(
        f"rules overall: top1_kind={overall['top1_kind']} top3_kind={overall['top3_kind']} "
        f"n={overall['n']}; model_available={results['model_available']}"
    )
    print(f"wrote {out_dir / 'v0.7.0-results.json'} and {out_dir / 'v0.7.0-results.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
