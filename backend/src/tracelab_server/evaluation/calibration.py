"""Judge calibration: human labels against stored scores (v0.5.0 stage E).

A judge score nobody checked is an opinion with a decimal point. This module
stores what a person scored each case (``human_labels``) and reports, per
metric *and per judge configuration*, how the stored scores compare: mean
absolute error, bias, correlation, and pass/fail agreement (with Cohen's
kappa). Grouping by judge configuration matters: a calibration that mixes
two models or two rubrics describes neither.

Reports are computed from stored rows only — labels joined to the scores
that were measured. A label on a case whose score was unavailable is counted
(``labelled``) but cannot pair, and is never silently dropped from the
denominator a reader would assume.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import invalid_payload, not_found
from tracelab_server.db.models import CaseScore, HumanLabel, Run, RunCase
from tracelab_server.evaluation import metrics as metrics_module
from tracelab_server.tenancy.service import AuthContext


def set_label(
    session: Session,
    *,
    auth: AuthContext,
    run: Run,
    case_id: str,
    metric: str,
    label: float,
    labeler: str | None,
    note: str | None,
) -> HumanLabel:
    """Record (or replace) a human score for one case under one metric."""
    if metrics_module.get(metric) is None:
        raise invalid_payload([{"path": "metric", "message": f"Unknown metric {metric!r}"}])
    case = session.scalar(
        select(RunCase).where(
            RunCase.id == case_id,
            RunCase.run_id == run.id,
            RunCase.org_id == auth.org_id,
            RunCase.project_id == auth.project_id,
        )
    )
    if case is None:
        raise not_found(f"No case {case_id} in run {run.id}")
    existing = session.scalar(
        select(HumanLabel).where(HumanLabel.run_case_id == case_id, HumanLabel.metric == metric)
    )
    if existing is None:
        existing = HumanLabel(
            id=new_id("hlb"),
            run_id=run.id,
            run_case_id=case_id,
            org_id=auth.org_id,
            project_id=auth.project_id,
            metric=metric,
            label=label,
            labeler=labeler,
            note=note,
        )
        session.add(existing)
    else:
        existing.label = label
        existing.labeler = labeler
        existing.note = note
    session.flush()
    return existing


def list_labels(session: Session, run: Run) -> list[HumanLabel]:
    return list(
        session.scalars(
            select(HumanLabel)
            .where(HumanLabel.run_id == run.id)
            .order_by(HumanLabel.run_case_id, HumanLabel.metric)
        ).all()
    )


def label_to_wire(row: HumanLabel) -> dict[str, Any]:
    def iso(value: Any) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    return {
        "id": row.id,
        "runId": row.run_id,
        "runCaseId": row.run_case_id,
        "metric": row.metric,
        "label": float(row.label),
        "labeler": row.labeler,
        "note": row.note,
        "createdAt": iso(row.created_at),
        "updatedAt": iso(row.updated_at),
    }


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson correlation; ``None`` below n=2 or when either side is constant
    (a correlation with a constant is undefined, not 0 or 1)."""
    n = len(xs)
    if n < 2:
        return None
    mean_x = math.fsum(xs) / n
    mean_y = math.fsum(ys) / n
    sxx = math.fsum((x - mean_x) ** 2 for x in xs)
    syy = math.fsum((y - mean_y) ** 2 for y in ys)
    if sxx == 0.0 or syy == 0.0:
        return None
    sxy = math.fsum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return sxy / math.sqrt(sxx * syy)


def cohens_kappa(judge_passed: list[bool], human_passed: list[bool]) -> float | None:
    """Cohen's kappa for binary pass/fail agreement; ``None`` when chance
    agreement is total (``pe == 1``: both sides single-classed), because the
    ratio is then 0/0 — agreement is perfect and kappa is still meaningless."""
    n = len(judge_passed)
    if n == 0:
        return None
    agree = sum(1 for j, h in zip(judge_passed, human_passed, strict=True) if j == h)
    po = agree / n
    judge_pos = sum(judge_passed) / n
    human_pos = sum(human_passed) / n
    pe = judge_pos * human_pos + (1 - judge_pos) * (1 - human_pos)
    if pe >= 1.0:
        return None
    return (po - pe) / (1 - pe)


def calibration_report(session: Session, run: Run) -> dict[str, Any]:
    """Per (metric, judge configuration): how stored scores match human labels."""
    labels = list_labels(session, run)
    if not labels:
        return {"runId": run.id, "metrics": []}

    # Conversation-level rows only (turn_index IS NULL): per-turn scores are
    # detail, and a (case, metric) key collision would pair a human label
    # against whichever turn happened to be written last.
    scores = {
        (row.run_case_id, row.metric): row
        for row in session.scalars(
            select(CaseScore).where(
                CaseScore.run_id == run.id, CaseScore.turn_index.is_(None)
            )
        ).all()
    }

    labelled_per_metric: dict[str, int] = defaultdict(int)
    groups: dict[tuple[str, Any, Any], dict[str, Any]] = {}
    for row in labels:
        labelled_per_metric[row.metric] += 1
        score = scores.get((row.run_case_id, row.metric))
        if score is None or score.value is None:
            continue  # counted in `labelled`, cannot pair
        provenance = score.provenance or {}
        key = (row.metric, provenance.get("model"), provenance.get("promptVersion"))
        group = groups.setdefault(
            key,
            {
                "metric": row.metric,
                "kind": score.kind,
                "model": provenance.get("model"),
                "promptVersion": provenance.get("promptVersion"),
                "rubricHashes": set(),
                "judge": [],
                "human": [],
                "judgePassed": [],
                "humanPassed": [],
            },
        )
        if provenance.get("rubricHash"):
            group["rubricHashes"].add(str(provenance["rubricHash"]))
        spec = metrics_module.get(row.metric)
        threshold = (
            float(score.threshold)
            if score.threshold is not None
            else (spec.default_threshold if spec else 1.0)
        )
        human = float(row.label)
        group["judge"].append(float(score.value))
        group["human"].append(human)
        group["judgePassed"].append(bool(score.passed))
        group["humanPassed"].append(human >= threshold)

    entries: list[dict[str, Any]] = []
    for (metric, _model, _pv), group in sorted(
        groups.items(), key=lambda item: (item[0][0], str(item[0][1]), str(item[0][2]))
    ):
        judge_values: list[float] = group["judge"]
        human_values: list[float] = group["human"]
        n = len(judge_values)
        entries.append(
            {
                "metric": metric,
                "kind": group["kind"],
                "model": group["model"],
                "promptVersion": group["promptVersion"],
                "rubricHashes": sorted(group["rubricHashes"]),
                "labelled": labelled_per_metric[metric],
                "paired": n,
                "mae": math.fsum(
                    abs(j - h) for j, h in zip(judge_values, human_values, strict=True)
                )
                / n,
                "bias": math.fsum(j - h for j, h in zip(judge_values, human_values, strict=True))
                / n,
                "pearson": pearson(judge_values, human_values),
                "agreement": (
                    sum(
                        1
                        for j, h in zip(group["judgePassed"], group["humanPassed"], strict=True)
                        if j == h
                    )
                    / n
                ),
                "kappa": cohens_kappa(group["judgePassed"], group["humanPassed"]),
            }
        )
    # Metrics labelled but with no measured score at all still appear, honestly empty.
    grouped_metrics = {entry["metric"] for entry in entries}
    for metric, count in labelled_per_metric.items():
        if metric not in grouped_metrics:
            spec = metrics_module.get(metric)
            entries.append(
                {
                    "metric": metric,
                    "kind": spec.kind if spec else None,
                    "model": None,
                    "promptVersion": None,
                    "rubricHashes": [],
                    "labelled": count,
                    "paired": 0,
                    "mae": None,
                    "bias": None,
                    "pearson": None,
                    "agreement": None,
                    "kappa": None,
                }
            )
    return {"runId": run.id, "metrics": entries}
