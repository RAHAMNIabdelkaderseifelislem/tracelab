"""Diagnosis endpoints (v0.6.0): where and why did this run's cases fail?

Read-only in stage 2: deterministic findings computed live from stored rows
(``stored: false`` on every payload). The model attributor and its
persisted diagnoses arrive in stage 4 behind ``POST``; the ``GET`` shape
already carries ``modelFindings``/``rejectedClaims`` so clients do not
change when stored snapshots start answering instead.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from tracelab_server.api.deps import Auth, DbSession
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
