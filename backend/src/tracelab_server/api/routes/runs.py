"""Run endpoints: start, watch, cancel, read cases, read the metric catalog.

``POST /v1/runs`` answers ``202`` with the run row and starts the engine in a
background thread. Everything a client needs to follow progress is on that row, so
polling is one cheap read (`GET /v1/runs/{id}`) rather than a stream, and a client
that reloads the page mid-run loses nothing.

Two responses are worth knowing about:

* ``400 confirmation_required`` — the target is not a sandbox and the caller did not
  say it understood. The message is the warning itself, not "bad request".
* ``400 judge_not_configured`` — a model-graded metric was asked for while no judge
  key exists. Refusing at creation beats 200 cases of "unavailable" that look like
  the target's fault.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import HumanLabelRequest, MetricPublishRequest, RunCreate
from tracelab_server.db.models import DatasetItem, RunCase
from tracelab_server.evaluation import calibration, catalog
from tracelab_server.evaluation import metrics as metrics_module
from tracelab_server.evaluation import service as scoring
from tracelab_server.runs import architecture, comparison, engine, evidence

router = APIRouter()


@router.get("/v1/metrics")
def list_metrics() -> dict[str, Any]:
    """The metric catalog: what this build can score, and what each one needs."""
    return {"version": metrics_module.METRIC_VERSION, "items": metrics_module.describe()}


@router.post("/v1/metrics/versions", status_code=201)
def publish_metric_versions(
    payload: MetricPublishRequest, session: DbSession, auth: Auth
) -> dict[str, Any]:
    """Pin the metric catalog so a version string cannot quietly change meaning.

    Safe to call repeatedly: an unchanged implementation reports ``alreadyPinned``,
    a changed one is a 409 naming both fingerprints. See
    :mod:`tracelab_server.evaluation.catalog` for why this is explicit rather than
    automatic at boot.
    """
    del auth  # the catalog is global; the key only gates who may pin it
    result = catalog.publish(session, metric_ids=payload.metric_ids or None)
    session.commit()
    return {
        "version": metrics_module.METRIC_VERSION,
        "created": result["created"],
        "alreadyPinned": result["alreadyPinned"],
    }


@router.get("/v1/metrics/versions")
def list_metric_versions(session: DbSession, auth: Auth) -> dict[str, Any]:
    del auth
    return {"items": catalog.pinned(session)}


@router.post("/v1/runs", status_code=202)
def create_run(payload: RunCreate, session: DbSession, auth: Auth) -> JSONResponse:
    run = engine.create(
        session,
        auth,
        dataset_version_id=payload.dataset_version_id,
        target_version_id=payload.target_version_id,
        metrics=payload.metrics,
        concurrency=payload.concurrency,
        retries=payload.retries,
        cost_cap_usd=payload.cost_cap_usd,
        confirm_side_effects=payload.confirm_side_effects,
        judge_payload=payload.judge,
        metric_params=payload.metric_params,
        split=payload.split,
        user_simulator=payload.user_simulator,
    )
    body = engine.to_wire(session, run)
    if (run.config or {}).get("targetEnvironment") != "sandbox":
        # The acknowledgement is recorded; the warning is still returned so a UI
        # can keep showing what was acknowledged instead of forgetting it.
        body["warning"] = engine.SIDE_EFFECT_WARNING
    else:
        body["warning"] = None
    session.commit()
    engine.start(run.id)
    return JSONResponse(status_code=202, content=body)


@router.get("/v1/runs")
def list_runs(
    session: DbSession,
    auth: Auth,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    from tracelab_server.db.models import Run

    rows = list(
        session.scalars(
            select(Run)
            .where(Run.project_id == auth.project_id, Run.org_id == auth.org_id)
            .order_by(Run.created_at.desc())
            .limit(limit)
        )
    )
    return {"items": [engine.to_wire(session, row) for row in rows]}


@router.get("/v1/runs/{run_id}")
def get_run(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    body = engine.to_wire(session, run)
    body["coverage"] = scoring.coverage(session, run)
    body["reliability"] = body["coverage"].get("reliability")
    return body


@router.post("/v1/runs/{run_id}/cancel")
def cancel_run(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    return engine.to_wire(session, engine.cancel(session, run))


@router.get("/v1/runs/{run_id}/cases")
def list_cases(
    run_id: str,
    session: DbSession,
    auth: Auth,
    status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Cases with their scores.

    Self-contained on purpose (PR-M19-13): input, expected, output, error class,
    latency and every per-metric outcome come back in one read, because judging a
    failure is exactly when an operator has the least patience for a second request.
    """
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    query = select(RunCase).where(RunCase.run_id == run.id)
    if status:
        query = query.where(RunCase.status == status)
    query = query.order_by(RunCase.line_no).offset(offset).limit(limit)
    cases = list(session.scalars(query))
    # One grouped query for the whole page rather than one per case: the span
    # count is what turns a case from "the reply said so" into "here is the trace".
    counts = evidence.case_span_counts(session, cases)
    # Dataset tags ride along for the annotation queue's tag filter (#9):
    # one batched read for the page, keyed by the items these cases ran.
    item_ids = {case.dataset_item_id for case in cases if case.dataset_item_id}
    tags_by_item: dict[str, list[str]] = {}
    if item_ids:
        for item_id, tags in session.execute(
            select(DatasetItem.id, DatasetItem.tags).where(DatasetItem.id.in_(item_ids))
        ).all():
            tags_by_item[item_id] = list(tags or [])
    items = []
    for case in cases:
        scores = list(case.scores) if case.scores is not None else []
        items.append(
            scoring.case_to_wire(
                case,
                scores,
                span_count=counts.get(case.id, 0),
                tags=tags_by_item.get(case.dataset_item_id or "", []),
            )
        )
    return {
        "items": items,
        "total": run.total_cases,
        "offset": offset,
        "limit": limit,
    }


@router.put("/v1/runs/{run_id}/cases/{case_id}/labels/{metric}")
def set_human_label(
    run_id: str,
    case_id: str,
    metric: str,
    payload: HumanLabelRequest,
    session: DbSession,
    auth: Auth,
) -> dict[str, Any]:
    """Record (or replace) a human score for calibration of this run's scores."""
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    row = calibration.set_label(
        session,
        auth=auth,
        run=run,
        case_id=case_id,
        metric=metric,
        label=payload.label,
        labeler=payload.labeler,
        note=payload.note,
    )
    session.commit()
    return calibration.label_to_wire(row)


@router.get("/v1/runs/{run_id}/labels")
def list_human_labels(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Every human label recorded against this run."""
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    return {
        "runId": run.id,
        "items": [calibration.label_to_wire(row) for row in calibration.list_labels(session, run)],
    }


@router.get("/v1/runs/{run_id}/calibration")
def run_calibration(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Stored scores vs human labels, per metric and judge configuration."""
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    return calibration.calibration_report(session, run)


@router.get("/v1/runs/{run_id}/architecture")
def run_architecture(
    run_id: str,
    session: DbSession,
    auth: Auth,
    history: Annotated[int, Query(ge=0, le=50)] = 10,
) -> dict[str, Any]:
    """The declared architecture against the one this run actually exhibited.

    Built from spans, so a declared component with no span is *missing* — the third
    acceptance criterion of the release: a missing span is a coverage gap, and the
    gap has to be named rather than inferred from an empty box in a diagram.

    ``history`` bounds how many earlier runs of the same target are consulted to
    tell "never observed at all" from "observed before, not in this run". Bounded
    because this is a diagnostic endpoint, not a report a dashboard polls at 10 Hz.
    """
    from tracelab_server.db.models import Run, RunCase, TargetVersion

    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    version = session.get(TargetVersion, run.target_version_id)
    cases = list(session.scalars(select(RunCase).where(RunCase.run_id == run.id)))
    trace_ids = architecture.group_trace_ids_by_case(session, cases)
    observed = architecture.observed_graph(session, trace_ids)

    seen_elsewhere: set[str] = set()
    if history and version is not None:
        sibling_versions = list(
            session.scalars(
                select(TargetVersion.id).where(TargetVersion.target_id == version.target_id)
            )
        )
        earlier_runs = list(
            session.scalars(
                select(Run.id)
                .where(
                    Run.target_version_id.in_(sibling_versions),
                    Run.id != run.id,
                )
                .order_by(Run.created_at.desc())
                .limit(history)
            )
        )
        if earlier_runs:
            earlier_cases = list(
                session.scalars(select(RunCase).where(RunCase.run_id.in_(earlier_runs)))
            )
            seen_elsewhere = architecture.ever_observed(
                session, architecture.group_trace_ids_by_case(session, earlier_cases)
            )

    report = architecture.compare(
        observed,
        declared_components=list(version.declared_components or []) if version else [],
        declared_edges=list(version.declared_edges or []) if version else [],
        seen_elsewhere=seen_elsewhere,
    )
    return {
        "runId": run.id,
        "targetId": version.target_id if version else None,
        "targetVersion": version.version if version else None,
        "traceIds": trace_ids,
        **report,
    }


@router.get("/v1/runs/{candidate_id}/comparison")
def compare_runs(
    candidate_id: str,
    session: DbSession,
    auth: Auth,
    baseline: Annotated[str, Query(min_length=1)],
) -> dict[str, Any]:
    """What changed between the baseline run and this candidate (v0.7.0).

    Metric deltas, per-case transitions, architecture changes and
    cross-run localisation (systematic vs case-specific). Computed live
    from stored rows — a comparison is a view, never a stored artefact.
    """
    return comparison.compare(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        baseline_run_id=baseline,
        candidate_run_id=candidate_id,
    )
