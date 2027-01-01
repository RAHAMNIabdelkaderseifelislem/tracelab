"""Run comparison (v0.7.0, M11/M09): what changed between two runs.

Three views over the same two runs:

* **Metric deltas** — per-metric mean/measured/passed counts on both
  sides and the candidate-minus-baseline delta. Descriptive, never
  verdicts: the gate (stage 4) decides what counts as a regression.
* **Case transitions** — per dataset item: newly failing, fixed, still
  failing, still passing, with the candidate's failed metrics attached.
* **Cross-run localisation** — the roadmap's third criterion: a metric
  that fails on (nearly) every measured candidate case while the
  baseline was quiet is *systematic* (component ``target`` — behaviour
  changed); a failure isolated to one case is *case-specific*
  (component ``dataset_item`` — suspect the input or its expectation).
  Different scopes, different components, different wording.

Everything is computed live from stored rows, like diagnosis reads:
comparison is a view, not a stored artefact, so it can never go stale
against the runs it describes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab_server.db.models import CaseScore, RunCase
from tracelab_server.evaluation.metrics import get as get_metric_spec
from tracelab_server.runs import architecture, engine

#: Candidate failure rate at/above which a metric is "systematic"...
SYSTEMATIC_FAIL_RATE = 0.8
#: ...provided the baseline was quiet at/below this failure rate.
BASELINE_QUIET_RATE = 0.2
#: Minimum measured candidate cases before "systematic" means anything.
SYSTEMATIC_MIN_MEASURED = 2


def case_state(status: str, passed_values: list[bool | None]) -> str:
    """One case's outcome, mirroring the diagnosis engine's definition.

    ``failed`` — the case errored, or any measured score failed.
    ``passed`` — nothing failed and at least one score was measured.
    ``unmeasured`` — no measured scores at all (unavailable is not a pass).
    """
    if status in ("error", "failed") or any(p is False for p in passed_values):
        return "failed"
    if any(p is not None for p in passed_values):
        return "passed"
    return "unmeasured"


def metric_rows(
    baseline_scores: list[tuple[str, float | None, bool | None]],
    candidate_scores: list[tuple[str, float | None, bool | None]],
) -> list[dict[str, Any]]:
    """Per-metric means/counts/deltas from ``(metric, value, passed)`` rows."""

    def summarise(
        rows: list[tuple[str, float | None, bool | None]],
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for metric, value, passed in rows:
            entry = out.setdefault(metric, {"total": 0.0, "measured": 0, "passed": 0, "failed": 0})
            if value is not None:
                entry["total"] += value
                entry["measured"] += 1
                if passed:
                    entry["passed"] += 1
                elif passed is False:
                    entry["failed"] += 1
        return out

    base = summarise(baseline_scores)
    cand = summarise(candidate_scores)
    rows_out: list[dict[str, Any]] = []
    for metric in sorted(set(base) | set(cand)):
        b = base.get(metric, {"total": 0.0, "measured": 0, "passed": 0, "failed": 0})
        c = cand.get(metric, {"total": 0.0, "measured": 0, "passed": 0, "failed": 0})
        baseline_mean = b["total"] / b["measured"] if b["measured"] else None
        candidate_mean = c["total"] / c["measured"] if c["measured"] else None
        delta = (
            candidate_mean - baseline_mean
            if baseline_mean is not None and candidate_mean is not None
            else None
        )
        # Every registered metric is normalised higher-is-better today; the
        # spec lookup keeps direction honest if one ever declares otherwise.
        spec = get_metric_spec(metric)
        higher_is_better = spec is None or spec.direction != "lower_is_better"
        if delta is None:
            direction = "unavailable"
        elif delta == 0:
            direction = "unchanged"
        elif (delta < 0) == higher_is_better:
            direction = "regression"
        else:
            direction = "improvement"
        rows_out.append(
            {
                "metric": metric,
                "higherIsBetter": higher_is_better,
                "baselineMean": baseline_mean,
                "candidateMean": candidate_mean,
                "delta": delta,
                "baselineMeasured": b["measured"],
                "candidateMeasured": c["measured"],
                "baselinePassed": b["passed"],
                "candidatePassed": c["passed"],
                "baselineFailed": b["failed"],
                "candidateFailed": c["failed"],
                "direction": direction,
            }
        )
    return rows_out


def build_findings(
    rows: list[dict[str, Any]], newly_failing: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Systematic vs case-specific localisation over metric rows.

    Pure: takes the metric rows and the newly-failing case entries (each
    with its candidate-side ``failedMetrics``) and returns findings in a
    deterministic order — systematic (by metric), then case-specific
    (by line number).
    """
    findings: list[dict[str, Any]] = []
    systematic_metrics: set[str] = set()
    for row in rows:
        cand_measured = row["candidateMeasured"]
        base_measured = row["baselineMeasured"]
        if cand_measured < SYSTEMATIC_MIN_MEASURED or base_measured == 0:
            continue
        cand_rate = row["candidateFailed"] / cand_measured
        base_rate = row["baselineFailed"] / base_measured
        if cand_rate >= SYSTEMATIC_FAIL_RATE and base_rate <= BASELINE_QUIET_RATE:
            systematic_metrics.add(row["metric"])
            findings.append(
                {
                    "scope": "systematic",
                    "component": "target",
                    "metrics": [row["metric"]],
                    "summary": (
                        f"{row['metric']} fails on {row['candidateFailed']}/{cand_measured} "
                        f"measured candidate cases vs {row['baselineFailed']}/{base_measured} "
                        "at baseline — systematic: the target's behaviour changed, "
                        "not one unlucky case."
                    ),
                }
            )
    for entry in sorted(newly_failing, key=lambda e: e["lineNo"]):
        unexplained = [m for m in entry["failedMetrics"] if m not in systematic_metrics]
        if entry["failedMetrics"] and not unexplained:
            continue  # fully explained by a systematic finding above
        what = ", ".join(unexplained) if unexplained else "an error with no measured failure"
        findings.append(
            {
                "scope": "case_specific",
                "component": "dataset_item",
                "metrics": unexplained,
                "caseId": entry["candidateCaseId"],
                "datasetItemId": entry["datasetItemId"],
                "lineNo": entry["lineNo"],
                "summary": (
                    f"Line {entry['lineNo']} newly fails ({what}) while other cases "
                    "hold — case-specific: suspect this input or its expectation."
                ),
            }
        )
    return findings


def _run_facts(
    session: Session, run_id: str
) -> tuple[list[dict[str, Any]], list[tuple[str, float | None, bool | None]]]:
    """Per-case facts + flat score rows for one run."""
    cases = list(
        session.scalars(select(RunCase).where(RunCase.run_id == run_id).order_by(RunCase.line_no))
    )
    # Conversation-level rows only: transitions and gate drops are defined
    # over cases, and per-turn rows would double-count a multi-turn case.
    scores = list(
        session.scalars(
            select(CaseScore).where(
                CaseScore.run_id == run_id, CaseScore.turn_index.is_(None)
            )
        )
    )
    by_case: dict[str, list[CaseScore]] = {}
    for score in scores:
        by_case.setdefault(score.run_case_id, []).append(score)
    facts: list[dict[str, Any]] = []
    for case in cases:
        case_scores = by_case.get(case.id, [])
        passed_values = [s.passed for s in case_scores]
        facts.append(
            {
                "caseId": case.id,
                "datasetItemId": case.dataset_item_id,
                "lineNo": case.line_no,
                "input": str(case.input)[:200] if case.input is not None else None,
                "state": case_state(case.status, passed_values),
                "failedMetrics": sorted(s.metric for s in case_scores if s.passed is False),
            }
        )
    flat = [(s.metric, float(s.value) if s.value is not None else None, s.passed) for s in scores]
    return facts, flat


def _architecture_diff(
    session: Session, baseline_run_id: str, candidate_run_id: str
) -> dict[str, Any]:
    def graph_for(run_id: str) -> architecture.Graph:
        cases = list(session.scalars(select(RunCase).where(RunCase.run_id == run_id)))
        trace_ids = architecture.group_trace_ids_by_case(session, cases)
        return architecture.observed_graph(session, trace_ids)

    baseline = graph_for(baseline_run_id)
    candidate = graph_for(candidate_run_id)
    base_nodes = set(baseline.nodes)
    cand_nodes = set(candidate.nodes)
    span_deltas = {
        node_id: {
            "baseline": baseline.nodes[node_id].span_count,
            "candidate": candidate.nodes[node_id].span_count,
            "delta": candidate.nodes[node_id].span_count - baseline.nodes[node_id].span_count,
        }
        for node_id in sorted(base_nodes & cand_nodes)
    }
    base_edges = set(baseline.edges)
    cand_edges = set(candidate.edges)
    return {
        "addedComponents": sorted(cand_nodes - base_nodes),
        "removedComponents": sorted(base_nodes - cand_nodes),
        "spanCountDeltas": span_deltas,
        "addedEdges": [
            {"from": src, "to": tgt, "count": candidate.edges[(src, tgt)]}
            for src, tgt in sorted(cand_edges - base_edges)
        ],
        "removedEdges": [
            {"from": src, "to": tgt, "count": baseline.edges[(src, tgt)]}
            for src, tgt in sorted(base_edges - cand_edges)
        ],
    }


def compare(
    session: Session,
    *,
    org_id: str,
    project_id: str,
    baseline_run_id: str,
    candidate_run_id: str,
) -> dict[str, Any]:
    """Compare a candidate run against a baseline run (same project)."""
    baseline = engine.get(session, org_id=org_id, project_id=project_id, run_id=baseline_run_id)
    candidate = engine.get(session, org_id=org_id, project_id=project_id, run_id=candidate_run_id)
    base_facts, base_scores = _run_facts(session, baseline.id)
    cand_facts, cand_scores = _run_facts(session, candidate.id)
    rows = metric_rows(base_scores, cand_scores)

    base_by_item = {f["datasetItemId"]: f for f in base_facts}
    cand_by_item = {f["datasetItemId"]: f for f in cand_facts}
    transitions: dict[str, list[dict[str, Any]]] = {
        "newlyFailing": [],
        "fixed": [],
        "stillFailing": [],
        "stillPassing": [],
        "other": [],
    }
    for item_id in sorted(set(base_by_item) & set(cand_by_item)):
        b = base_by_item[item_id]
        c = cand_by_item[item_id]
        entry = {
            "datasetItemId": item_id,
            "lineNo": c["lineNo"],
            "input": c["input"],
            "baselineCaseId": b["caseId"],
            "candidateCaseId": c["caseId"],
            "baselineState": b["state"],
            "candidateState": c["state"],
            "failedMetrics": c["failedMetrics"],
        }
        if b["state"] == "passed" and c["state"] == "failed":
            transitions["newlyFailing"].append(entry)
        elif b["state"] == "failed" and c["state"] == "passed":
            transitions["fixed"].append(entry)
        elif b["state"] == "failed" and c["state"] == "failed":
            transitions["stillFailing"].append(entry)
        elif b["state"] == "passed" and c["state"] == "passed":
            transitions["stillPassing"].append(entry)
        else:
            transitions["other"].append(entry)
    for bucket in transitions.values():
        bucket.sort(key=lambda e: e["lineNo"])

    def side_only(facts: list[dict[str, Any]], other_ids: set[str]) -> list[dict[str, Any]]:
        return [
            {
                "datasetItemId": f["datasetItemId"],
                "lineNo": f["lineNo"],
                "input": f["input"],
                "caseId": f["caseId"],
                "state": f["state"],
            }
            for f in facts
            if f["datasetItemId"] not in other_ids
        ]

    return {
        "baselineRunId": baseline.id,
        "candidateRunId": candidate.id,
        "baselineStatus": baseline.status,
        "candidateStatus": candidate.status,
        "metrics": rows,
        "transitions": {
            **transitions,
            "counts": {name: len(entries) for name, entries in transitions.items()},
        },
        "addedItems": side_only(cand_facts, set(base_by_item)),
        "removedItems": side_only(base_facts, set(cand_by_item)),
        "architecture": _architecture_diff(session, baseline.id, candidate.id),
        "findings": build_findings(rows, transitions["newlyFailing"]),
        "generatedAt": datetime.now(UTC).isoformat(),
    }
