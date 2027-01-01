"""Member administration (v0.8.0, M16). All routes are admin-only per the
RBAC matrix in ``api/rbac.py`` — including the list: who belongs to an org
is not viewer-readable information.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas_eval import MemberCreate, MemberRoleUpdate
from tracelab_server.tenancy import service as tenancy

router = APIRouter()


@router.post("/v1/members", status_code=201)
def create_member(payload: MemberCreate, session: DbSession, auth: Auth) -> dict[str, Any]:
    member = tenancy.create_member(
        session,
        org_id=auth.org_id,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        display_name=payload.display_name,
    )
    return tenancy.member_view(member)


@router.get("/v1/members")
def list_members(session: DbSession, auth: Auth) -> dict[str, Any]:
    return {
        "items": [
            tenancy.member_view(member)
            for member in tenancy.list_members(session, org_id=auth.org_id)
        ]
    }


@router.patch("/v1/members/{member_id}")
def update_member(
    member_id: str, payload: MemberRoleUpdate, session: DbSession, auth: Auth
) -> dict[str, Any]:
    member = tenancy.set_member_role(
        session, org_id=auth.org_id, member_id=member_id, role=payload.role
    )
    return tenancy.member_view(member)


@router.delete("/v1/members/{member_id}", status_code=204)
def delete_member(member_id: str, session: DbSession, auth: Auth) -> Response:
    tenancy.delete_member(session, org_id=auth.org_id, member_id=member_id)
    return Response(status_code=204)
