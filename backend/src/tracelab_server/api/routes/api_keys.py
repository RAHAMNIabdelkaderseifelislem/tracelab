"""Project API-key administration (v0.8.0, M16).

Write-only by construction, same discipline as credentials: creation and
rotation return the plaintext exactly once; listing exposes name/role/
prefix/fingerprints only; revocation is immediate. All admin-only per the
RBAC matrix.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import ApiKeyCreate, ApiKeyRotate
from tracelab_server.tenancy import service as tenancy

router = APIRouter()


@router.post("/v1/api-keys", status_code=201)
def create_api_key(payload: ApiKeyCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    row, plaintext = tenancy.create_api_key_row(
        session,
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=payload.name,
        role=payload.role,
    )
    return {**tenancy.api_key_view(row), "apiKey": plaintext}


@router.get("/v1/api-keys")
def list_api_keys(session: DbSession, auth: Auth) -> dict[str, Any]:
    return {
        "items": [tenancy.api_key_view(row) for row in tenancy.list_api_keys(session, auth=auth)]
    }


@router.post("/v1/api-keys/{key_id}/rotate")
def rotate_api_key(
    key_id: str, payload: ApiKeyRotate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    row, plaintext = tenancy.rotate_api_key(session, auth=auth, key_id=key_id, role=payload.role)
    return {**tenancy.api_key_view(row), "apiKey": plaintext}


@router.delete("/v1/api-keys/{key_id}", status_code=204)
def revoke_api_key(key_id: str, session: DbSession, auth: Auth) -> Response:
    tenancy.revoke_api_key(session, auth=auth, key_id=key_id)
    return Response(status_code=204)
