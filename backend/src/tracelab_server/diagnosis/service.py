"""From stored rows to a diagnosis wire payload (v0.6.0 stages 2 and 4).

The service layer is the only part of diagnosis that touches the database.
Reads load one case's rows (case, scores, spans, dataset item) plus the
run's sibling pass totals, build a :class:`CaseEvidence`, and let the pure
analyzers speak.

Writes are explicit: ``POST /v1/runs/{id}/diagnosis`` snapshots the
deterministic findings, and the per-case model diagnose stores the
attributor's validated findings. A ``GET`` serves the stored snapshot when
one exists (``stored: true``) and computes live otherwise — a poll must
never write, and recomputing pure analyzers is cheaper than the questions
a stale snapshot would raise.

Every write passes the evidence check in :func:`_resolvable`: a finding
whose references do not resolve to stored rows — a span of this case's
trace, a score of this case, the case row itself — is rejected and recorded
on the diagnosis, never inserted (roadmap criterion 1).
"""

from __future__ import annotations

import json
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import ApiError, not_found
from tracelab_server.datasets.service import add_version, canonical_jsonl, items_to_parsed
from tracelab_server.db.models import (
    CaseScore,
    Dataset,
    DatasetItem,
    DatasetVersion,
    Diagnosis,
    DiagnosisEvidence,
    DiagnosisFinding,
    Run,
    RunCase,
    Span,
)
from tracelab_server.diagnosis import analyzers, attributor
from tracelab_server.diagnosis.analyzers import (
    CaseEvidence,
    EvidenceRef,
    Finding,
    ScoreEvidence,
    SpanEvidence,
)
from tracelab_server.diagnosis.analyzers import Diagnosis as AnalyzerDiagnosis
from tracelab_server.diagnosis.taxonomy import KINDS
from tracelab_server.evaluation.judge import JudgeConfig
from tracelab_server.runs import engine
from tracelab_server.tenancy.service import AuthContext

#: metric → (passed siblings, measured siblings) across the whole run.
SiblingTotals = dict[str, tuple[int, int]]


def sibling_totals(session: Session, run_id: str) -> SiblingTotals:
    """Per-metric pass/measure counts over every case score in the run."""
    totals: dict[str, list[int]] = {}
    rows = session.execute(
        select(CaseScore.metric, CaseScore.passed).where(
            CaseScore.run_id == run_id, CaseScore.turn_index.is_(None)
        )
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
                parent_id=row.parent_id,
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
        input_text=_render_input(case.input),
        expected_output=_render_input(case.expected_output),
    )


def _render_input(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, default=str)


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
    """The wire diagnosis for one case: the stored snapshot if the run has
    one, else computed live from stored rows (``stored: false``)."""
    stored = _stored_row(session, case.id)
    if stored is not None:
        return _wire_from_stored(session, run, case, stored)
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
        "attribution": {"status": "not_run", "reason": None, "provenance": None},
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


# ---------------------------------------------------------------------------
# Persistence (stage 4): stored snapshots behind explicit POSTs
# ---------------------------------------------------------------------------


def _stored_row(session: Session, case_id: str) -> Diagnosis | None:
    return session.scalars(select(Diagnosis).where(Diagnosis.run_case_id == case_id)).first()


def _finding_row_wire(
    row: DiagnosisFinding, evidence_rows: list[DiagnosisEvidence]
) -> dict[str, Any]:
    return {
        "kind": row.kind,
        "cluster": row.cluster,
        "confidence": row.confidence,
        "source": row.source,
        "summary": row.summary,
        "suggestedCheck": row.suggested_check,
        "suspects": row.suspects or [],
        "evidence": [{"type": ref.ref_type, "id": ref.ref_id} for ref in evidence_rows],
    }


def _wire_from_stored(session: Session, run: Run, case: RunCase, row: Diagnosis) -> dict[str, Any]:
    """The wire diagnosis from a stored snapshot: deterministic findings in
    rank order, then model findings in theirs.

    Findings and evidence are read with fresh queries rather than through
    the relationship collections: a ``POST`` that just inserted model
    findings in this session must answer with them, and the parent's
    ``findings`` collection is not guaranteed to have caught up.
    """
    finding_rows = list(
        session.scalars(select(DiagnosisFinding).where(DiagnosisFinding.diagnosis_id == row.id))
    )
    evidence_by_finding: dict[str, list[DiagnosisEvidence]] = {}
    if finding_rows:
        evidence_rows = session.scalars(
            select(DiagnosisEvidence).where(
                DiagnosisEvidence.finding_id.in_([f.id for f in finding_rows])
            )
        ).all()
        for evidence_row in evidence_rows:
            evidence_by_finding.setdefault(evidence_row.finding_id, []).append(evidence_row)
    ordered = sorted(finding_rows, key=lambda f: (0 if f.source == "deterministic" else 1, f.rank_))
    deterministic = [
        _finding_row_wire(f, evidence_by_finding.get(f.id, []))
        for f in ordered
        if f.source == "deterministic"
    ]
    model = [
        _finding_row_wire(f, evidence_by_finding.get(f.id, []))
        for f in ordered
        if f.source == "model"
    ]
    findings = deterministic + model
    attributor_provenance = (row.provenance or {}).get("attributor")
    if isinstance(attributor_provenance, dict) and attributor_provenance:
        attribution = {
            "status": "unavailable" if attributor_provenance.get("unavailable") else "completed",
            "reason": attributor_provenance.get("unavailableReason"),
            "provenance": attributor_provenance,
        }
    else:
        attribution = {"status": "not_run", "reason": None, "provenance": None}
    return {
        "caseId": case.id,
        "runId": run.id,
        "lineNo": case.line_no,
        "status": case.status,
        # A model finding backed by resolvable span evidence is a diagnosis
        # even when the deterministic stage had to say inconclusive.
        "verdict": "diagnosed" if findings else row.verdict,
        "localisation": row.localisation,
        "level": row.level,
        "replyLevel": (case.level or "L0").upper(),
        "errorClass": case.error_class,
        "findings": findings,
        "modelFindings": model,
        "rejectedClaims": list(row.rejected_claims or []),
        "attribution": attribution,
        "missingEvidence": [] if findings else list(row.missing_evidence or []),
        "stored": True,
    }


def _resolvable(session: Session, case: RunCase, ref: EvidenceRef) -> bool:
    """Does this reference point at a stored row *of this case*?

    The write-time half of criterion 1: references are checked against the
    case they claim to describe, so a span from another trace (or a score
    from another case) rejects exactly like a nonexistent id.
    """
    if ref.type == "case":
        return ref.id == case.id
    if ref.type == "score":
        score = session.get(CaseScore, ref.id)
        return score is not None and score.run_case_id == case.id
    if ref.type == "span":
        if case.trace_id is None:
            return False
        span = session.get(Span, ref.id)
        return span is not None and span.trace_id == case.trace_id
    return False


def _store_findings(
    session: Session,
    case: RunCase,
    row: Diagnosis,
    findings: tuple[Finding, ...] | list[Finding],
    *,
    source: str,
) -> list[dict[str, Any]]:
    """Insert findings and their evidence rows; reject what does not resolve.

    Returns the rejected claims in the same shape the attributor records, so
    a write-time rejection (which the attributor's own validation should
    already have caught) lands in the same auditable list.
    """
    rejected: list[dict[str, Any]] = []
    for rank, finding in enumerate(findings):
        bad = [ref for ref in finding.evidence if not _resolvable(session, case, ref)]
        if not finding.evidence or bad:
            rejected.append(
                {
                    "kind": finding.kind,
                    "summary": finding.summary,
                    "spanIds": [ref.id for ref in finding.evidence if ref.type == "span"],
                    "reason": (
                        "cites no evidence"
                        if not finding.evidence
                        else "unresolvable evidence: "
                        + ", ".join(f"{ref.type}:{ref.id}" for ref in bad[:3])
                    ),
                }
            )
            continue
        finding_row = DiagnosisFinding(
            id=new_id("diaf"),
            org_id=case.org_id,
            project_id=case.project_id,
            diagnosis_id=row.id,
            kind=finding.kind,
            cluster=finding.cluster,
            confidence=finding.confidence,
            source=source,
            summary=finding.summary,
            suggested_check=finding.suggested_check,
            suspects=[
                {
                    "component": suspect.component,
                    "role": suspect.role,
                    "spanIds": list(suspect.span_ids),
                }
                for suspect in finding.suspects
            ],
            rank_=rank,
        )
        session.add(finding_row)
        for ref in finding.evidence:
            session.add(
                DiagnosisEvidence(
                    id=new_id("diae"),
                    org_id=case.org_id,
                    project_id=case.project_id,
                    finding_id=finding_row.id,
                    ref_type=ref.type,
                    ref_id=ref.id,
                )
            )
    return rejected


def _ensure_deterministic_row(
    session: Session, case: RunCase, ev: CaseEvidence, result: AnalyzerDiagnosis
) -> Diagnosis:
    """Store (or rewrite) the deterministic snapshot for one failed case.

    Model findings already on the row survive a refresh: deterministic
    evidence is recomputed, model claims are the operator's explicit spend
    and are replaced only by running the attributor again.
    """
    row = _stored_row(session, case.id)
    if row is None:
        row = Diagnosis(
            id=new_id("diag"),
            org_id=case.org_id,
            project_id=case.project_id,
            run_id=case.run_id,
            run_case_id=case.id,
            verdict=result.verdict,
            localisation=result.localisation,
            level=ev.level,
            source="deterministic",
            missing_evidence=list(result.missing_evidence),
            rejected_claims=[],
            provenance={},
        )
        session.add(row)
        session.flush()
    else:
        had_model = any(f.source == "model" for f in row.findings)
        row.verdict = result.verdict
        row.localisation = result.localisation
        row.level = ev.level
        row.missing_evidence = list(result.missing_evidence)
        if not had_model:
            row.source = "deterministic"
        for existing in list(row.findings):
            if existing.source == "deterministic":
                session.delete(existing)
        session.flush()
    rejected = _store_findings(session, case, row, result.findings, source="deterministic")
    if rejected:
        row.rejected_claims = [*(row.rejected_claims or []), *rejected]
    return row


def refresh_run(session: Session, run: Run) -> dict[str, Any]:
    """Snapshot deterministic diagnoses for every failed case in the run.

    Cases that now pass (evidence can arrive late, changing a verdict) lose
    any stale snapshot row, so ``GET`` never reports a diagnosis for a case
    the current evidence passes.
    """
    cases = list(
        session.scalars(select(RunCase).where(RunCase.run_id == run.id).order_by(RunCase.line_no))
    )
    totals = sibling_totals(session, run.id)
    for case in cases:
        ev = load_evidence(session, case, totals)
        result = analyzers.diagnose(ev)
        if result.verdict == "passing":
            stale = _stored_row(session, case.id)
            if stale is not None:
                session.delete(stale)
                session.flush()
            continue
        _ensure_deterministic_row(session, case, ev, result)
    session.flush()
    return run_diagnosis(session, run)


def diagnose_case_with_model(
    session: Session, run: Run, case: RunCase, judge_payload: dict[str, Any] | None
) -> dict[str, Any]:
    """Run the model attributor for one case and store its validated claims.

    The deterministic snapshot is refreshed first (so the row exists whatever
    the model says), then model findings replace any previous model findings.
    An unavailable attributor — no key, no spans, model down — still returns
    the deterministic diagnosis with the reason recorded, never an error:
    the model stage is additive by design.
    """
    totals = sibling_totals(session, run.id)
    ev = load_evidence(session, case, totals)
    det = analyzers.diagnose(ev)
    if det.verdict == "passing":
        raise ApiError(
            409,
            {
                "error": "case_passing",
                "message": "this case passed; there is no failure to attribute",
            },
        )
    row = _ensure_deterministic_row(session, case, ev, det)
    config = JudgeConfig.from_wire(judge_payload)
    api_key = (os.environ.get(config.api_key_env) or None) if config.api_key_env else None
    outcome = attributor.attribute(ev, det, config, api_key=api_key)
    for existing in list(row.findings):
        if existing.source == "model":
            session.delete(existing)
    session.flush()
    rejected = list(outcome.rejected_claims)
    if outcome.status == "ok":
        rejected += _store_findings(session, case, row, outcome.findings, source="model")
        row.source = "model"
    # The latest attributor run's rejections replace the previous run's:
    # rejectedClaims always describes the claims just judged.
    row.rejected_claims = rejected
    row.provenance = {
        **(row.provenance or {}),
        "attributor": {**outcome.provenance, "unavailableReason": outcome.reason},
    }
    session.flush()
    return _wire_from_stored(session, run, case, row)


def replay_case(
    session: Session,
    auth: AuthContext,
    run: Run,
    case: RunCase,
    *,
    confirm_side_effects: bool,
) -> Run:
    """Re-execute one case as a new single-case run (v0.6.0 stage 5).

    The replay is a new run, never a mutation: the case's dataset item is
    copied into a fresh version of the same dataset (notes record the
    provenance), and the new run pins the original run's target version,
    metrics, metric parameters, judge configuration and limits. The
    original run's stored evidence is untouched, so a replay answers "does
    it still fail?" without rewriting the record that it failed.

    ``confirm_side_effects`` is the caller's fresh acknowledgement, not the
    original run's: replaying sends real requests again.
    """
    item = session.get(DatasetItem, case.dataset_item_id) if case.dataset_item_id else None
    if item is None:
        raise ApiError(
            409,
            {
                "error": "case_has_no_item",
                "message": (
                    "this case is not linked to a dataset item, so there is "
                    "nothing defined to replay"
                ),
            },
        )
    version = session.get(DatasetVersion, item.dataset_version_id)
    dataset = session.get(Dataset, version.dataset_id) if version is not None else None
    if version is None or dataset is None:  # pragma: no cover - FKs guarantee both
        raise ApiError(
            409,
            {
                "error": "case_has_no_item",
                "message": "this case's dataset item no longer resolves to a dataset",
            },
        )
    content = canonical_jsonl(items_to_parsed([item]))
    new_version = add_version(
        session,
        auth,
        dataset,
        fmt="jsonl",
        content=content,
        notes=f"Replay of case {case.id} from run {run.id} (line {case.line_no})",
    )
    config = run.config or {}
    return engine.create(
        session,
        auth,
        dataset_version_id=new_version.id,
        target_version_id=run.target_version_id,
        metrics=list(run.metrics or []),
        concurrency=run.concurrency,
        retries=run.retries,
        cost_cap_usd=float(run.cost_cap_usd) if run.cost_cap_usd is not None else None,
        confirm_side_effects=confirm_side_effects,
        judge_payload=config.get("judge"),
        metric_params=config.get("metricParams") or {},
    )
