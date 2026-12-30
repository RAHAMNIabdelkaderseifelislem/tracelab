"""Write endpoints: traces, spans, scores, and OTLP/HTTP."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.concurrency import run_in_threadpool

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas import (
    Accepted,
    IngestPayload,
    ScoreIngestPayload,
    model_to_wire,
)
from tracelab_server.core.errors import ApiError, invalid_payload
from tracelab_server.db.session import session_scope
from tracelab_server.telemetry import otlp, service

logger = logging.getLogger("tracelab.ingest")

#: A burst of span batches can lose SQLite's write-lock lottery while a run is
#: writing its cases. Ingestion is idempotent — the trace and span ids come from
#: the client — so the honest answer to "the lock was busy" is to try again inside
#: this request rather than to hand the exporter a 503 it may not survive. Three
#: attempts with backoff is short enough to stay inside an exporter's timeout.
STORE_ATTEMPTS = 3
STORE_BACKOFF_SECONDS = 0.15

router = APIRouter()

#: OTLP's own vocabulary for a request it could not read, mapped onto HTTP.
_OTLP_STATUS = {
    "unsupported_media_type": status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    "unsupported_content_encoding": status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
}


@router.post("/v1/ingest", status_code=status.HTTP_202_ACCEPTED)
def ingest(payload: IngestPayload, auth: Auth) -> Accepted:
    """Upsert traces and spans.

    Idempotent by construction: ids come from the client, so a retried export
    merges instead of duplicating. Late-arriving spans extend an existing trace.

    This endpoint opens its own transaction instead of taking the request-scoped
    one. An exporter that gives up and disconnects cancels its request, and a
    request-scoped session that is torn down by that cancellation can be left
    holding SQLite's write lock — which is exactly what a burst of span batches
    did. A transaction owned by this function cannot outlive it.
    """
    traces = [model_to_wire(trace) for trace in payload.traces]
    for trace in traces:
        auth.require_project(trace.get("projectId"))
    with session_scope() as session:
        accepted = service.ingest_traces(session, auth, traces)
    return Accepted(accepted=accepted)


@router.post("/v1/ingest/otlp/v1/traces")
async def ingest_otlp(request: Request, auth: Auth) -> JSONResponse:
    """OTLP/HTTP trace ingestion, JSON and protobuf.

    This is the path an OpenTelemetry exporter is pointed at
    (``OTEL_EXPORTER_OTLP_ENDPOINT=<host>`` + its own ``/v1/traces``), so its
    contract is OTLP's, not ours: the body is read raw, because neither encoding
    is something a pydantic model should be asked to describe.

    The reply is OTLP's too — ``200`` with an empty object on success, because
    exporters treat anything else as a delivery failure and retry, and
    ``partialSuccess`` only when something was actually dropped. Translation and
    storage go through the same service as ``POST /v1/ingest``, so tenancy,
    redaction and idempotency are not re-implemented for the new door.
    """
    body = await request.body()
    try:
        payload = otlp.decode(
            request.headers.get("content-type"),
            body,
            request.headers.get("content-encoding"),
        )
        # The project comes from the API key, never from the payload: a resource
        # attribute must not be able to choose which tenant the spans land in.
        translation = otlp.to_traces(payload, project=auth.project_slug)
    except otlp.OtlpError as exc:
        raise ApiError(
            _OTLP_STATUS.get(exc.code, status.HTTP_400_BAD_REQUEST),
            {
                "error": exc.code,
                "message": exc.message,
                **({"issues": exc.issues} if exc.issues else {}),
            },
        ) from exc

    rejected = translation.rejected_spans
    readable: list[dict[str, Any]] = []
    for trace in translation.traces:
        try:
            auth.require_project(trace.get("projectId"))
        except ApiError:
            rejected += len(trace.get("spans") or [])
            continue
        readable.append(trace)

    if not readable:
        raise invalid_payload(
            [
                {
                    "path": "resourceSpans",
                    "message": "No trace in this request belongs to this project",
                }
            ]
        )

    # Reading the body is why this handler is `async`; storing it is not. Running
    # the synchronous store on the event loop made a single contended SQLite
    # transaction — a five-second lock wait — freeze *every* other request in the
    # process, including the ones queued behind it, and each of those then failed
    # with `database is locked` as well. One `await` in the threadpool bounds the
    # damage to the request that actually waited.
    accepted = await run_in_threadpool(_store_with_retry, auth, readable)
    response: dict[str, Any] = {}
    if rejected:
        # OTLP asks for a human-readable reason, not a machine list; the paths
        # are the first few, and the count is always present.
        paths = ", ".join(str(issue["path"]) for issue in translation.issues[:5])
        response["partialSuccess"] = {
            "rejectedSpans": rejected,
            "errorMessage": f"{rejected} span(s) could not be read: {paths}"[:1024],
        }
    return JSONResponse(
        response, status_code=status.HTTP_200_OK, headers={"x-tracelab-traces": str(accepted)}
    )


def _store_with_retry(auth: Any, traces: list[dict[str, Any]]) -> int:
    """Store a batch, retrying only the failure that is worth retrying.

    ``OperationalError`` here means SQLite's write lock was busy, which is
    transient by definition; anything else is a real bug and is raised on the first
    attempt so it keeps its stack. Postgres reaches this function too and never
    takes the retry, because it does not hand out a single write lock.
    """
    for attempt in range(1, STORE_ATTEMPTS + 1):
        try:
            # One transaction per attempt, owned here: a retry needs a fresh
            # transaction anyway, and nothing of this request's is left open
            # between attempts.
            with session_scope() as session:
                return service.ingest_traces(session, auth, traces)
        except OperationalError:
            if attempt == STORE_ATTEMPTS:
                raise
            logger.warning("busy database while storing spans, attempt %s", attempt)
            time.sleep(STORE_BACKOFF_SECONDS * attempt)
    raise AssertionError("unreachable")  # pragma: no cover


@router.post("/v1/scores", status_code=status.HTTP_202_ACCEPTED)
def ingest_scores(payload: ScoreIngestPayload, session: DbSession, auth: Auth) -> Accepted:
    scores = [model_to_wire(score) for score in payload.scores]
    for score in scores:
        auth.require_project(score.get("projectId"))
    return Accepted(accepted=service.add_scores(session, auth, scores))
