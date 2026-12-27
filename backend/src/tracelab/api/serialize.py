"""ORM to response mapping.

Explicit mapping rather than returning ORM objects: it is the only way to
guarantee that internal columns (`org_id`, `key_hash`, `secret_ref` values) can
never leak into a response (ADR-0008).
"""

from __future__ import annotations

from typing import Any

from tracelab.core.clock import iso
from tracelab.datasets.models import DatasetItem
from tracelab.runs.models import CaseFinding, Run, RunCase, RunScore
from tracelab.targets.models import Target, TargetProbe


def target_probe_read(probe: TargetProbe | None) -> dict[str, Any] | None:
    if probe is None:
        return None
    evidence = dict(probe.evidence or {})
    return {
        "id": probe.id,
        "ok": probe.ok,
        "httpStatus": probe.http_status,
        "latencyMs": float(probe.latency_ms) if probe.latency_ms is not None else None,
        "level": probe.level,
        "kind": evidence.get("kind"),
        "error": probe.error,
        "createdAt": iso(probe.created_at),
    }


def target_read(target: Target, probe: TargetProbe | None = None) -> dict[str, Any]:
    return {
        "id": target.id,
        "name": target.name,
        "endpointUrl": target.endpoint_url,
        "method": target.method,
        "authMode": target.auth_mode,
        "authHeader": target.auth_header,
        "secretRef": target.secret_ref,
        "architecture": target.architecture or {},
        "responseConfig": target.response_config or {},
        "declaredLevel": target.declared_level,
        "observedLevel": target.observed_level,
        "createdAt": iso(target.created_at),
        "lastProbe": target_probe_read(probe),
    }


def run_read(run: Run, target_name: str | None = None) -> dict[str, Any]:
    return {
        "id": run.id,
        "name": run.name,
        "status": run.status,
        "observabilityLevel": run.observability_level,
        "targetId": run.target_id,
        "targetName": target_name,
        "datasetVersionId": run.dataset_version_id,
        "metrics": list(run.metrics or []),
        "caseCount": run.case_count,
        "passedCount": run.passed_count,
        "failedCount": run.failed_count,
        "errorCount": run.error_count,
        "unknownCount": run.unknown_count,
        "meanScore": float(run.mean_score) if run.mean_score is not None else None,
        "summary": run.summary or {},
        "createdAt": iso(run.created_at),
        "startedAt": iso(run.started_at) if run.started_at else None,
        "finishedAt": iso(run.finished_at) if run.finished_at else None,
    }


def score_read(score: RunScore) -> dict[str, Any]:
    return {
        "metricId": score.metric_id,
        "value": float(score.value) if score.value is not None else None,
        "passed": score.passed,
        "reason": score.reason,
        "unavailableReason": score.unavailable_reason,
        "requiredLevel": score.required_level,
    }


def finding_read(finding: CaseFinding) -> dict[str, Any]:
    return {
        "rank": finding.rank,
        "component": finding.component,
        "componentKind": finding.component_kind,
        "hypothesis": finding.hypothesis,
        "confidence": float(finding.confidence),
        "level": finding.level,
        "evidence": list(finding.evidence or []),
    }


def _recorded_input(case: RunCase) -> Any:
    """The input as it was sent, taken from the case evidence."""
    evidence = case.evidence or {}
    request = evidence.get("request")
    if isinstance(request, dict):
        return request.get("input")
    return None


def case_read(
    case: RunCase,
    scores: list[RunScore],
    findings: list[CaseFinding],
    item: DatasetItem | None = None,
) -> dict[str, Any]:
    """One executed case.

    `input` and `expected` are read from the immutable dataset item the case
    points at, so the answer can be judged without a second request; the run row
    itself stores only what happened.
    """
    return {
        "caseKey": case.case_key,
        "status": case.status,
        "level": case.level,
        "httpStatus": case.http_status,
        "latencyMs": float(case.latency_ms) if case.latency_ms is not None else None,
        "input": item.input if item is not None else _recorded_input(case),
        "expected": item.expected if item is not None else None,
        "output": case.output,
        "error": case.error,
        "evidence": case.evidence or {},
        "scores": [score_read(score) for score in scores],
        "findings": [finding_read(finding) for finding in findings],
    }
