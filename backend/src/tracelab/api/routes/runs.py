"""Runs: execute a golden dataset against a target, and read the evidence."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import select

from tracelab.api.deps import CurrentPrincipal, CurrentProject, DbSession
from tracelab.api.schemas import (
    CaseRead,
    RunCreate,
    RunDetailResponse,
    RunListResponse,
    RunRead,
)
from tracelab.api.serialize import case_read, run_read
from tracelab.runs import service as run_service
from tracelab.targets.models import Target
from tracelab.targets.service import get_target

router = APIRouter(prefix="/v1/runs", tags=["runs"])


@router.post(
    "",
    response_model=RunRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create and execute a run (inline in v0.2)",
)
def create_and_execute(
    payload: RunCreate,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    project: CurrentProject,
) -> dict[str, object]:
    principal.require("write")
    settings = request.app.state.settings
    config = {
        key: value
        for key, value in {
            "latencyBudgetMs": payload.config.latency_budget_ms,
            "tokenBudget": payload.config.token_budget,
            "timeoutSeconds": payload.config.timeout_seconds,
        }.items()
        if value is not None
    }
    run, items = run_service.create_run(
        session,
        principal,
        project.id,
        run_service.RunInput(
            name=payload.name,
            target_id=payload.target_id,
            dataset_version_id=payload.dataset_version_id,
            metrics=payload.metrics,
            config=config,
        ),
        actor_id=principal.key_id,
        max_cases=request.app.state.settings.max_cases_per_run,
    )
    run_service.execute_run(
        session,
        run,
        items,
        timeout_seconds=float(config.get("timeoutSeconds", settings.target_timeout_seconds)),
        concurrency=settings.run_concurrency,
        http_client=request.app.state.http_client,
        actor_id=principal.key_id,
    )
    target = get_target(session, principal, run.target_id)
    return run_read(run, target.name)


@router.get("", response_model=RunListResponse)
def list_runs(
    session: DbSession,
    principal: CurrentPrincipal,
    project: CurrentProject,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, object]:
    principal.require("read")
    runs = run_service.list_runs(session, principal, project.id, limit)
    target_ids = {run.target_id for run in runs}
    names: dict[str, str] = {}
    if target_ids:
        rows = session.execute(
            select(Target.id, Target.name).where(Target.id.in_(target_ids))
        ).all()
        names = {row.id: row.name for row in rows}
    return {
        "items": [run_read(run, names.get(run.target_id)) for run in runs],
        "nextCursor": None,
    }


@router.get("/{run_id}", response_model=RunDetailResponse)
def run_detail(
    run_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
    case_limit: int = Query(default=200, ge=1, le=1000),
    only_failing: bool = Query(default=False),
) -> dict[str, object]:
    principal.require("read")
    run = run_service.get_run(session, principal, run_id)
    cases = run_service.cases_for_run(
        session, run.id, status="fail" if only_failing else None, limit=case_limit
    )
    items = run_service.items_by_id(session, [case.dataset_item_id for case in cases])
    case_payload = [
        case_read(
            case,
            run_service.scores_for_case(session, case.id),
            run_service.findings_for_case(session, case.id),
            item=items.get(case.dataset_item_id),
        )
        for case in cases
    ]
    return {
        "run": run_read(run),
        "metricCoverage": run_service.metric_coverage(session, run),
        "likelyFaults": run_service.run_level_findings(session, run),
        "cases": case_payload,
    }


@router.get("/{run_id}/cases/{case_key}", response_model=CaseRead)
def case_detail(
    run_id: str, case_key: str, session: DbSession, principal: CurrentPrincipal
) -> dict[str, object]:
    principal.require("read")
    run = run_service.get_run(session, principal, run_id)
    case = run_service.get_case(session, principal, run.id, case_key)
    item = run_service.items_by_id(session, [case.dataset_item_id]).get(case.dataset_item_id)
    return case_read(
        case,
        run_service.scores_for_case(session, case.id),
        run_service.findings_for_case(session, case.id),
        item=item,
    )
