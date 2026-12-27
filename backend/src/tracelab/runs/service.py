"""Run orchestration: create, observe, rank, persist.

Runs execute inline in the API process in this release (ADR-0028). That is honest
for datasets of tens of cases and keeps the loop observable end to end without a
worker; the roadmap moves execution to the queue in v0.3.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracelab.audit.service import record
from tracelab.catalog.metrics import CATALOG
from tracelab.core.clock import now
from tracelab.core.errors import ApiError, not_found
from tracelab.core.ids import new_id
from tracelab.datasets.models import DatasetItem, DatasetVersion
from tracelab.datasets.service import items_for_version
from tracelab.runs.executor import CaseExecution, execute_cases, summarise
from tracelab.runs.models import CaseFinding, Run, RunCase, RunScore
from tracelab.runs.ranker import CaseSignal, PeerContext, aggregate, rank_case
from tracelab.targets.models import Target
from tracelab.targets.service import to_spec
from tracelab.tenancy.service import Principal

MAX_METRICS_PER_RUN = 20


@dataclass(frozen=True)
class RunInput:
    name: str
    target_id: str
    dataset_version_id: str
    metrics: list[str]
    config: dict[str, Any]


def create_run(
    session: Session,
    principal: Principal,
    project_id: str,
    payload: RunInput,
    *,
    actor_id: str,
    max_cases: int = 500,
) -> tuple[Run, list[DatasetItem]]:
    if not payload.metrics:
        raise ApiError("invalid_payload", "select at least one metric")
    unknown = [metric for metric in payload.metrics if metric not in CATALOG]
    if unknown:
        raise ApiError(
            "invalid_payload",
            f"unknown metric(s): {sorted(unknown)}",
            issues=[
                {"path": "metrics", "code": "unknown_metric", "message": name} for name in unknown
            ],
        )
    if len(payload.metrics) > MAX_METRICS_PER_RUN:
        raise ApiError("invalid_payload", f"at most {MAX_METRICS_PER_RUN} metrics per run")

    target = session.get(Target, payload.target_id)
    if target is None or target.org_id != principal.org_id or target.project_id != project_id:
        raise not_found("target", payload.target_id)

    version = session.get(DatasetVersion, payload.dataset_version_id)
    if version is None or version.org_id != principal.org_id:
        raise not_found("dataset version", payload.dataset_version_id)

    items = items_for_version(session, version.id)
    if not items:
        raise ApiError("invalid_payload", "the dataset version has no items")
    if len(items) > max_cases:
        raise ApiError(
            "payload_too_large",
            f"this run would execute {len(items)} cases; the inline executor is capped at "
            f"{max_cases} in this release",
        )

    run = Run(
        id=new_id("run"),
        org_id=principal.org_id,
        project_id=project_id,
        target_id=target.id,
        dataset_version_id=version.id,
        name=payload.name,
        status="queued",
        metrics=list(dict.fromkeys(payload.metrics)),
        config=payload.config or {},
        case_count=len(items),
        summary={},
    )
    session.add(run)
    record(
        session,
        org_id=principal.org_id,
        actor_type=principal.actor_type,
        actor_id=actor_id,
        action="run.create",
        resource_type="run",
        resource_id=run.id,
        after={
            "targetId": target.id,
            "datasetVersionId": version.id,
            "metrics": run.metrics,
            "caseCount": len(items),
        },
    )
    session.flush()
    return run, items


def execute_run(
    session: Session,
    run: Run,
    items: list[DatasetItem],
    *,
    timeout_seconds: float,
    concurrency: int = 4,
    http_client: Any = None,
    actor_id: str | None = None,
) -> Run:
    """Observe every case, rank failures, then persist in one transaction."""
    target = session.get(Target, run.target_id)
    if target is None:  # pragma: no cover - guarded by create_run
        raise not_found("target", run.target_id)
    spec = to_spec(target)

    run.status = "running"
    run.started_at = now()
    session.flush()

    executions = execute_cases(
        spec,
        items,
        run.metrics,
        dict(run.config or {}),
        timeout_seconds=timeout_seconds,
        concurrency=concurrency,
        http_client=http_client,
    )

    peers = _peer_context(executions)
    findings_by_case = {
        execution.case_key: rank_case(
            CaseSignal(
                case_key=execution.case_key,
                status=execution.status,
                level=execution.level,
                error_kind=execution.call.kind if execution.call.error else None,
                error_message=(execution.call.error or {}).get("message"),
                http_status=execution.call.http_status,
                latency_ms=execution.call.latency_ms,
                failed_metrics=execution.failed_metrics,
                passed_metrics=execution.passed_metrics,
                unknown_metrics=execution.unknown_metrics,
            ),
            peers,
            dict(run.config or {}),
        )
        for execution in executions
    }

    for execution in executions:
        _persist_case(session, run, target, execution, findings_by_case[execution.case_key])

    summary, mean_score = summarise(executions, run.metrics)
    summary["failedCases"] = peers.failed_cases
    summary["passedCases"] = peers.passed_cases

    run.summary = summary
    run.mean_score = mean_score
    run.passed_count = peers.passed_cases
    run.failed_count = summary["statuses"].get("fail", 0)
    run.error_count = summary["statuses"].get("error", 0)
    run.unknown_count = summary["statuses"].get("unknown", 0)
    run.completed_cases = len(executions)
    run.observability_level = summary["observabilityLevel"]
    run.status = "completed_with_errors" if run.error_count else "completed"
    run.finished_at = now()

    record(
        session,
        org_id=run.org_id,
        actor_type="api_key",
        actor_id=actor_id,
        action="run.complete",
        resource_type="run",
        resource_id=run.id,
        after={
            "status": run.status,
            "passed": run.passed_count,
            "failed": run.failed_count,
            "errors": run.error_count,
            "unknown": run.unknown_count,
            "level": run.observability_level,
        },
    )
    session.flush()
    return run


def _peer_context(executions: list[CaseExecution]) -> PeerContext:
    metric_failures: dict[str, int] = {}
    metric_measured: dict[str, int] = {}
    passed = 0
    for execution in executions:
        if execution.status == "pass":
            passed += 1
        for metric_id, outcome in execution.outcomes.items():
            if outcome.value is None:
                continue
            metric_measured[metric_id] = metric_measured.get(metric_id, 0) + 1
            if outcome.passed is False or outcome.value < 1.0:
                metric_failures[metric_id] = metric_failures.get(metric_id, 0) + 1
    return PeerContext(
        total_cases=len(executions),
        passed_cases=passed,
        failed_cases=len(executions) - passed,
        metric_failures=metric_failures,
        metric_measured=metric_measured,
    )


def _persist_case(
    session: Session, run: Run, target: Target, execution: CaseExecution, findings: list[Any]
) -> None:
    call = execution.call
    evidence = {
        "request": {
            "endpoint": target.endpoint_url,
            "method": target.method,
            "caseId": execution.case_key,
            "input": execution.input_payload.get("input"),
        },
        "response": {
            "kind": call.kind,
            "httpStatus": call.http_status,
            "bodyPreview": call.body_preview,
            "level": call.level,
            "metadataKeys": sorted(
                key for key in ("usage", "toolCalls", "steps") if key in call.envelope
            ),
        },
        "timeline": [
            {"stage": "http_request", "durationMs": call.latency_ms, "kind": call.kind},
        ],
        "observability": {
            "caseLevel": call.level,
            "targetObservedLevel": target.observed_level,
        },
    }

    case = RunCase(
        id=new_id("res"),
        org_id=run.org_id,
        run_id=run.id,
        dataset_item_id=execution.item_id,
        case_key=execution.case_key,
        status=execution.status,
        level=execution.level,
        output=call.output,
        raw_response={"envelope": call.envelope, "bodyPreview": call.body_preview},
        error=call.error,
        latency_ms=call.latency_ms,
        http_status=call.http_status,
        evidence=evidence,
    )
    session.add(case)
    session.flush()

    for metric_id, outcome in execution.outcomes.items():
        session.add(
            RunScore(
                id=new_id("scr"),
                org_id=run.org_id,
                run_case_id=case.id,
                metric_id=metric_id,
                value=outcome.value,
                passed=outcome.passed,
                reason=outcome.reason,
                unavailable_reason=outcome.unavailable_reason,
                required_level=CATALOG[metric_id].requires_level,
            )
        )

    for finding in findings:
        session.add(
            CaseFinding(
                id=new_id("fnd"),
                org_id=run.org_id,
                run_case_id=case.id,
                rank=finding.rank,
                component=finding.component,
                component_kind=finding.component_kind,
                hypothesis=finding.hypothesis,
                confidence=finding.confidence,
                level=finding.level,
                evidence=list(finding.evidence),
            )
        )


# --------------------------------------------------------------------------
# Read models
# --------------------------------------------------------------------------


def get_run(session: Session, principal: Principal, run_id: str) -> Run:
    run = session.get(Run, run_id)
    if run is None or run.org_id != principal.org_id:
        raise not_found("run", run_id)
    return run


def list_runs(
    session: Session, principal: Principal, project_id: str, limit: int = 20
) -> list[Run]:
    stmt = (
        select(Run)
        .where(Run.project_id == project_id, Run.org_id == principal.org_id)
        .order_by(Run.created_at.desc())
        .limit(limit)
    )
    return list(session.execute(stmt).scalars())


def cases_for_run(
    session: Session, run_id: str, status: str | None = None, limit: int = 200
) -> list[RunCase]:
    stmt = select(RunCase).where(RunCase.run_id == run_id)
    if status:
        stmt = stmt.where(RunCase.status == status)
    stmt = stmt.order_by(RunCase.case_key).limit(limit)
    return list(session.execute(stmt).scalars())


def scores_for_case(session: Session, case_id: str) -> list[RunScore]:
    stmt = select(RunScore).where(RunScore.run_case_id == case_id).order_by(RunScore.metric_id)
    return list(session.execute(stmt).scalars())


def findings_for_case(session: Session, case_id: str) -> list[CaseFinding]:
    stmt = select(CaseFinding).where(CaseFinding.run_case_id == case_id).order_by(CaseFinding.rank)
    return list(session.execute(stmt).scalars())


def get_case(session: Session, principal: Principal, run_id: str, case_key: str) -> RunCase:
    stmt = select(RunCase).where(RunCase.run_id == run_id, RunCase.case_key == case_key)
    case = session.execute(stmt).scalar_one_or_none()
    if case is None or case.org_id != principal.org_id:
        raise not_found("case", case_key)
    return case


def run_level_findings(session: Session, run: Run) -> list[dict[str, Any]]:
    """Aggregate stored per-case findings into one ranked list for the run.

    Computed on read from persisted findings, so the run-level view cannot drift
    from the per-case evidence it summarises.
    """
    stmt = (
        select(CaseFinding, RunCase.case_key)
        .join(RunCase, RunCase.id == CaseFinding.run_case_id)
        .where(RunCase.run_id == run.id)
    )
    from tracelab.runs.ranker import Finding

    by_case: dict[str, list[Finding]] = {}
    for finding, case_key in session.execute(stmt).all():
        by_case.setdefault(case_key, []).append(
            Finding(
                rank=finding.rank,
                component=finding.component,
                component_kind=finding.component_kind,
                hypothesis=finding.hypothesis,
                confidence=float(finding.confidence),
                evidence=tuple(dict(item) for item in finding.evidence if isinstance(item, dict)),
                level=finding.level,
            )
        )
    failed_raw = run.summary.get("failedCases", 0) if run.summary else 0
    failed = failed_raw if isinstance(failed_raw, int) else 0
    return [item.as_dict() for item in aggregate(by_case, failed)]


def items_by_id(session: Session, item_ids: Iterable[str]) -> dict[str, DatasetItem]:
    """Load the dataset items behind a page of cases in one query."""
    wanted = sorted(set(item_ids))
    if not wanted:
        return {}
    rows = session.execute(select(DatasetItem).where(DatasetItem.id.in_(wanted))).scalars().all()
    return {item.id: item for item in rows}


def metric_coverage(session: Session, run: Run) -> list[dict[str, Any]]:
    """Per-metric measured / unavailable counts, for the run header."""
    rows = session.execute(
        select(RunScore.metric_id, func.count(RunScore.id), func.count(RunScore.value))
        .where(
            RunScore.org_id == run.org_id,
            RunScore.run_case_id.in_(select(RunCase.id).where(RunCase.run_id == run.id)),
        )
        .group_by(RunScore.metric_id)
        .order_by(RunScore.metric_id)
    ).all()
    coverage: list[dict[str, Any]] = []
    for metric_id, total, measured in rows:
        coverage.append(
            {
                "id": metric_id,
                "total": int(total),
                "measured": int(measured),
                "unavailable": int(total) - int(measured),
                "requiresLevel": CATALOG[metric_id].requires_level,
            }
        )
    return coverage
