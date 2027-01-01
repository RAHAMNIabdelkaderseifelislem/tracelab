#!/usr/bin/env python3
"""Fault-injection benchmark: one command reproduces the published numbers.

    cd backend && .venv/bin/python ../tools/benchmark/run_benchmark.py

For every demo fault (plus the clean control) this switches the demo
agent to the fault, runs the golden dataset through the real API, replays
the captured OTLP spans into ingestion, reads the per-case diagnosis and
scores it against the frozen corpus in ``corpus.py``. Writes
``v0.7.0-results.json`` (full records) and ``v0.7.0-results.md`` (the
published summary) to ``docs/benchmarks/``.

Model modes are measured when a judge is configured:
``TRACELAB_BENCH_JUDGE='{"provider": ..., "model": ..., "apiKeyEnv": ...}'``
(a JudgeConfig wire object), or through the stub transport with
``--judge-stub`` (a heuristic stand-in that exercises the plumbing; its
numbers are never model accuracy). Without either, model/both are
recorded as unavailable — never faked.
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


# --- stub judge transport (#36) ---------------------------------------------
#
# `--judge-stub` serves a canned OpenAI-compatible chat endpoint whose reply
# comes from a tiny documented heuristic over the attributor prompt (failed
# metrics, error class, span lines). It exists so CI can exercise the whole
# model-mode path — transport, reply parsing, citation validation,
# aggregation — without a model credential. The numbers it produces measure
# plumbing, NOT model accuracy; the results doc says so wherever they appear.


def _stub_finding(prompt: str) -> list[dict[str, Any]]:
    """One heuristic finding from the attributor prompt, or [] (plumbing only)."""
    det_kinds = set(re.findall(r"^- ([a-z_]+) \(", prompt, flags=re.MULTILINE))
    spans: list[list[str]] = []
    for line in prompt.splitlines():
        match = re.match(r"- (\S+) \| ([^|]+) \| ([^|]+) \| ([^|]+) \| (\w+) \|", line)
        if match:
            spans.append([part.strip() for part in match.groups()])
    if not spans:
        return []

    def pick(kind: str, span_id: str) -> list[dict[str, Any]]:
        if kind in det_kinds:
            return []
        return [
            {
                "kind": kind,
                "confidence": "low",
                "summary": "stub transport heuristic (plumbing stand-in, not a model)",
                "spanIds": [span_id],
                "suggestedCheck": "see the deterministic finding",
            }
        ]

    def last_of(type_: str) -> str | None:
        ids = [span[0] for span in spans if span[2] == type_]
        return ids[-1] if ids else None

    failed = prompt.split("failed scores:")[-1].split("spans (")[0]
    error_match = re.search(r"^error class: (\S+)$", prompt, flags=re.MULTILINE)
    error_class = error_match.group(1) if error_match else "(none)"

    for span_id, _name, type_, _component, status in spans:
        if type_ == "tool" and status == "error":
            return pick("tool_exception", span_id)
    if "tools.expected" in failed and (agent := last_of("agent") or spans[-1][0]):
        return pick("missing_tool_call", agent)
    if "tools.arguments" in failed and (tool := last_of("tool") or spans[-1][0]):
        return pick("bad_tool_arguments", tool)
    if ("tools.selection" in failed or "tools.redundant" in failed) and (
        tool := last_of("tool") or spans[-1][0]
    ):
        return pick("unexpected_tool_call", tool)
    if "trajectory.loops" in failed and (agent := last_of("agent") or spans[-1][0]):
        return pick("loop", agent)
    if "retrieval." in failed:
        retriever = next(
            (s[0] for s in spans if "retriev" in s[1] or "retriev" in s[3]), spans[0][0]
        )
        return pick("retrieval_miss", retriever)
    class_to_kind = {
        "timeout": "timeout",
        "rate_limited": "rate_limited",
        "auth_failed": "auth_failed",
        "server_error": "server_error",
        "invalid_json": "invalid_json",
        "empty_response": "empty_response",
        "transport_error": "transport_error",
        "guardrail": "guardrail_block",
        "client_rejected": "client_rejected",
    }
    if error_class in class_to_kind:
        return pick(class_to_kind[error_class], spans[0][0])
    return []


class _StubJudgeHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
            prompt = "\n".join(
                str(message.get("content", ""))
                for message in body.get("messages") or []
                if isinstance(message, dict)
            )
        except ValueError:
            prompt = ""
        reply = json.dumps({"findings": _stub_finding(prompt)})
        payload = json.dumps(
            {
                "id": "chatcmpl-stub",
                "object": "chat.completion",
                "model": "stub-transport",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply},
                        "finish_reason": "stop",
                    }
                ],
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: Any) -> None:  # quiet
        pass


class StubJudge:
    """The stub chat-completions endpoint on an ephemeral localhost port."""

    def __init__(self) -> None:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _StubJudgeHandler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def config(self) -> dict[str, Any]:
        return {
            "provider": "openai",
            "model": "stub-transport",
            "baseUrl": f"http://127.0.0.1:{self.port}/v1",
            "apiKeyEnv": "TRACELAB_BENCH_STUB_API_KEY",
        }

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
    parser.add_argument(
        "--judge-stub",
        action="store_true",
        help="measure model mode through the stub transport instead of a live "
        "model (plumbing only, never accuracy; #36)",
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

    stub_judge: StubJudge | None = None
    if args.judge_stub:
        if judge is not None:
            raise SystemExit("--judge-stub and TRACELAB_BENCH_JUDGE are mutually exclusive")
        stub_judge = StubJudge()
        os.environ["TRACELAB_BENCH_STUB_API_KEY"] = "stub"
        judge = stub_judge.config()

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
                        # A passing case has nothing to attribute: the diagnose
                        # endpoint answers 409 case_passing, which for model
                        # mode simply means "no model findings" (#36).
                        diag_response = client.post(
                            f"/v1/runs/{run_id}/cases/{case['id']}/diagnose",
                            headers=auth,
                            json={"judge": judge},
                        )
                        if diag_response.status_code == 409 and (
                            diag_response.json().get("error") == "case_passing"
                        ):
                            ranked_model = []
                        elif diag_response.status_code >= 400:
                            raise SystemExit(
                                f"POST diagnose -> {diag_response.status_code}: "
                                f"{diag_response.text[:400]}"
                            )
                        else:
                            ranked_model = _ranked(diag_response.json().get("modelFindings") or [])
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
        if stub_judge is not None:
            stub_judge.close()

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
        "judge_stub": stub_judge is not None,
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
