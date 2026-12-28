"""FastAPI application factory."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from tracelab_server import VERSION
from tracelab_server.api.deps import bearer_token
from tracelab_server.api.routes import health, ingest, jobs, traces
from tracelab_server.config import get_settings
from tracelab_server.core.errors import ApiError, payload_too_large
from tracelab_server.db.session import session_scope
from tracelab_server.tenancy.service import authenticate, bootstrap_key_from_env

#: Served without a credential: a load balancer has none, and OpenAPI is public.
PUBLIC_PATHS = frozenset(
    {"/health", "/healthz", "/readyz", "/version", "/openapi.json", "/docs", "/redoc"}
)

logger = logging.getLogger("tracelab.api")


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

    #: Added after the auth middleware, so it is the outermost one: a huge body
    #: is refused before an authentication round trip and before it is parsed.
    @app.middleware("http")
    async def limit_request_size(request: Request, call_next: Any) -> Any:
        """Reject an oversized body.

        The reference implementation has no cap; 5 MB was accepted here, which
        lets one client fill the database and the parse path with a single
        request. The cap is only enforced when the client declares a length
        (chunked uploads bypass it), so the ingestion ceilings - 200 traces and
        500 scores per request - remain the real bound. Documented in PARITY.md
        as a deliberate hardening difference.
        """
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                too_big = int(declared) > settings.max_request_bytes
            except ValueError:
                too_big = False
            if too_big:
                error = payload_too_large(settings.max_request_bytes)
                return JSONResponse(status_code=error.status_code, content=error.body)
        return await call_next(request)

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
        request.state.auth = context
        return await call_next(request)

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
    return app


app = create_app()
