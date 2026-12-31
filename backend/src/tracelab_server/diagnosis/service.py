"""From stored rows to a diagnosis wire payload (v0.6.0 stage 2).

The service layer is the only part of diagnosis that touches the database:
it loads one case's rows (case, scores, spans, dataset item) plus the run's
sibling pass totals, builds a :class:`CaseEvidence`, and lets the pure
analyzers speak. Until the model attributor lands (stage 4), diagnoses are
computed live from stored rows and flagged ``stored: false`` — a stored
snapshot, once it exists, is what ``GET`` returns instead.

Nothing here writes: a ``GET`` must be safe to poll, and recomputing pure
analyzers over a run's cases is cheaper than the questions it would raise.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab_server.core.errors import not_found
from tracelab_server.db.models import CaseScore, DatasetItem, Run, RunCase, Span
from tracelab_server.diagnosis import analyzers
from tracelab_server.diagnosis.analyzers import (
    CaseEvidence,
    Finding,
    ScoreEvidence,
    SpanEvidence,
)
from tracelab_server.diagnosis.taxonomy import KINDS

#: metric → (passed siblings, measured siblings) across the whole run.
SiblingTotals = dict[str, tuple[int, int]]


def sibling_totals(session: Session, run_id: str) -> SiblingTotals:
    """Per-metric pass/measure counts over every case score in the run."""
    totals: dict[str, list[int]] = {}
    rows = session.execute(
        select(CaseScore.metric, CaseScore.passed).where(CaseScore.run_id == run_id)
    ).all()
    for metric, passed in rows:
        if passed is None:
            continue
        bucket = totals.setdefault(str(metric), [0, 0])
        bucket[1] += 1
        if passed:
            bucket[0] += 1
    return {metric: (passed, measured) for metric, (passed, measured) in totals.items()}


def _sibling_rates(case: RunCase, totals: SiblingTotals) -> dict[str, float | None]:
    """Pass rate per metric among this case's siblings (itself excluded)."""
    own: dict[str, bool | None] = {score.metric: score.passed for score in case.scores or []}
    rates: dict[str, float | None] = {}
    for metric, (passed_total, measured_total) in totals.items():
        own_passed = own.get(metric)
        self_passed = 1 if own_passed else 0
        self_measured = 1 if own_passed is not None else 0
        siblings_measured = measured_total - self_measured
        rates[metric] = (
            (passed_total - self_passed) / siblings_measured if siblings_measured > 0 else None
        )
    return rates


def _load_spans(session: Session, case: RunCase) -> tuple[SpanEvidence, ...]:
    if not case.trace_id:
        return ()
    rows = session.scalars(
        select(Span).where(Span.trace_id == case.trace_id).order_by(Span.start_time)
    ).all()
    spans: list[SpanEvidence] = []
    for row in rows:
        error_message: str | None = None
        if isinstance(row.error, dict):
            message = row.error.get("message")
            error_message = str(message) if message else None
        spans.append(
            SpanEvidence(
                id=row.id,
                name=row.name,
                type=row.type,
                status=row.status,
                component_id=row.component_id,
                error_message=error_message,
                duration_ms=float(row.duration_ms) if row.duration_ms is not None else None,
                attributes=dict(row.attributes or {}),
            )
        )
    return tuple(spans)


def _expected_tool_names(item: DatasetItem | None) -> tuple[str, ...]:
    names: list[str] = []
    if item is not None:
        for name in item.expected_tools or []:
            if str(name) not in names:
                names.append(str(name))
        for call in item.expected_tool_calls or []:
            call_name = call.get("name") if isinstance(call, dict) else None
            if call_name and str(call_name) not in names:
                names.append(str(call_name))
    return tuple(names)


def load_evidence(session: Session, case: RunCase, totals: SiblingTotals) -> CaseEvidence:
    """Assemble everything the analyzers may look at, from stored rows."""
    item = session.get(DatasetItem, case.dataset_item_id) if case.dataset_item_id else None
    spans = _load_spans(session, case)
    reply_level = (case.level or "L0").upper()
    scores = tuple(
        ScoreEvidence(
            id=score.id,
            metric=score.metric,
            passed=score.passed,
            value=float(score.value) if score.value is not None else None,
            reason=score.reason,
        )
        for score in case.scores or []
    )
    return CaseEvidence(
        case_id=case.id,
        status=case.status,
        error_class=case.error_class,
        error_message=case.error_message,
        level="L2" if spans else reply_level,
        reply_level=reply_level,
        output_text=case.output_text,
        tool_calls=tuple(case.tool_calls or []),
        context=tuple(case.context or []),
        expected_context=tuple(item.expected_context or []) if item is not None else (),
        expected_tool_names=_expected_tool_names(item),
        scores=scores,
        spans=spans,
        sibling_pass_rate=_sibling_rates(case, totals),
    )


def _finding_wire(finding: Finding) -> dict[str, Any]:
    return {
        "kind": finding.kind,
        "cluster": finding.cluster,
        "confidence": finding.confidence,
        "source": finding.source,
        "summary": finding.summary,
        "suggestedCheck": finding.suggested_check,
        "suspects": [
            {
                "component": suspect.component,
                "role": suspect.role,
                "spanIds": list(suspect.span_ids),
            }
            for suspect in finding.suspects
        ],
        "evidence": [{"type": ref.type, "id": ref.id} for ref in finding.evidence],
    }


def case_diagnosis(
    session: Session, run: Run, case: RunCase, totals: SiblingTotals
) -> dict[str, Any]:
    """The wire diagnosis for one case, computed live from stored rows."""
    evidence = load_evidence(session, case, totals)
    result = analyzers.diagnose(evidence)
    return {
        "caseId": case.id,
        "runId": run.id,
        "lineNo": case.line_no,
        "status": case.status,
        "verdict": result.verdict,
        "localisation": result.localisation,
        "level": evidence.level,
        "replyLevel": evidence.reply_level,
        "errorClass": case.error_class,
        "findings": [_finding_wire(finding) for finding in result.findings],
        # Present from day one so the stage-4 attributor fills a shape the
        # UI already knows; empty until then, never absent.
        "modelFindings": [],
        "rejectedClaims": [],
        "missingEvidence": list(result.missing_evidence),
        "stored": False,
    }


def run_diagnosis(session: Session, run: Run) -> dict[str, Any]:
    """Every failed case in the run, diagnosed, plus the cluster roll-up
    the run page groups by. Passing cases produce no finding and no entry
    (criterion 6); unavailable metrics on them live in coverage, not here."""
    cases = list(
        session.scalars(select(RunCase).where(RunCase.run_id == run.id).order_by(RunCase.line_no))
    )
    totals = sibling_totals(session, run.id)
    items: list[dict[str, Any]] = []
    clusters: dict[str, list[str]] = {}
    diagnosed = 0
    inconclusive = 0
    for case in cases:
        wire = case_diagnosis(session, run, case, totals)
        if wire["verdict"] == "passing":
            continue
        items.append(wire)
        if wire["verdict"] == "diagnosed":
            diagnosed += 1
            primary = str(wire["findings"][0]["kind"])
            clusters.setdefault(primary, []).append(case.id)
        else:
            inconclusive += 1
    cluster_rows = [
        {
            "kind": kind,
            "cluster": KINDS[kind].cluster if kind in KINDS else "execution",
            "count": len(case_ids),
            "caseIds": case_ids,
        }
        for kind, case_ids in sorted(clusters.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    ]
    return {
        "runId": run.id,
        "items": items,
        "clusters": cluster_rows,
        "summary": {
            "failedCases": len(items),
            "diagnosed": diagnosed,
            "inconclusive": inconclusive,
        },
    }


def get_case(session: Session, run: Run, case_id: str) -> RunCase:
    """One case of this run, or a 404 that does not leak other runs."""
    case = session.get(RunCase, case_id)
    if case is None or case.run_id != run.id:
        raise not_found("no such case in this run")
    return case


def single_case_diagnosis(session: Session, run: Run, case_id: str) -> dict[str, Any]:
    """The wire diagnosis for one case, passing or not."""
    case = get_case(session, run, case_id)
    totals = sibling_totals(session, run.id)
    return case_diagnosis(session, run, case, totals)
