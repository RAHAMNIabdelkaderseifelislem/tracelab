"""Comparison pure logic: case states, metric rows, localisation (v0.7.0)."""

from __future__ import annotations

from tracelab_server.runs.comparison import build_findings, case_state, metric_rows


def test_case_state_mirrors_the_diagnosis_definition() -> None:
    assert case_state("succeeded", [True, True]) == "passed"
    assert case_state("succeeded", [True, False]) == "failed"
    assert case_state("error", [True]) == "failed"
    assert case_state("failed", []) == "failed"
    assert case_state("succeeded", [None, None]) == "unmeasured"
    assert case_state("succeeded", [None, True]) == "passed"
    assert case_state("running", []) == "unmeasured"


def test_metric_rows_deltas_and_directions() -> None:
    base = [("output.exact", 1.0, True), ("output.exact", 1.0, True), ("slow.m", 0.5, True)]
    cand = [("output.exact", 1.0, True), ("output.exact", 0.0, False), ("new.m", 1.0, True)]
    rows = {row["metric"]: row for row in metric_rows(base, cand)}

    exact = rows["output.exact"]
    assert exact["baselineMean"] == 1.0
    assert exact["candidateMean"] == 0.5
    assert exact["delta"] == -0.5
    assert exact["direction"] == "regression"
    assert exact["candidateFailed"] == 1

    # Present on one side only: delta unavailable, never a fake zero.
    assert rows["new.m"]["delta"] is None
    assert rows["new.m"]["direction"] == "unavailable"
    assert rows["slow.m"]["candidateMeasured"] == 0


def _row(
    metric: str, *, base_failed: int, base_measured: int, cand_failed: int, cand_measured: int
) -> dict:
    return {
        "metric": metric,
        "baselineFailed": base_failed,
        "baselineMeasured": base_measured,
        "candidateFailed": cand_failed,
        "candidateMeasured": cand_measured,
    }


def _newly(metric: str, line: int = 1) -> dict:
    return {
        "candidateCaseId": "rca_x",
        "datasetItemId": "dit_x",
        "lineNo": line,
        "failedMetrics": [metric],
    }


def test_systematic_threshold_boundaries() -> None:
    # 4/5 failing against a quiet baseline is systematic.
    findings = build_findings(
        [_row("m", base_failed=0, base_measured=5, cand_failed=4, cand_measured=5)], []
    )
    assert [f["scope"] for f in findings] == ["systematic"]
    assert findings[0]["component"] == "target"

    # 3/5 (60%) is not "every measured case" — no finding.
    assert (
        build_findings(
            [_row("m", base_failed=0, base_measured=5, cand_failed=3, cand_measured=5)], []
        )
        == []
    )

    # A baseline that was already failing 40% cannot be called quiet.
    assert (
        build_findings(
            [_row("m", base_failed=2, base_measured=5, cand_failed=5, cand_measured=5)], []
        )
        == []
    )

    # One measured case is not a pattern, however bad.
    assert (
        build_findings(
            [_row("m", base_failed=0, base_measured=5, cand_failed=1, cand_measured=1)], []
        )
        == []
    )


def test_case_specific_when_not_systematic() -> None:
    rows = [_row("output.exact", base_failed=0, base_measured=6, cand_failed=1, cand_measured=6)]
    findings = build_findings(rows, [_newly("output.exact", line=1)])
    assert len(findings) == 1
    assert findings[0]["scope"] == "case_specific"
    assert findings[0]["component"] == "dataset_item"
    assert findings[0]["metrics"] == ["output.exact"]


def test_systematic_finding_suppresses_case_specific_for_same_metric() -> None:
    rows = [_row("latency.budget", base_failed=0, base_measured=6, cand_failed=6, cand_measured=6)]
    findings = build_findings(rows, [_newly("latency.budget"), _newly("output.exact", line=2)])
    scopes = [(f["scope"], f["metrics"]) for f in findings]
    assert scopes == [
        ("systematic", ["latency.budget"]),
        ("case_specific", ["output.exact"]),
    ]


def test_error_without_measured_failure_still_localises_to_the_item() -> None:
    entry = _newly("ignored")
    entry["failedMetrics"] = []
    findings = build_findings([], [entry])
    assert findings[0]["scope"] == "case_specific"
    assert findings[0]["metrics"] == []
    assert "error" in findings[0]["summary"]
