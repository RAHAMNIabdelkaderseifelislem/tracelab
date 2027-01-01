"""``tracelab gate`` (v0.7.0): baseline vs candidate -> verdict + exit code.

    tracelab gate --run <candidate-run-id> --baseline <name-or-run-id> \
        [--base-url URL] [--api-key KEY] \
        [--max-drop 0.05] [--min-measured 3] \
        [--json-out report.json] [--html-out report.html] [--json]

Exit codes: 0 pass, 1 regression, 2 inconclusive (undersized data),
3 gate error (unreachable server, unknown baseline/run, bad flags) —
so CI never mistakes "could not judge" for "judged and broken".

The orchestration (:func:`run_gate`) takes fetch/resolve callables; the
CLI supplies HTTP ones, tests supply in-process ones.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

import httpx

from tracelab_server.gate.evaluate import evaluate
from tracelab_server.gate.report import render_html, render_json, render_summary

#: Process exit code for "the gate itself failed" (see module docstring).
EXIT_ERROR = 3

FetchComparison = Callable[[str, str], dict[str, Any]]
ResolveBaseline = Callable[[str], str]


class GateError(RuntimeError):
    """The gate could not produce a verdict (exit 3)."""


def looks_like_run_id(ref: str) -> bool:
    """Run ids carry the ``evr_`` prefix; anything else is a baseline name."""
    return ref.startswith("evr_")


def run_gate(
    *,
    fetch_comparison: FetchComparison,
    resolve_baseline: ResolveBaseline,
    baseline_ref: str,
    candidate_id: str,
    max_drop: float = 0.05,
    min_measured: int = 3,
) -> dict[str, Any]:
    """Resolve the baseline, fetch the comparison, judge it."""
    baseline_run_id = (
        baseline_ref if looks_like_run_id(baseline_ref) else resolve_baseline(baseline_ref)
    )
    comparison = fetch_comparison(baseline_run_id, candidate_id)
    report = evaluate(comparison, max_drop=max_drop, min_measured=min_measured)
    report["baselineRef"] = baseline_ref
    report["baselineRunId"] = baseline_run_id
    report["candidateRunId"] = candidate_id
    report["generatedAt"] = datetime.now(UTC).isoformat()
    return report


def http_fetchers(base_url: str, api_key: str) -> tuple[FetchComparison, ResolveBaseline]:
    """Real-HTTP fetchers against a deployed Tracelab server."""
    client = httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=30.0,
        headers={"Authorization": f"Bearer {api_key}"},
    )

    def _get(path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = client.get(path, **kwargs)
        except httpx.HTTPError as exc:
            raise GateError(f"cannot reach Tracelab at {base_url}: {exc}") from exc
        if response.status_code >= 400:
            raise GateError(
                f"GET {path} failed ({response.status_code}): {response.text.strip()[:300]}"
            )
        return dict(response.json())

    def resolve_baseline(name: str) -> str:
        doc = _get("/v1/baselines", params={"name": name})
        items = doc.get("items") or []
        if not items:
            raise GateError(f"baseline {name!r} not found")
        return str(items[0]["runId"])

    def fetch_comparison(baseline_run_id: str, candidate_run_id: str) -> dict[str, Any]:
        return _get(
            f"/v1/runs/{candidate_run_id}/comparison",
            params={"baseline": baseline_run_id},
        )

    return fetch_comparison, resolve_baseline


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # argparse exits 2; we need 3
        raise GateError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="tracelab gate",
        description="Judge a candidate run against a baseline (exit 0/1/2/3)",
    )
    parser.add_argument("--run", required=True, help="candidate run id (evr_...)")
    parser.add_argument(
        "--baseline",
        required=True,
        help="baseline run id (evr_...) or baseline name",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("TRACELAB_BASE_URL", "http://localhost:8000"),
        help="Tracelab server URL (default: $TRACELAB_BASE_URL or localhost:8000)",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("TRACELAB_API_KEY"),
        help="API key (default: $TRACELAB_API_KEY)",
    )
    parser.add_argument("--max-drop", type=float, default=0.05)
    parser.add_argument("--min-measured", type=int, default=3)
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--html-out", type=Path)
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Console entry: returns the process exit code (never raises SystemExit
    except for ``-h``, which argparse handles via help)."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        if not args.api_key:
            raise GateError("no API key: pass --api-key or set TRACELAB_API_KEY")
        if args.max_drop < 0:
            raise GateError("--max-drop must be >= 0")
        if args.min_measured < 1:
            raise GateError("--min-measured must be >= 1")
        fetch_comparison, resolve_baseline = http_fetchers(args.base_url, args.api_key)
        try:
            report = run_gate(
                fetch_comparison=fetch_comparison,
                resolve_baseline=resolve_baseline,
                baseline_ref=args.baseline,
                candidate_id=args.run,
                max_drop=args.max_drop,
                min_measured=args.min_measured,
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            # A payload shape we cannot judge (server/CLI version skew)
            # is a gate error — never a traceback, whose exit code 1
            # would masquerade as a regression verdict in CI.
            raise GateError(
                f"unexpected comparison payload from the server (version skew?): {exc}"
            ) from exc
        if args.json_out is not None:
            args.json_out.write_text(render_json(report), encoding="utf-8")
        if args.html_out is not None:
            args.html_out.write_text(render_html(report), encoding="utf-8")
    except GateError as exc:
        print(f"tracelab gate: error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"tracelab gate: error: cannot write report: {exc}", file=sys.stderr)
        return EXIT_ERROR

    sys.stdout.write(render_summary(report))
    if args.json:
        sys.stdout.write(render_json(report))
    return int(report["exitCode"])
