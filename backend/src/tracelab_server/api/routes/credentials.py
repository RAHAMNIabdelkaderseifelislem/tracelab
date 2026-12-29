"""Credential endpoints. Write-only by construction.

There is no ``GET /v1/credentials/{id}/value``, no query parameter that returns a
secret and no debug flag that turns one on. Reads expose ``kind``, ``envVar`` and a
keyed fingerprint — enough to tell two credentials apart and confirm a rotation,
not enough to use one.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import CredentialCreate
from tracelab_server.core.errors import not_found
from tracelab_server.credentials import service
from tracelab_server.credentials.service import CredentialError

router = APIRouter()


@router.post("/v1/credentials", status_code=201)
def create_credential(payload: CredentialCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = service.create(
        session,
        auth,
        name=payload.name,
        kind=payload.kind,
        value=payload.value,
        env_var=payload.env_var,
    )
    return service.view(row).to_wire()


@router.get("/v1/credentials")
def list_credentials(session: DbSession, auth: Auth) -> dict[str, Any]:
    rows = service.list_for_project(session, project_id=auth.project_id)
    return {"items": [service.view(row).to_wire() for row in rows]}


@router.delete("/v1/credentials/{credential_id}")
def revoke_credential(credential_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    row = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, credential_id=credential_id
    )
    if row is None:
        raise not_found(f"No credential {credential_id}")
    return service.view(service.revoke(session, row)).to_wire()


@router.post("/v1/credentials/{credential_id}/verify")
def verify_credential(credential_id: str, session: DbSession, auth: Auth) -> dict[str, Any]:
    """Can this credential be resolved *right now*?

    Deliberately does not echo the value and does not call the target: this answers
    "did the operator set the key / is the master key the one that sealed this",
    which is the question that otherwise becomes a mystery 401 during a run.
    """
    row = service.get(
        session, org_id=auth.org_id, project_id=auth.project_id, credential_id=credential_id
    )
    if row is None:
        raise not_found(f"No credential {credential_id}")
    try:
        service.resolve_secret(row)
    except CredentialError as exc:
        return {"ok": False, "reason": exc.reason, "message": exc.message}
    return {"ok": True, "reason": None, "message": None}
