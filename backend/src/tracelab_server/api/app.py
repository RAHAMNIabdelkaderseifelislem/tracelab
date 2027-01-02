"""FastAPI application factory."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from tracelab_server import VERSION
from tracelab_server.api.deps import bearer_token
from tracelab_server.api.rbac import RoleGuard
from tracelab_server.api.routes import (
    adversarial,
    alerts,
    api_keys,
    audit,
    auth,
    baselines,
    credentials,
    datasets,
    diagnosis,
    health,
    ingest,
    jobs,
    members,
    prompts,
    retention,
    runs,
    targets,
    traces,
)
from tracelab_server.audit import service as audit_service
from tracelab_server.config import get_settings
from tracelab_server.core.errors import ApiError, payload_too_large
from tracelab_server.core.ratelimit import RateLimiter
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import authenticate, bootstrap_key_from_env

#: Served without a credential: a load balancer has none, and OpenAPI is public.
PUBLIC_PATHS = frozenset(
    {
        "/health",
        "/healthz",
        "/readyz",
        "/version",
        "/openapi.json",
        "/docs",
        "/redoc",
        # v0.8.0: login is how a credential comes to exist; it verifies the
        # password itself and records its own audit event.
        "/v1/auth/login",
    }
)

logger = logging.getLogger("tracelab.api")

#: Methods whose bodies are not read: nothing to bound.
BODYLESS_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "DELETE", "TRACE"})


class BodySizeLimit:
    """Refuse a request body larger than ``max_bytes``, chunked or not.

    Written as pure ASGI rather than as a ``BaseHTTPMiddleware`` because it has
    to read the body *before* the application does: the previous version only
    looked at ``content-length``, so ``Transfer-Encoding: chunked`` walked past
    it. The body is buffered up to the limit - the same bytes the parser would
    hold a moment later - and replayed downstream, so handlers are unchanged.
    """

    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") in BODYLESS_METHODS:
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                if int(declared) > self.max_bytes:
                    await self._reject(send)
                    return
            except ValueError:
                pass  # a junk length is the parser's problem, not this check's

        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            total += len(body)
            if total > self.max_bytes:
                await self._reject(send)
                return
            chunks.append(body)
            if not message.get("more_body", False):
                break

        buffered = b"".join(chunks)
        delivered = False

        async def replay() -> Any:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": buffered, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    async def _reject(self, send: Any) -> None:
        error = payload_too_large(self.max_bytes)
        body = json.dumps(error.body).encode()
        await send(
            {
                "type": "http.response.start",
                "status": error.status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def _bucket_key(scope: Any) -> str:
    """Identity for rate-limit buckets: credential, else member, else client IP."""
    auth = (scope.get("state") or {}).get("auth")
    if auth is not None:
        if getattr(auth, "key_id", None):
            return f"key:{auth.key_id}"
        if getattr(auth, "member_id", None):
            return f"member:{auth.member_id}"
    client = scope.get("client")
    return f"ip:{client[0]}" if client else "ip:unknown"


class RateLimit:
    """Per-credential token buckets for ingest, reads and diagnosis (§9.5).

    Registered to execute inside authentication, so buckets key on the
    resolved credential. Diagnosis is bucketed per credential as the cost
    proxy for the documented per-project budget: project-scoped keys make
    the two coincide, and an org-wide key's budget is the operator's own to
    spend. OPTIONS (CORS preflight) is never charged — browsers send it
    without credentials, and it must not eat a bucket it cannot refill.
    """

    def __init__(
        self,
        app: Any,
        limiter: RateLimiter,
        *,
        ingest_per_minute: int,
        read_per_minute: int,
        diagnosis_per_hour: int,
    ) -> None:
        self.app = app
        self._limiter = limiter
        self._ingest = (float(ingest_per_minute), ingest_per_minute / 60.0)
        self._read = (float(read_per_minute), read_per_minute / 60.0)
        self._diagnosis = (float(diagnosis_per_hour), diagnosis_per_hour / 3600.0)

    def _classify(self, method: str, path: str) -> tuple[str, tuple[float, float]] | None:
        if method == "POST" and path.startswith("/v1/ingest"):
            return "ingest", self._ingest
        if method == "POST" and path.endswith("/diagnose"):
            return "diagnosis", self._diagnosis
        if method == "GET" and path.startswith("/v1/"):
            return "read", self._read
        return None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        classified = self._classify(scope.get("method", ""), scope.get("path", ""))
        if classified is None:
            await self.app(scope, receive, send)
            return
        kind, (capacity, refill) = classified
        allowed, retry_after = self._limiter.allow(f"{kind}:{_bucket_key(scope)}", capacity, refill)
        if allowed:
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {
                "error": "too_many_requests",
                "message": f"{kind} rate limit exceeded; retry later",
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"retry-after", str(retry_after).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


class SecurityHeaders:
    """The §3.4 response headers, filled in on every response (§3.4).

    ``nosniff`` and ``referrer-policy`` always; ``cache-control: no-store``
    across the ``/v1`` surface, whose responses are authenticated data a
    shared cache must never keep. Handler-set values win: this only fills
    gaps. Registered outermost so even short-circuit rejections (413 from
    the body cap, 429 from the limiter, 401 from authentication) carry them.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api_surface = scope.get("path", "").startswith("/v1/")

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _value in headers}

                def put(name: bytes, value: bytes) -> None:
                    if name not in present:
                        headers.append((name, value))

                put(b"x-content-type-options", b"nosniff")
                put(b"referrer-policy", b"no-referrer")
                if api_surface:
                    put(b"cache-control", b"no-store")
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _validation_issues(exc: RequestValidationError) -> list[dict[str, str]]:
    """Flatten Pydantic errors into the TypeScript ``issues`` shape.

    ``loc`` starts with ``"body"``/``"query"``; the reference implementation
    reports the path inside the payload (``traces.0.name``), so the locator is
    dropped when it is the body.
    """
    #: Pydantic reports one error per union member (`value.float`, `value.bool`);
    #: the reference reports one error per field. Collapse them so the two
    #: implementations tell a client the same thing.
    union_members = {"float", "int", "bool", "str", "list", "dict", "string", "bytes"}
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for error in exc.errors():
        loc = [str(part) for part in error.get("loc", ())]
        if loc and loc[0] in {"body", "query", "path"}:
            loc = loc[1:]
        if len(loc) > 1 and loc[-1] in union_members:
            loc = loc[:-1]
        path = ".".join(loc) or "(root)"
        if path in seen:
            continue
        seen.add(path)
        issues.append({"path": path, "message": str(error.get("msg", "invalid value"))})
    #: A missing field is reported once, not once per union member.
    return issues


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="TraceLab API",
        version=VERSION,
        description=(
            "TraceLab ingestion, query and statistics API. Contracts are generated "
            "from these Pydantic models; see /openapi.json."
        ),
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    # One limiter per app instance (SECURITY_MODEL §9.5): login throttling
    # reads it from here; request-class buckets are enforced by middleware
    # further down. Tests get a fresh app per test, hence a fresh budget.
    app.state.rate_limiter = RateLimiter()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in settings.cors_allow_origins.split(",")],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["content-type", "authorization"],
    )

    # Registered before authenticate_request so it executes *inside* it:
    # authentication resolves the credential (and its role), the role guard
    # refuses under-roled requests, and this audit middleware — registered
    # first of the three, executed between guard and router — records each
    # successful mutation exactly once (v0.8.0, M17/ADR-0031).
    app.add_middleware(RoleGuard)

    # Registered before authenticate_request (so it executes inside it,
    # buckets keyed on the resolved credential) and before audit_request
    # (over-budget rejections are not mutations and must not be audited).
    app.add_middleware(
        RateLimit,
        limiter=app.state.rate_limiter,
        ingest_per_minute=settings.ingest_rate_per_minute,
        read_per_minute=settings.read_rate_per_minute,
        diagnosis_per_hour=settings.diagnosis_rate_per_hour,
    )

    @app.middleware("http")
    async def audit_request(request: Request, call_next: Any) -> Any:
        """Record one audit event per successful mutating /v1 request.

        Failure to write the event must never fail the mutation it describes
        (the mutation already committed): log and move on. The event carries
        no body and no credential — actor, role, route, status, target id.
        """
        response = await call_next(request)
        auth = getattr(request.state, "auth", None)
        if (
            auth is None
            or request.method not in {"POST", "PUT", "PATCH", "DELETE"}
            or not request.url.path.startswith("/v1/")
            or request.url.path == "/v1/auth/login"
            or response.status_code >= 400
        ):
            return response
        route = request.scope.get("route")
        path = getattr(route, "path", None) or request.url.path
        params = request.scope.get("path_params") or {}
        target_id = next((str(value) for value in params.values()), None)
        try:
            # Write into the handler's own session (stashed by deps.get_db)
            # under a savepoint: commits atomically with the mutation, never
            # contends for SQLite's write lock, and a failed insert rolls
            # back to the savepoint instead of poisoning the mutation.
            handler_session = getattr(request.state, "db_session", None)
            if handler_session is not None:
                with handler_session.begin_nested():
                    audit_service.record(
                        handler_session,
                        auth=auth,
                        method=request.method,
                        path=str(path),
                        status_code=response.status_code,
                        target_id=target_id,
                    )
            else:  # pragma: no cover - every /v1 handler takes DbSession
                with session_scope() as session:
                    audit_service.record(
                        session,
                        auth=auth,
                        method=request.method,
                        path=str(path),
                        status_code=response.status_code,
                        target_id=target_id,
                    )
        except Exception:  # audit must never break the request it audits
            logger.exception("audit write failed for %s %s", request.method, path)
        return response

    @app.middleware("http")
    async def authenticate_request(request: Request, call_next: Any) -> Any:
        """Authenticate **before** the body is validated.

        FastAPI validates the request body before handler dependencies run, which
        would answer 400 to an unauthenticated request with a malformed payload.
        The reference implementation answers 401 first, and that difference is
        user-visible: a client with a bad key must fix the key, not the payload.
        """
        path = request.url.path
        if (
            request.method == "OPTIONS"
            or path in PUBLIC_PATHS
            or path.startswith(("/docs", "/redoc"))
        ):
            return await call_next(request)
        try:
            with session_scope() as session:
                context = authenticate(
                    session,
                    bearer_token(request.headers.get("authorization")),
                    bootstrap_key=settings.bootstrap_api_key or bootstrap_key_from_env(),
                )
        except ApiError as error:
            return JSONResponse(status_code=error.status_code, content=error.body)
        except OperationalError as error:
            # Authentication touches the database before the router does, so this
            # path needs the same translation as the handler below: a lock it
            # could not get is a 503 with `Retry-After`, never a 500.
            return _busy_response(error)
        request.state.auth = context
        return await call_next(request)

    #: Added after the route middleware below, so a body is bounded before an
    #: authentication round trip and before it is parsed. The reference has no
    #: cap at all (5 MB was accepted), so this is a deliberate hardening
    #: difference, documented in SECURITY_MODEL.md §6.2.
    app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_bytes)

    #: Added last, and therefore outermost: security headers (§3.4) are
    #: stamped on every response, including the 413/429/401 short-circuits
    #: produced by the middleware inside this one.
    app.add_middleware(SecurityHeaders)

    @app.exception_handler(OperationalError)
    async def _database_busy(_request: Request, exc: OperationalError) -> JSONResponse:
        return _busy_response(exc)

    def _busy_response(exc: OperationalError) -> JSONResponse:
        """A transient database failure is a 503, not a 500.

        SQLite has one writer, and the dev stack runs an API and a worker against
        one file: a request that loses the race gets `database is locked`. That is
        a retryable condition with a `Retry-After`, which is what the SDK and any
        sane client already understand - whereas a 500 says "this request is
        broken" and invites a bug report. Postgres reaches this handler when it is
        restarting or out of connections, which is equally transient.
        """
        logger.warning("database_busy", extra={"error": str(exc)})
        return JSONResponse(
            status_code=503,
            content={"error": "database_busy", "message": "The database is busy; retry shortly."},
            headers={"retry-after": "1"},
        )

    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.body, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_payload", "issues": _validation_issues(exc)},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            target = _request.url.path + (f"?{_request.url.query}" if _request.url.query else "")
            return JSONResponse(
                status_code=404,
                content={
                    "error": "not_found",
                    "message": f"No route for {_request.method} {target}",
                },
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": "request_error", "message": str(exc.detail)},
        )

    app.include_router(health.router)
    app.include_router(ingest.router)
    app.include_router(traces.router)
    app.include_router(jobs.router)
    # v0.3.0: the evaluation spine.
    app.include_router(credentials.router)
    app.include_router(targets.router)
    app.include_router(datasets.router)
    app.include_router(runs.router)
    app.include_router(diagnosis.router)
    app.include_router(baselines.router)
    app.include_router(prompts.router)
    # v0.8.0: identity, audit, retention.
    app.include_router(auth.router)
    app.include_router(members.router)
    app.include_router(api_keys.router)
    app.include_router(audit.router)
    app.include_router(retention.router)
    # v0.8.0: adversarial packs (run gate lives in the run engine).
    app.include_router(adversarial.router)
    # v0.8.1: alert rules and signed webhook deliveries (#7).
    app.include_router(alerts.router)
    return app


app = create_app()
