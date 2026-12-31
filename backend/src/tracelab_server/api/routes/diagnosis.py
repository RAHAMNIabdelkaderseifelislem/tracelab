"""Diagnosis endpoints (v0.6.0): where and why did this run's cases fail?

``GET`` serves the stored snapshot when one exists and computes live
otherwise (``stored: false``). Writes are explicit and narrow:
``POST /v1/runs/{id}/diagnosis`` snapshots the deterministic findings for
the run, and ``POST .../cases/{caseId}/diagnose`` runs the model attributor
for one case — redacted evidence in, validated findings out, rejections
recorded rather than hidden.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import DiagnoseRequest, ReplayRequest
from tracelab_server.diagnosis import service
from tracelab_server.runs import engine

router = APIRouter()


@router.get("/v1/runs/{run_id}/diagnosis")
def run_diagnosis(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Every failed case diagnosed, grouped into clusters by primary kind.

    Passing cases are absent by design: a passing case produces no finding,
    and its unavailable metrics belong to coverage, not to faults.
    """
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    return service.run_diagnosis(session, run)


@router.get("/v1/runs/{run_id}/cases/{case_id}/diagnosis")
def case_diagnosis(run_id: str, case_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """One case's diagnosis, including the honest ``passing`` verdict."""
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    return service.single_case_diagnosis(session, run, case_id)


@router.post("/v1/runs/{run_id}/diagnosis")
def refresh_diagnosis(run_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Snapshot deterministic diagnoses for the run's failed cases.

    After this, ``GET`` answers from the stored rows (``stored: true``)
    until the next refresh. Model findings already stored survive.
    """
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    wire = service.refresh_run(session, run)
    session.commit()
    return wire


@router.post("/v1/runs/{run_id}/cases/{case_id}/diagnose")
def diagnose_case(
    run_id: str,
    case_id: str,
    payload: DiagnoseRequest,
    session: DbSession,
    auth: Auth,
) -> dict[str, Any]:
    """Run the model attributor on one case and store its validated findings.

    An unavailable attributor (no key, no spans, model down) is not an error:
    the response is the deterministic diagnosis with ``attribution.status``
    saying why the model stage did not run. A passing case is a 409 — there
    is no failure to spend a model call on.
    """
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    case = service.get_case(session, run, case_id)
    wire = service.diagnose_case_with_model(session, run, case, payload.judge)
    session.commit()
    return wire


@router.post("/v1/runs/{run_id}/cases/{case_id}/replay", status_code=202)
def replay_case(
    run_id: str,
    case_id: str,
    payload: ReplayRequest,
    session: DbSession,
    auth: Auth,
) -> JSONResponse:
    """Re-execute one case as a new single-case run against the same target
    version, metrics and judge configuration as the original run.

    Answers 202 with the new run, shaped like run creation (including the
    side-effect warning for a non-sandbox target, which needs a fresh
    ``confirmSideEffects``). The original run is never modified.
    """
    run = engine.get(session, org_id=auth.org_id, project_id=auth.project_id, run_id=run_id)
    case = service.get_case(session, run, case_id)
    replayed = service.replay_case(
        session, auth, run, case, confirm_side_effects=payload.confirm_side_effects
    )
    body = engine.to_wire(session, replayed)
    body["warning"] = (
        engine.SIDE_EFFECT_WARNING
        if (replayed.config or {}).get("targetEnvironment") != "sandbox"
        else None
    )
    body["replayedFromRunId"] = run.id
    body["replayedFromCaseId"] = case.id
    session.commit()
    engine.start(replayed.id)
    return JSONResponse(status_code=202, content=body)
