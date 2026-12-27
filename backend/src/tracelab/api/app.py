"""FastAPI application factory."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from tracelab import __version__
from tracelab.api.routes import datasets, meta, runs, targets
from tracelab.config import Settings, get_settings
from tracelab.core.errors import ApiError
from tracelab.core.ids import ulid
from tracelab.core.logging import configure, current_request_id, get_logger, set_request_id
from tracelab.db.session import get_session_factory
from tracelab.tenancy.service import bootstrap


def create_app(
    settings: Settings | None = None, session_factory: Any = None, http_client: Any = None
) -> FastAPI:
    settings = settings or get_settings()
    configure(settings.log_level)
    log = get_logger("api")

    @asynccontextmanager
    async def lifespan(instance: FastAPI) -> AsyncIterator[None]:
        """First-boot provisioning, made explicit instead of implicit.

        With `TRACELAB_BOOTSTRAP_API_KEY` set, the local org/key is created on
        first boot (idempotent). Without it, the API starts but every write is
        rejected; the log line says exactly what to run, because an API that
        silently accepts nobody is worse than one that says why.
        """
        factory = instance.state.session_factory
        with factory() as session:
            state = bootstrap(session, api_key_plain=settings.bootstrap_api_key)
            session.commit()
        if state["created"]:
            if state["apiKey"]:
                log.warning(
                    "bootstrapped",
                    extra={
                        "extra_fields": {
                            "orgId": state["orgId"],
                            "apiKeyPrefix": state["apiKeyPrefix"],
                            "note": "the generated key is printed once by "
                            "`python -m tracelab.cli bootstrap`; it is "
                            "never logged",
                        }
                    },
                )
            else:
                log.info("bootstrapped", extra={"extra_fields": {"orgId": state["orgId"]}})
        yield

    app = FastAPI(
        lifespan=lifespan,
        title="TraceLab API",
        version=__version__,
        description=(
            "End-to-end evaluation, tracing and failure attribution for agentic systems. "
            "Every response states the observability level its evidence supports."
        ),
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    app.state.settings = settings
    app.state.http_client = http_client
    if session_factory is None:
        session_factory = get_session_factory(settings.database_url)
    app.state.session_factory = session_factory

    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[
                origin.strip()
                for origin in settings.cors_allow_origins.split(",")
                if origin.strip()
            ],
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["authorization", "content-type", "x-request-id", "x-tracelab-project"],
        )

    @app.middleware("http")
    async def correlation_and_logging(request: Request, call_next: Any) -> Any:
        request_id = request.headers.get("x-request-id") or ulid()
        set_request_id(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except ApiError as exc:  # raised outside the handler boundary
            response = _error_response(exc, request_id)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["x-request-id"] = request_id
        response.headers["x-response-time-ms"] = str(duration_ms)
        log.info(
            "request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(exc, current_request_id())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        issues = [
            {
                "path": ".".join(str(part) for part in error.get("loc", [])),
                "code": error.get("type", "invalid"),
                "message": error.get("msg", "invalid value"),
            }
            for error in exc.errors()
        ]
        api_error = ApiError(
            "invalid_payload", "The request body failed validation.", issues=issues
        )
        return _error_response(api_error, current_request_id())

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        request_id = current_request_id()
        log.error(
            "unhandled_exception", exc_info=exc, extra={"extra_fields": {"path": request.url.path}}
        )
        return _error_response(ApiError("internal_error"), request_id)

    app.include_router(meta.router)
    app.include_router(targets.router)
    app.include_router(datasets.router)
    app.include_router(runs.router)
    return app


def _error_response(exc: ApiError, request_id: str) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.to_payload(request_id))
