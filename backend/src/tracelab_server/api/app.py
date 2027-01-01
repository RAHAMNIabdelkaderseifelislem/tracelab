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
from tracelab_server.api.routes import (
    baselines,
    credentials,
    datasets,
    diagnosis,
    health,
    ingest,
    jobs,
    prompts,
    runs,
    targets,
    traces,
)
from tracelab_server.config import get_settings
from tracelab_server.core.errors import ApiError, payload_too_large
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import authenticate, bootstrap_key_from_env

#: Served without a credential: a load balancer has none, and OpenAPI is public.
PUBLIC_PATHS = frozenset(
    {"/health", "/healthz", "/readyz", "/version", "/openapi.json", "/docs", "/redoc"}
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
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in settings.cors_allow_origins.split(",")],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["content-type", "authorization"],
    )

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

    #: Added last, and therefore outermost: a body is bounded before an
    #: authentication round trip and before it is parsed. The reference has no
    #: cap at all (5 MB was accepted), so this is a deliberate hardening
    #: difference, recorded in PARITY.md.
    app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_bytes)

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
        return JSONResponse(status_code=exc.status_code, content=exc.body)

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
    return app


app = create_app()
