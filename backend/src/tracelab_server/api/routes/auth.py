"""Login/logout/me (v0.8.0, M16; ADR-0031).

``POST /v1/auth/login`` is the one public mutating route: it verifies an
email+password pair and returns a session token (``tls_…``, shown once).
The audit middleware cannot attribute it (no credential exists yet), so the
handler records the login event itself. Everything else here needs an
already-authenticated credential of any role.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response

from tracelab_server.api.deps import Auth, DbSession, bearer_token
from tracelab_server.api.schemas_eval import LoginRequest
from tracelab_server.audit import service as audit_service
from tracelab_server.tenancy import service as tenancy
from tracelab_server.tenancy.service import AuthContext

router = APIRouter()


@router.post("/v1/auth/login")
def login(request: Request, payload: LoginRequest, session: DbSession) -> dict[str, Any]:
    member, token, project = tenancy.login(
        session,
        email=payload.email,
        password=payload.password,
        project_slug=payload.project_slug,
        limiter=request.app.state.rate_limiter,
        client_ip=request.client.host if request.client else None,
    )
    audit_service.record(
        session,
        auth=AuthContext(
            org_id=member.org_id,
            project_id=project.id,
            project_slug=project.slug,
            key_id=None,
            mode="session",
            role=member.role,
            member_id=member.id,
        ),
        method="POST",
        path="/v1/auth/login",
        status_code=200,
        target_id=member.id,
    )
    return {
        "token": token,
        "tokenType": "session",
        "expiresInDays": tenancy.SESSION_TTL_DAYS,
        "member": tenancy.member_view(member),
        "projectId": project.id,
        "projectSlug": project.slug,
    }


@router.post("/v1/auth/logout", status_code=204)
def logout(request: Request, session: DbSession, auth: Auth) -> Response:
    tenancy.logout(session, token=bearer_token(request.headers.get("authorization")) or "")
    return Response(status_code=204)


@router.get("/v1/auth/me")
def me(session: DbSession, auth: Auth) -> dict[str, Any]:
    body: dict[str, Any] = {
        "mode": auth.mode,
        "role": auth.role,
        "orgId": auth.org_id,
        "projectId": auth.project_id,
        "projectSlug": auth.project_slug,
        "keyId": auth.key_id,
        "memberId": auth.member_id,
    }
    if auth.member_id is not None:
        body["member"] = tenancy.member_view(
            tenancy.get_member(session, org_id=auth.org_id, member_id=auth.member_id)
        )
    return body
