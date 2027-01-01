"""Role guard: the route x role permission matrix, enforced in one place.

v0.8.0 (M16, ADR-0031). Authentication runs first (``authenticate_request``)
and resolves the credential's role into ``request.state.auth``; this guard
sits inside it and refuses — before body validation, before the handler —
any request whose role does not meet the matrix minimum. Centralising the
matrix here (rather than sprinkling checks through handlers) means a new
mutating route is *unclassified* until it is added below, and the matrix
test enumerates the OpenAPI surface to prove nothing slipped through with
the default.

Defaults: reads (GET/HEAD) need any authenticated role (viewer); mutations
not listed here need ``annotator``. Listing a route explicitly is how a
route gets a *different* minimum (admin-only surfaces, the few reads that
are admin-only like the audit log).
"""

from __future__ import annotations

import json
import re
from typing import Any

from tracelab_server.tenancy.service import role_at_least

#: (method, path template, minimum role). ``{name}`` segments match one path
#: segment. GET entries exist only where a read is narrower than "any
#: authenticated credential".
MATRIX: tuple[tuple[str, str, str], ...] = (
    # Ingest: SDKs and machines. Annotator so a scoped integration key can
    # ship traces without holding admin.
    ("POST", "/v1/ingest", "annotator"),
    ("POST", "/v1/ingest/otlp/v1/traces", "annotator"),
    ("POST", "/v1/scores", "annotator"),
    ("POST", "/v1/jobs", "annotator"),
    # Credentials hold (sealed) secrets: create/revoke are admin acts.
    ("POST", "/v1/credentials", "admin"),
    ("DELETE", "/v1/credentials/{credential_id}", "admin"),
    ("POST", "/v1/credentials/{credential_id}/verify", "annotator"),
    # Targets are callable shapes other people's traffic flows through.
    ("POST", "/v1/targets", "admin"),
    ("PATCH", "/v1/targets/{target_id}", "admin"),
    ("POST", "/v1/targets/{target_id}/probe", "annotator"),
    ("POST", "/v1/targets/{target_id}/authorize-adversarial", "admin"),
    # Datasets: annotators curate, admins delete versions.
    ("POST", "/v1/datasets", "annotator"),
    ("POST", "/v1/datasets/{dataset_id}/versions", "annotator"),
    ("DELETE", "/v1/datasets/{dataset_id}/versions/{version}", "admin"),
    ("POST", "/v1/datasets/{dataset_id}/versions/{version}/splits", "annotator"),
    ("POST", "/v1/datasets/{dataset_id}/promote", "annotator"),
    # Runs, labels, diagnosis: the annotator surface.
    ("POST", "/v1/runs", "annotator"),
    ("POST", "/v1/runs/{run_id}/cancel", "annotator"),
    ("PUT", "/v1/runs/{run_id}/cases/{case_id}/labels/{metric}", "annotator"),
    ("POST", "/v1/runs/{run_id}/diagnosis", "annotator"),
    ("POST", "/v1/runs/{run_id}/cases/{case_id}/diagnose", "annotator"),
    ("POST", "/v1/runs/{run_id}/cases/{case_id}/replay", "annotator"),
    # Baselines define gate truth; promoting/moving one is admin-only.
    ("POST", "/v1/baselines", "admin"),
    ("DELETE", "/v1/baselines/{baseline_id}", "admin"),
    # Prompt registry: publishing is an admin act (prompts steer targets).
    ("POST", "/v1/prompts", "admin"),
    ("DELETE", "/v1/prompts/{prompt_id}", "admin"),
    ("POST", "/v1/prompts/{prompt_id}/versions", "admin"),
    ("PUT", "/v1/prompts/{prompt_id}/aliases/{alias}", "admin"),
    # Rendering is read-class (API_DESIGN §20): it mutates nothing.
    ("POST", "/v1/prompts/{prompt_id}/render", "viewer"),
    ("POST", "/v1/configs", "admin"),
    ("POST", "/v1/metrics/versions", "admin"),
    # Identity administration.
    ("POST", "/v1/auth/logout", "viewer"),
    ("POST", "/v1/members", "admin"),
    ("PATCH", "/v1/members/{member_id}", "admin"),
    ("DELETE", "/v1/members/{member_id}", "admin"),
    ("GET", "/v1/members", "admin"),
    ("POST", "/v1/api-keys", "admin"),
    ("DELETE", "/v1/api-keys/{key_id}", "admin"),
    ("POST", "/v1/api-keys/{key_id}/rotate", "admin"),
    ("GET", "/v1/api-keys", "admin"),
    # Audit and retention are operator surfaces.
    ("GET", "/v1/audit", "admin"),
    ("GET", "/v1/audit/export", "admin"),
    ("GET", "/v1/retention/policy", "admin"),
    ("PUT", "/v1/retention/policy", "admin"),
    ("POST", "/v1/retention/dry-run", "annotator"),
    ("POST", "/v1/retention/apply", "admin"),
    # Alert rules page out to external webhooks; owning them is admin work.
    # Reading rules/deliveries stays viewer-class (unclassified GETs).
    ("POST", "/v1/alerts/rules", "admin"),
    ("PUT", "/v1/alerts/rules/{rule_id}", "admin"),
    ("DELETE", "/v1/alerts/rules/{rule_id}", "admin"),
    ("POST", "/v1/alerts/rules/{rule_id}/test", "admin"),
    ("POST", "/v1/alerts/evaluate", "admin"),
    # Adversarial packs: materialising is annotator work; running them is
    # additionally gated on the target confirmation (runs/engine.py).
    ("POST", "/v1/adversarial/packs/{pack}/materialize", "annotator"),
)

_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_COMPILED: tuple[tuple[str, re.Pattern[str], str], ...] = tuple(
    (
        method,
        re.compile("^" + re.sub(r"\{[^}]+\}", r"[^/]+", template) + "$"),
        minimum,
    )
    for method, template, minimum in MATRIX
)


def required_role(method: str, path: str) -> str | None:
    """Minimum role for this request, or None for any authenticated role."""
    for entry_method, pattern, minimum in _COMPILED:
        if entry_method == method and pattern.match(path):
            return minimum
    if method in _MUTATING:
        return "annotator"
    return None


class RoleGuard:
    """Pure-ASGI guard: refuse under-roled requests before the router.

    Sits inside the authentication middleware, which has already resolved
    ``request.state.auth``; the state dict is shared through the ASGI scope,
    so the guard reads the same AuthContext the handlers will see.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        state = scope.get("state") or {}
        auth = state.get("auth")
        if auth is None:  # public path — authentication already decided
            await self.app(scope, receive, send)
            return
        minimum = required_role(scope.get("method", ""), scope.get("path", ""))
        if minimum is not None and not role_at_least(auth.role, minimum):
            body = json.dumps(
                {
                    "error": "forbidden",
                    "message": (
                        f"This credential's role ({auth.role!r}) cannot do that; "
                        f"it requires {minimum!r} or above"
                    ),
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)
