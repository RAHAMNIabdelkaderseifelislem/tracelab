"""Executing a golden dataset against a target.

Split deliberately into two phases:

1. **Observe** (`execute_cases`) - concurrent, network-bound, and free of
   database access. Threads only call the target and evaluate pure metrics.
2. **Persist** (`runs.service.execute_run`) - single-threaded, transactional.

That split keeps SQLAlchemy sessions on one thread and makes the observation
phase deterministic and unit-testable with an injected HTTP client.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from tracelab.catalog.metrics import (
    CATALOG,
    CATALOG_VERSION,
    MetricContext,
    MetricOutcome,
    evaluate_case,
)
from tracelab.core.levels import lowest
from tracelab.datasets.models import DatasetItem
from tracelab.targets import client as target_client

#: Error kinds that mean "no usable answer was obtained".
ERROR_KINDS = frozenset(
    {
        target_client.KIND_TIMEOUT,
        target_client.KIND_TRANSPORT,
        target_client.KIND_AUTH,
        target_client.KIND_RATE_LIMITED,
        target_client.KIND_CLIENT_REJECTED,
        target_client.KIND_SERVER_ERROR,
        target_client.KIND_INVALID_JSON,
        target_client.KIND_EMPTY_RESPONSE,
    }
)


@dataclass(frozen=True)
class CaseExecution:
    case_key: str
    item_id: str
    status: str
    level: str
    call: target_client.TargetCall
    outcomes: dict[str, MetricOutcome]
    input_payload: dict[str, Any]

    @property
    def failed_metrics(self) -> tuple[tuple[str, str | None], ...]:
        return tuple(
            (metric_id, outcome.reason)
            for metric_id, outcome in self.outcomes.items()
            if outcome.value is not None and outcome.passed is False
        )

    @property
    def passed_metrics(self) -> tuple[str, ...]:
        return tuple(
            metric_id
            for metric_id, outcome in self.outcomes.items()
            if outcome.value is not None and outcome.passed is True
        )

    @property
    def unknown_metrics(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (metric_id, outcome.unavailable_reason or "unavailable")
            for metric_id, outcome in self.outcomes.items()
            if outcome.value is None
        )

    @property
    def measured_count(self) -> int:
        return sum(1 for outcome in self.outcomes.values() if outcome.value is not None)


def build_payload(item: DatasetItem) -> dict[str, Any]:
    """The documented request contract for a target (docs/target-contract.md)."""
    return {
        "caseId": item.item_key,
        "input": item.input,
        "metadata": item.metadata_json or {},
    }


def derive_status(execution: CaseExecution) -> str:
    """Three honest outcomes plus 'error'.

    `unknown` exists so that "nothing could be measured" never becomes a pass.
    """
    if execution.call.kind in ERROR_KINDS:
        return "error"
    measured = [outcome for outcome in execution.outcomes.values() if outcome.value is not None]
    if not measured:
        return "unknown"
    # A graded score of 0.97 that still passes its threshold is not a failure:
    # the verdict comes from the metric's own `passed` flag, never from the score.
    if any(outcome.passed is False for outcome in measured):
        return "fail"
    return "pass"


def observe_case(
    spec: target_client.TargetSpec,
    item: DatasetItem,
    metric_ids: list[str],
    config: dict[str, Any],
    *,
    timeout_seconds: float,
    http_client: Any = None,
) -> CaseExecution:
    payload = build_payload(item)
    call = target_client.call_target(
        spec, payload, timeout_seconds=timeout_seconds, client=http_client
    )
    ctx = MetricContext(
        output=call.output,
        expected=item.expected,
        case_metadata=dict(item.metadata_json or {}),
        http_status=call.http_status,
        latency_ms=call.latency_ms,
        level=call.level,
        response_envelope=dict(call.envelope),
        config=config,
    )
    outcomes = evaluate_case(metric_ids, ctx)
    execution = CaseExecution(
        case_key=item.item_key,
        item_id=item.id,
        status="pending",
        level=call.level,
        call=call,
        outcomes=outcomes,
        input_payload=payload,
    )
    return CaseExecution(
        case_key=execution.case_key,
        item_id=execution.item_id,
        status=derive_status(execution),
        level=execution.level,
        call=execution.call,
        outcomes=execution.outcomes,
        input_payload=execution.input_payload,
    )


def execute_cases(
    spec: target_client.TargetSpec,
    items: list[DatasetItem],
    metric_ids: list[str],
    config: dict[str, Any],
    *,
    timeout_seconds: float,
    concurrency: int = 4,
    http_client: Any = None,
) -> list[CaseExecution]:
    """Run every case, preserving dataset order in the result."""
    if not items:
        return []
    if http_client is not None or concurrency <= 1:
        return [
            observe_case(
                spec,
                item,
                metric_ids,
                config,
                timeout_seconds=timeout_seconds,
                http_client=http_client,
            )
            for item in items
        ]
    workers = max(1, min(concurrency, len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(
            pool.map(
                lambda item: observe_case(
                    spec, item, metric_ids, config, timeout_seconds=timeout_seconds
                ),
                items,
            )
        )


def summarise(
    executions: list[CaseExecution],
    metric_ids: list[str],
) -> tuple[dict[str, Any], float | None]:
    """Run summary: counts, per-metric coverage, level, and explicit caveats."""
    measured_values: list[float] = []
    metric_rows: list[dict[str, Any]] = []
    unavailable_reasons: dict[str, set[str]] = {}

    for metric_id in metric_ids:
        spec_metric = CATALOG[metric_id]
        measured = 0
        failed = 0
        passed = 0
        for execution in executions:
            outcome = execution.outcomes[metric_id]
            if outcome.value is None:
                if outcome.unavailable_reason:
                    unavailable_reasons.setdefault(metric_id, set()).add(outcome.unavailable_reason)
                continue
            measured += 1
            measured_values.append(outcome.value)
            if outcome.passed is False or outcome.value < 1.0:
                failed += 1
            else:
                passed += 1
        metric_rows.append(
            {
                "id": metric_id,
                "name": spec_metric.name,
                "requiresLevel": spec_metric.requires_level,
                "measured": measured,
                "passed": passed,
                "failed": failed,
                "unavailable": len(executions) - measured,
            }
        )

    statuses = {"pass": 0, "fail": 0, "error": 0, "unknown": 0}
    level_counts: dict[str, int] = {}
    for execution in executions:
        statuses[execution.status] = statuses.get(execution.status, 0) + 1
        level_counts[execution.level] = level_counts.get(execution.level, 0) + 1

    run_level = lowest([execution.level for execution in executions])
    caveats: list[str] = []
    unavailable_metrics = [
        {
            "id": metric_id,
            "requiredLevel": CATALOG[metric_id].requires_level,
            "reasons": sorted(reasons),
        }
        for metric_id, reasons in sorted(unavailable_reasons.items())
    ]
    l1_unavailable = [
        metric_id
        for metric_id in sorted(unavailable_reasons)
        if CATALOG[metric_id].requires_level != "L0"
    ]
    if l1_unavailable:
        caveats.append(
            f"{len(l1_unavailable)} metric(s) need response metadata (L1) and were unavailable: "
            + ", ".join(l1_unavailable)
            + ". The target returned no usage/toolCalls/steps, so the run is L0."
        )
    if statuses["unknown"]:
        caveats.append(
            f"{statuses['unknown']} case(s) had no measurable metric and are reported as unknown, "
            "not as passes."
        )
    if run_level == "L0":
        caveats.append(
            "Attribution is limited to the target's endpoint, credentials, contract and visible "
            "behaviour: no internal component can be observed at L0."
        )

    mean_score = round(sum(measured_values) / len(measured_values), 5) if measured_values else None
    summary: dict[str, Any] = {
        "statuses": statuses,
        "levelCounts": level_counts,
        "observabilityLevel": run_level,
        "catalogVersion": CATALOG_VERSION,
        "metrics": metric_rows,
        "unavailableMetrics": unavailable_metrics,
        "caveats": caveats,
        "measuredScores": len(measured_values),
    }
    return summary, mean_score
