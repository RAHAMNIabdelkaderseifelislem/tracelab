"""Gate verdict logic (v0.7.0): pass / regression / inconclusive (fixtures U).

The ROADMAP exit criterion is exercised here with synthetic comparison
documents: a seeded 20% correctness drop trips (exit 1), a control
passes (0), and undersized measurement is inconclusive (2) — never a
quiet pass.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tracelab_server.gate.cli import GateError, looks_like_run_id, run_gate
from tracelab_server.gate.evaluate import evaluate
from tracelab_server.gate.report import render_html, render_json, render_summary


def _row(
    metric: str,
    *,
    baseline_mean: float | None,
    candidate_mean: float | None,
    baseline_measured: int = 6,
    candidate_measured: int = 6,
    higher_is_better: bool = True,
) -> dict[str, Any]:
    delta = (
        candidate_mean - baseline_mean
        if baseline_mean is not None and candidate_mean is not None
        else None
    )
    return {
        "metric": metric,
        "higherIsBetter": higher_is_better,
        "baselineMean": baseline_mean,
        "candidateMean": candidate_mean,
        "delta": delta,
        "baselineMeasured": baseline_measured,
        "candidateMeasured": candidate_measured,
        "baselinePassed": 0,
        "candidatePassed": 0,
        "baselineFailed": 0,
        "candidateFailed": 0,
        "direction": "unchanged" if delta == 0 else "unavailable",
    }


def _doc(
    rows: list[dict[str, Any]], findings: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"metrics": rows, "findings": findings or []}


# --- the ROADMAP fixtures ---------------------------------------------------


def test_control_passes() -> None:
    report = evaluate(
        _doc(
            [
                _row("output.exact", baseline_mean=1.0, candidate_mean=1.0),
                _row("latency.budget", baseline_mean=0.833, candidate_mean=0.833),
            ]
        )
    )
    assert report["verdict"] == "pass"
    assert report["exitCode"] == 0


def test_seeded_twenty_percent_drop_trips() -> None:
    report = evaluate(
        _doc(
            [
                _row("output.exact", baseline_mean=1.0, candidate_mean=0.8),
                _row("latency.budget", baseline_mean=0.833, candidate_mean=0.833),
            ]
        )
    )
    assert report["verdict"] == "regression"
    assert report["exitCode"] == 1
    assert any("output.exact" in reason for reason in report["reasons"])


def test_undersized_is_inconclusive_not_a_quiet_pass() -> None:
    # A huge drop over too few measured cases: cannot tell, so exit 2.
    report = evaluate(
        _doc([_row("output.exact", baseline_mean=1.0, candidate_mean=0.0, candidate_measured=2)])
    )
    assert report["verdict"] == "inconclusive"
    assert report["exitCode"] == 2
    assert "output.exact" in report["undersizedMetrics"]


def test_one_sided_metric_is_inconclusive() -> None:
    report = evaluate(
        _doc(
            [
                _row("output.exact", baseline_mean=1.0, candidate_mean=1.0),
                _row("new.metric", baseline_mean=None, candidate_mean=0.5),
            ]
        )
    )
    assert report["verdict"] == "inconclusive"
    assert "new.metric" in report["undersizedMetrics"]


def test_nothing_comparable_is_inconclusive() -> None:
    report = evaluate(_doc([]))
    assert report["verdict"] == "inconclusive"
    assert report["exitCode"] == 2


def test_metric_that_stopped_being_measured_is_inconclusive() -> None:
    report = evaluate(
        _doc(
            [
                _row("output.exact", baseline_mean=1.0, candidate_mean=1.0),
                _row("facts.covered", baseline_mean=0.9, candidate_mean=None, candidate_measured=0),
            ]
        )
    )
    assert report["verdict"] == "inconclusive"
    assert "facts.covered" in report["undersizedMetrics"]


# --- thresholds and triggers -------------------------------------------------


def test_drop_exactly_at_threshold_passes() -> None:
    # 1.0 -> 0.95 is exactly 0.05; float noise must not trip the gate.
    report = evaluate(_doc([_row("output.exact", baseline_mean=1.0, candidate_mean=0.95)]))
    assert report["verdict"] == "pass"


def test_custom_thresholds() -> None:
    doc = _doc([_row("output.exact", baseline_mean=1.0, candidate_mean=0.9, candidate_measured=2)])
    assert evaluate(doc, max_drop=0.2, min_measured=2)["verdict"] == "pass"
    assert evaluate(doc, max_drop=0.05, min_measured=2)["verdict"] == "regression"
    assert evaluate(doc, max_drop=0.2, min_measured=3)["verdict"] == "inconclusive"


def test_systematic_finding_trips_regardless_of_drop() -> None:
    finding = {
        "scope": "systematic",
        "component": "target",
        "metrics": ["latency.budget"],
        "summary": "latency.budget fails on 6/6 measured candidate cases; baseline was quiet",
    }
    report = evaluate(
        _doc(
            [_row("latency.budget", baseline_mean=0.9, candidate_mean=0.86)],
            findings=[finding],
        )
    )
    assert report["verdict"] == "regression"
    assert report["systematicFindings"] == [finding]


def test_systematic_beats_undersized() -> None:
    # Regression evidence wins over an undersized-data caveat elsewhere.
    finding = {"scope": "systematic", "component": "target", "metrics": ["m"], "summary": "s"}
    report = evaluate(
        _doc(
            [_row("output.exact", baseline_mean=1.0, candidate_mean=0.0, candidate_measured=2)],
            findings=[finding],
        )
    )
    assert report["verdict"] == "regression"


def test_case_specific_finding_alone_does_not_trip() -> None:
    # The drop trigger judges case-specific failures by size; a lone
    # case-specific finding with a small drop stays a pass (the 1/6
    # output.exact drop is 0.167 and trips on size, tested above).
    finding = {
        "scope": "case_specific",
        "component": "dataset_item",
        "metrics": ["m"],
        "summary": "s",
    }
    report = evaluate(
        _doc([_row("output.exact", baseline_mean=1.0, candidate_mean=0.99)], findings=[finding])
    )
    assert report["verdict"] == "pass"


def test_lower_is_better_drop_direction() -> None:
    # No registered metric declares lower-is-better today; if one does,
    # a rising mean must trip, not pass.
    report = evaluate(
        _doc(
            [
                _row(
                    "future.latency",
                    baseline_mean=0.2,
                    candidate_mean=0.5,
                    higher_is_better=False,
                )
            ]
        )
    )
    assert report["verdict"] == "regression"


# --- orchestration: baseline resolution -------------------------------------


def test_looks_like_run_id() -> None:
    assert looks_like_run_id("evr_01JABCDEFGHIJKLMNOPQ")
    assert not looks_like_run_id("mainline")


def _fake_fetchers(doc: dict[str, Any]) -> tuple[Any, Any]:
    def fetch(baseline_run_id: str, candidate_run_id: str) -> dict[str, Any]:
        assert baseline_run_id == "evr_BASELINE"
        return doc

    def resolve(name: str) -> str:
        assert name == "mainline"
        return "evr_BASELINE"

    return fetch, resolve


def test_run_gate_resolves_baseline_by_name() -> None:
    fetch, resolve = _fake_fetchers(_doc([_row("m", baseline_mean=1.0, candidate_mean=1.0)]))
    report = run_gate(
        fetch_comparison=fetch,
        resolve_baseline=resolve,
        baseline_ref="mainline",
        candidate_id="evr_CANDIDATE",
    )
    assert report["baselineRef"] == "mainline"
    assert report["baselineRunId"] == "evr_BASELINE"
    assert report["verdict"] == "pass"


def test_run_gate_accepts_run_id_directly() -> None:
    def resolve(name: str) -> str:
        raise AssertionError("must not resolve names for run ids")

    fetch, _ = _fake_fetchers(_doc([_row("m", baseline_mean=1.0, candidate_mean=1.0)]))
    report = run_gate(
        fetch_comparison=fetch,
        resolve_baseline=resolve,
        baseline_ref="evr_BASELINE",
        candidate_id="evr_CANDIDATE",
    )
    assert report["baselineRunId"] == "evr_BASELINE"


def test_gate_error_is_exception_type() -> None:
    with pytest.raises(GateError):
        raise GateError("boom")


# --- reports -----------------------------------------------------------------


def test_json_report_is_parseable_and_sorted() -> None:
    report = evaluate(_doc([_row("m", baseline_mean=1.0, candidate_mean=0.5)]))
    parsed = json.loads(render_json(report))
    assert parsed["verdict"] == "regression"
    assert list(parsed) == sorted(parsed)


def test_html_report_escapes_and_declares_verdict() -> None:
    report = evaluate(
        _doc(
            [_row("m<script>", baseline_mean=1.0, candidate_mean=0.5)],
            findings=[
                {
                    "scope": "systematic",
                    "component": "target",
                    "metrics": ["<b>x</b>"],
                    "summary": "<script>alert(1)</script>",
                }
            ],
        )
    )
    report["candidateRunId"] = "evr_X"
    report["baselineRef"] = "mainline"
    report["baselineRunId"] = "evr_Y"
    doc = render_html(report)
    assert "REGRESSION" in doc
    assert "<script>alert(1)</script>" not in doc
    assert "&lt;script&gt;" in doc
    assert "http://" not in doc and "https://" not in doc  # self-contained


def test_summary_mentions_verdict_and_reasons() -> None:
    report = evaluate(_doc([_row("output.exact", baseline_mean=1.0, candidate_mean=0.8)]))
    report["candidateRunId"] = "evr_C"
    report["baselineRef"] = "mainline"
    report["baselineRunId"] = "evr_B"
    text = render_summary(report)
    assert "REGRESSION (exit 1)" in text
    assert "output.exact" in text
