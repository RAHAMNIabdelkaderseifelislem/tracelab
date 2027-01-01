"""Baseline endpoints (v0.7.0, M11): promote a run, resolve it by name.

A baseline names a run the regression gate should compare future runs
against. Promotion never mutates the run; deleting a baseline never
deletes the run it pointed at.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import BaselineCreate
from tracelab_server.runs import baselines

router = APIRouter()


@router.post("/v1/baselines", status_code=201)
def promote_baseline(payload: BaselineCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = baselines.promote(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=payload.name,
        run_id=payload.run_id,
    )
    return baselines.to_wire(row)


@router.get("/v1/baselines/{baseline_id}")
def get_baseline(baseline_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = baselines.get_baseline(
        session, org_id=auth.org_id, project_id=auth.project_id, baseline_id=baseline_id
    )
    return baselines.to_wire(row)


@router.get("/v1/baselines")
def list_baselines(session: DbSession, auth: Auth, name: str | None = None) -> dict[str, Any]:
    rows = baselines.list_baselines(
        session, org_id=auth.org_id, project_id=auth.project_id, name=name
    )
    return {"items": [baselines.to_wire(row) for row in rows]}


@router.delete("/v1/baselines/{baseline_id}", status_code=204)
def delete_baseline(baseline_id: str, session: DbSession, auth: Auth) -> Response:
    baselines.delete_baseline(
        session, org_id=auth.org_id, project_id=auth.project_id, baseline_id=baseline_id
    )
    return Response(status_code=204)
