"""Retention planning and application.

Two operations, deliberately separated:

- :func:`plan` counts the rows an apply *would* delete, per table, without
  touching anything (the dry run).
- :func:`apply` re-plans and deletes exactly those rows, children first so
  the counts the operator approved are the counts that go.

Windows come from the project's :class:`RetentionPolicy` row; a dry-run may
override either window for one planning pass (what-if). ``NULL`` days means
keep forever for that data class. Audit events are never retention targets:
the log of what was deleted must outlive the deletion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.db.models import RetentionPolicy, Score, Span, Trace
from tracelab_server.db.models_eval import (
    Baseline,
    CaseScore,
    Diagnosis,
    DiagnosisEvidence,
    DiagnosisFinding,
    HumanLabel,
    Run,
    RunCase,
)
from tracelab_server.tenancy.service import AuthContext


def get_policy(session: Session, *, auth: AuthContext) -> RetentionPolicy | None:
    return session.scalar(
        select(RetentionPolicy).where(RetentionPolicy.project_id == auth.project_id)
    )


def policy_view(row: RetentionPolicy | None, *, auth: AuthContext) -> dict[str, Any]:
    return {
        "projectId": auth.project_id,
        "configured": row is not None,
        "tracesDays": row.traces_days if row else None,
        "runsDays": row.runs_days if row else None,
        "updatedBy": row.updated_by if row else None,
        "updatedAt": row.updated_at.isoformat() if row and row.updated_at else None,
    }


def set_policy(
    session: Session,
    *,
    auth: AuthContext,
    traces_days: int | None,
    runs_days: int | None,
) -> RetentionPolicy:
    """Upsert the project's policy. ``None`` clears that window (keep forever)."""
    row = get_policy(session, auth=auth)
    if row is None:
        row = RetentionPolicy(
            id=new_id("ret"),
            org_id=auth.org_id,
            project_id=auth.project_id,
            traces_days=traces_days,
            runs_days=runs_days,
            updated_by=auth.actor_id,
        )
        session.add(row)
    else:
        row.traces_days = traces_days
        row.runs_days = runs_days
        row.updated_by = auth.actor_id
    session.flush()
    return row


def _cutoff(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


def _count(session: Session, stmt: Any) -> int:
    return int(session.scalar(stmt) or 0)


def plan(
    session: Session,
    *,
    auth: AuthContext,
    traces_days: int | None,
    runs_days: int | None,
) -> dict[str, Any]:
    """Count deletable rows per table. Deletes nothing."""
    counts: dict[str, Any] = {
        "tracesDays": traces_days,
        "runsDays": runs_days,
        "traces": 0,
        "spans": 0,
        "scores": 0,
        "runs": 0,
        "runCases": 0,
        "caseScores": 0,
        "humanLabels": 0,
        "diagnoses": 0,
        "diagnosisFindings": 0,
        "diagnosisEvidence": 0,
        "baselines": 0,
    }
    if traces_days is not None:
        cutoff = _cutoff(traces_days)
        old_traces = session.scalars(
            select(Trace.id).where(Trace.project_id == auth.project_id, Trace.timestamp < cutoff)
        ).all()
        counts["traces"] = len(old_traces)
        if old_traces:
            counts["spans"] = _count(
                session,
                select(func.count()).select_from(Span).where(Span.trace_id.in_(old_traces)),
            )
            counts["scores"] = _count(
                session,
                select(func.count()).select_from(Score).where(Score.trace_id.in_(old_traces)),
            )
    if runs_days is not None:
        cutoff = _cutoff(runs_days)
        old_runs = session.scalars(
            select(Run.id).where(Run.project_id == auth.project_id, Run.created_at < cutoff)
        ).all()
        counts["runs"] = len(old_runs)
        if old_runs:
            cases = session.scalars(select(RunCase.id).where(RunCase.run_id.in_(old_runs))).all()
            counts["runCases"] = len(cases)
            if cases:
                counts["caseScores"] = _count(
                    session,
                    select(func.count())
                    .select_from(CaseScore)
                    .where(CaseScore.run_case_id.in_(cases)),
                )
                counts["humanLabels"] = _count(
                    session,
                    select(func.count())
                    .select_from(HumanLabel)
                    .where(HumanLabel.run_case_id.in_(cases)),
                )
            diagnoses = session.scalars(
                select(Diagnosis.id).where(Diagnosis.run_id.in_(old_runs))
            ).all()
            counts["diagnoses"] = len(diagnoses)
            if diagnoses:
                findings = session.scalars(
                    select(DiagnosisFinding.id).where(DiagnosisFinding.diagnosis_id.in_(diagnoses))
                ).all()
                counts["diagnosisFindings"] = len(findings)
                if findings:
                    counts["diagnosisEvidence"] = _count(
                        session,
                        select(func.count())
                        .select_from(DiagnosisEvidence)
                        .where(DiagnosisEvidence.finding_id.in_(findings)),
                    )
            counts["baselines"] = _count(
                session,
                select(func.count()).select_from(Baseline).where(Baseline.run_id.in_(old_runs)),
            )
    counts["total"] = sum(
        counts[key]
        for key in (
            "traces",
            "spans",
            "scores",
            "runs",
            "runCases",
            "caseScores",
            "humanLabels",
            "diagnoses",
            "diagnosisFindings",
            "diagnosisEvidence",
            "baselines",
        )
    )
    return counts


def apply(
    session: Session,
    *,
    auth: AuthContext,
    traces_days: int | None,
    runs_days: int | None,
) -> dict[str, Any]:
    """Delete exactly what :func:`plan` counted, children first.

    Returns the plan that was executed (counts are pre-delete, so the
    response — and the audit trail around it — says what went away).
    """
    planned = plan(session, auth=auth, traces_days=traces_days, runs_days=runs_days)
    if traces_days is not None and planned["traces"]:
        cutoff = _cutoff(traces_days)
        old_traces = session.scalars(
            select(Trace.id).where(Trace.project_id == auth.project_id, Trace.timestamp < cutoff)
        ).all()
        session.execute(delete(Span).where(Span.trace_id.in_(old_traces)))
        session.execute(delete(Score).where(Score.trace_id.in_(old_traces)))
        session.execute(delete(Trace).where(Trace.id.in_(old_traces)))
    if runs_days is not None and planned["runs"]:
        cutoff = _cutoff(runs_days)
        old_runs = session.scalars(
            select(Run.id).where(Run.project_id == auth.project_id, Run.created_at < cutoff)
        ).all()
        cases = session.scalars(select(RunCase.id).where(RunCase.run_id.in_(old_runs))).all()
        diagnoses = session.scalars(
            select(Diagnosis.id).where(Diagnosis.run_id.in_(old_runs))
        ).all()
        findings = (
            session.scalars(
                select(DiagnosisFinding.id).where(DiagnosisFinding.diagnosis_id.in_(diagnoses))
            ).all()
            if diagnoses
            else []
        )
        if findings:
            session.execute(
                delete(DiagnosisEvidence).where(DiagnosisEvidence.finding_id.in_(findings))
            )
            session.execute(delete(DiagnosisFinding).where(DiagnosisFinding.id.in_(findings)))
        if diagnoses:
            session.execute(delete(Diagnosis).where(Diagnosis.id.in_(diagnoses)))
        if cases:
            session.execute(delete(HumanLabel).where(HumanLabel.run_case_id.in_(cases)))
            session.execute(delete(CaseScore).where(CaseScore.run_case_id.in_(cases)))
            session.execute(delete(RunCase).where(RunCase.id.in_(cases)))
        session.execute(delete(Baseline).where(Baseline.run_id.in_(old_runs)))
        session.execute(delete(Run).where(Run.id.in_(old_runs)))
    session.flush()
    return planned
