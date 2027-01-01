"""Scoring: turn a finished case into rows, and a run into a coverage report.

The report is the part that has to be honest. Three rules:

1. **A mean is computed over measured cases only.** Twenty cases where ten had no
   expectation is a mean over ten, reported as "10/20 measured", not over twenty
   with ten zeros (PR-M19-19).
2. **Every metric reports measured / passed / failed / unavailable**, with the
   distinct reasons for unavailable. "unavailable: this case has no expectedOutput"
   is actionable; "score 0" is a lie that looks like a result.
3. **Model-graded scores are labelled and never mixed into deterministic ones.**
   The kind is stored per score, so a report can say which half of the table a
   number came from. Deleting the judge, or removing its key, changes nothing about
   the deterministic rows (PR-M19-20).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.db.models import CaseScore, DatasetItem, Run, RunCase, TargetVersion
from tracelab_server.evaluation import judge as judge_module
from tracelab_server.evaluation import metrics as metrics_module
from tracelab_server.evaluation.metrics import CaseView, Outcome


def case_view(case: RunCase, item: DatasetItem | None) -> CaseView:
    return CaseView(
        output=case.output,
        output_text=case.output_text,
        expected_output=(item.expected_output if item else case.expected_output),
        expected_tools=list(item.expected_tools) if item else [],
        expected_facts=list(item.expected_facts) if item else [],
        tool_calls=list(case.tool_calls or []),
        usage=case.usage,
        cost_usd=float(case.cost_usd) if case.cost_usd is not None else None,
        latency_ms=float(case.latency_ms) if case.latency_ms is not None else None,
        steps=(case.usage or {}).get("steps") if case.usage else None,
        status=case.status,
        error_class=case.error_class,
        tags=list(item.tags) if item else [],
        level=case.level or "L0",
        context=tuple(case.context or ()),
        expected_context=tuple(item.expected_context or []) if item else (),
        expected_tool_calls=(
            tuple(item.expected_tool_calls)
            if item and item.expected_tool_calls is not None
            else None
        ),
        expected_refusal=item.expected_refusal if item else None,
    )


def score_case(
    session: Session,
    *,
    run: Run,
    case: RunCase,
    item: DatasetItem | None,
    judge_config: judge_module.JudgeConfig,
    judge_key: str | None,
) -> list[CaseScore]:
    """Evaluate every metric the run asked for, and store the outcomes.

    The ``input`` is passed to the judge only: a deterministic metric that saw the
    question would be a different (and unreproducible) metric.
    """
    view = case_view(case, item)
    params_by_metric: dict[str, dict[str, Any]] = dict((run.config or {}).get("metricParams") or {})
    input_text = ""
    if item is not None:
        input_text = item.input if isinstance(item.input, str) else str(item.input)

    rows: list[CaseScore] = []
    for metric_id in run.metrics:
        spec = metrics_module.get(metric_id)
        if spec is None:  # pragma: no cover - validated at run creation
            continue
        gated = metrics_module.gate(spec, view)
        if gated is not None:
            # Below the declared level (or with no retrieved documents where the
            # rubric needs them) the metric is unavailable — decided here so a
            # judge call is never paid for to learn nothing.
            gated.threshold = spec.default_threshold
            outcome = gated
        elif spec.kind == "model_graded":
            outcome = judge_module.judge(
                view,
                judge_config,
                api_key=judge_key,
                input_text=input_text,
                metric=metric_id,
            )
        else:
            outcome = metrics_module.evaluate(metric_id, view, params_by_metric.get(metric_id))
        rows.append(
            _row(
                run=run,
                case=case,
                metric_id=metric_id,
                spec=spec,
                outcome=outcome,
            )
        )
        session.add(rows[-1])
    session.flush()
    return rows


def _row(
    *,
    run: Run,
    case: RunCase,
    metric_id: str,
    spec: metrics_module.MetricSpec,
    outcome: Outcome,
    turn_index: int | None = None,
) -> CaseScore:
    return CaseScore(
        id=new_id("csc"),
        run_id=run.id,
        run_case_id=case.id,
        org_id=run.org_id,
        project_id=run.project_id,
        metric=metric_id,
        turn_index=turn_index,
        metric_version=metrics_module.METRIC_VERSION,
        kind=spec.kind,
        aggregation="binary" if spec.default_threshold >= 1.0 else "mean",
        value=outcome.value,
        passed=outcome.passed,
        threshold=outcome.threshold,
        reason=outcome.reason,
        unavailable_reason=outcome.unavailable_reason,
        provenance=outcome.provenance,
    )


def score_turns(
    session: Session,
    *,
    run: Run,
    case: RunCase,
    item: DatasetItem | None,
    turns: list[dict[str, Any]],
) -> list[CaseScore]:
    """Per-turn scores for a multi-turn case (v0.8.0, PR-M19-26).

    Each turn dict carries one reply's fields (``output``, ``output_text``,
    ``tool_calls``, ``usage``, ``cost_usd``, ``latency_ms``, ``level``,
    ``context``); the expectation side of the view comes from the dataset
    item, exactly as for the conversation-level score. Deterministic metrics
    only: a judge call per turn would multiply cost by the turn count for a
    signal the conversation-level judge score already carries — so
    model-graded metrics are skipped here *by design*, and the conversation
    row (``turn_index`` NULL) remains the one gates and comparisons read.
    """
    from dataclasses import replace

    base_view = case_view(case, item)
    params_by_metric: dict[str, dict[str, Any]] = dict((run.config or {}).get("metricParams") or {})
    rows: list[CaseScore] = []
    for turn_index, turn in enumerate(turns):
        view = replace(
            base_view,
            output=turn.get("output"),
            output_text=turn.get("output_text"),
            tool_calls=list(turn.get("tool_calls") or []),
            usage=turn.get("usage"),
            cost_usd=turn.get("cost_usd"),
            latency_ms=turn.get("latency_ms"),
            level=str(turn.get("level") or "L0"),
            context=tuple(turn.get("context") or ()),
            steps=_steps_of(turn.get("usage")),
        )
        for metric_id in run.metrics:
            spec = metrics_module.get(metric_id)
            if spec is None or spec.kind != "deterministic":
                continue
            gated = metrics_module.gate(spec, view)
            outcome = (
                gated
                if gated is not None
                else metrics_module.evaluate(metric_id, view, params_by_metric.get(metric_id))
            )
            if gated is not None:
                outcome.threshold = spec.default_threshold
            rows.append(
                _row(
                    run=run,
                    case=case,
                    metric_id=metric_id,
                    spec=spec,
                    outcome=outcome,
                    turn_index=turn_index,
                )
            )
    for row in rows:
        session.add(row)
    session.flush()
    return rows


def _steps_of(usage: dict[str, Any] | None) -> int | None:
    if not usage:
        return None
    steps = usage.get("steps")
    return steps if isinstance(steps, int) else None


def _unobserved_component_hints(session: Session, run: Run) -> dict[str, str]:
    """Suffixes for unavailable reasons naming the declared component that
    stayed silent (v0.5.0 criterion 5).

    A metric is unavailable because its evidence never arrived; when the
    target *declares* a component of the producing kind and no span from it
    was observed in this run, the reason should say so — "retriever revealed
    no documents" is actionable in a way "needs a L1 reply" is not. Annotation
    only: hints never change a score, and when the providing component *was*
    observed they stay silent (the absence is then the reply's, not the
    component's).
    """
    target_version = session.get(TargetVersion, run.target_version_id)
    if target_version is None:
        return {}
    declared = list(target_version.declared_components or [])
    if not declared:
        return {}
    # Local import: runs.engine imports this module; runs.architecture does
    # not, but the package must not be pulled in at module import time.
    from tracelab_server.runs.architecture import observed_graph
    from tracelab_server.telemetry.semconv import canonical_kind

    trace_ids = [case.trace_id for case in run.cases if case.trace_id]
    observed_ids = set(observed_graph(session, trace_ids).nodes)
    hints: dict[str, str] = {}
    for metric_id in run.metrics:
        spec = metrics_module.get(metric_id)
        if spec is None:
            continue
        kinds = metrics_module.EVIDENCE_COMPONENT_KINDS.get(spec.evidence, ())
        if not kinds:
            continue
        providing = [
            str(component.get("id"))
            for component in declared
            if canonical_kind(str(component.get("kind") or "")) in kinds
        ]
        if providing and not any(pid in observed_ids for pid in providing):
            names = ", ".join(sorted(set(providing)))
            hints[metric_id] = f" (declared component(s) {names} unobserved in this run)"
    return hints


def coverage(session: Session, run: Run) -> dict[str, Any]:
    """Per-metric counts over a run's cases, plus the measured-only mean."""
    # Conversation-level rows only: coverage counts cases, and per-turn rows
    # (multi-turn detail) would inflate measured/passed per metric.
    rows = list(
        session.scalars(
            select(CaseScore).where(CaseScore.run_id == run.id, CaseScore.turn_index.is_(None))
        )
    )
    per_metric: dict[str, dict[str, Any]] = {}
    for metric_id in run.metrics:
        spec = metrics_module.get(metric_id)
        entry: dict[str, Any] = {
            "metric": metric_id,
            "kind": spec.kind if spec else "deterministic",
            # The version the run actually used (stamped into config at
            # creation), not the live one: after a catalog bump an old run's
            # report must still quote the version its stored scores quote.
            "version": (run.config or {}).get("metricVersion") or metrics_module.METRIC_VERSION,
            "measured": 0,
            "passed": 0,
            "failed": 0,
            "unavailable": 0,
            "reasons": [],
            "mean": None,
            "threshold": spec.default_threshold if spec else None,
        }
        per_metric[metric_id] = entry

    hints = _unobserved_component_hints(session, run)
    values: dict[str, list[float]] = defaultdict(list)
    reasons: dict[str, dict[str, int]] = defaultdict(dict)
    for row in rows:
        bucket = per_metric.get(row.metric)
        if bucket is None:
            continue  # a score whose metric is no longer in the run (should not happen)
        if row.value is None:
            bucket["unavailable"] += 1
            bucket_reason = (row.unavailable_reason or "(no reason)") + hints.get(row.metric, "")
            reasons[row.metric][bucket_reason] = reasons[row.metric].get(bucket_reason, 0) + 1
            continue
        bucket["measured"] += 1
        values[row.metric].append(float(row.value))
        if row.passed:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1

    for metric_id, summary in per_metric.items():
        measured_values = values[metric_id]
        summary["mean"] = metrics_module.mean(measured_values)
        # v0.5.0 statistics: every aggregate carries its sample size and an
        # interval, or honestly says it cannot (null below the estimable n).
        summary["sampleSize"] = summary["measured"]
        summary["ci95"] = metrics_module.mean_ci95(measured_values)
        summary["passRate"] = (
            summary["passed"] / summary["measured"] if summary["measured"] else None
        )
        summary["passRateCi95"] = metrics_module.wilson_interval(
            summary["passed"], summary["measured"]
        )
        summary["reasons"] = [
            {"reason": reason, "cases": count}
            for reason, count in sorted(reasons[metric_id].items(), key=lambda item: -item[1])
        ]
    latencies = [
        float(value)
        for (value,) in session.execute(
            select(RunCase.latency_ms).where(
                RunCase.run_id == run.id, RunCase.latency_ms.is_not(None)
            )
        ).all()
    ]
    reliability = {
        "errorRate": (run.error_cases / run.total_cases if run.total_cases else None),
        "latencyMs": {
            "n": len(latencies),
            "p50": metrics_module.percentile(latencies, 0.50),
            "p95": metrics_module.percentile(latencies, 0.95),
            "max": max(latencies) if latencies else None,
            "mean": metrics_module.mean(latencies),
        },
    }
    return {
        "runId": run.id,
        "status": run.status,
        "level": run.level,
        "totalCases": run.total_cases,
        "completedCases": run.completed_cases,
        "failedCases": run.failed_cases,
        "errorCases": run.error_cases,
        "totalCostUsd": float(run.total_cost_usd or 0),
        "reliability": reliability,
        "metrics": list(per_metric.values()),
    }


def case_to_wire(
    case: RunCase,
    scores: list[CaseScore],
    *,
    span_count: int = 0,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    # Conversation-level row first per metric, then its per-turn rows in order.
    scores = sorted(scores, key=lambda s: (s.metric, s.turn_index is not None, s.turn_index or 0))

    return {
        "id": case.id,
        "lineNo": case.line_no,
        "status": case.status,
        # Dataset tags of the item this case ran, when the caller loaded them
        # (#9 annotation queue filters on these). [] when unknown/unlinked.
        "tags": tags or [],
        # Per case, so a reader knows whether an empty toolCalls list means "none
        # were called" or "none were visible".
        #
        # `level` is the effective level: spans we hold for this case's trace id
        # are stronger evidence than anything a reply can claim, so they lift it to
        # L2. `replyLevel` is what the response itself revealed — the two are
        # reported separately because the difference is the point of the release.
        "level": "L2" if span_count > 0 else (case.level or "L0"),
        "replyLevel": case.level or "L0",
        "traceId": case.trace_id,
        "spanCount": span_count,
        "attempt": case.attempt,
        "input": case.input,
        "expectedOutput": case.expected_output,
        "output": case.output,
        "outputText": case.output_text,
        "toolCalls": case.tool_calls,
        "context": case.context,
        "usage": case.usage,
        "latencyMs": float(case.latency_ms) if case.latency_ms is not None else None,
        "costUsd": float(case.cost_usd) if case.cost_usd is not None else None,
        "errorClass": case.error_class,
        "errorMessage": case.error_message,
        # v0.8.0 multi-turn: the session this case ran under and the
        # transcript the engine drove. null on single-turn cases.
        "sessionId": case.session_id,
        "turns": case.turns,
        "startedAt": iso(case.started_at),
        "finishedAt": iso(case.finished_at),
        "scores": [
            {
                "metric": score.metric,
                "turnIndex": score.turn_index,
                "version": score.metric_version,
                "kind": score.kind,
                "value": float(score.value) if score.value is not None else None,
                "passed": score.passed,
                "threshold": float(score.threshold) if score.threshold is not None else None,
                "reason": score.reason,
                "unavailableReason": score.unavailable_reason,
                "provenance": score.provenance,
            }
            for score in scores
        ],
    }
