"""Write endpoints: traces, spans, scores, and OTLP/HTTP."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas import (
    Accepted,
    IngestPayload,
    ScoreIngestPayload,
    model_to_wire,
)
from tracelab_server.core.errors import ApiError, invalid_payload
from tracelab_server.telemetry import otlp, service

router = APIRouter()

#: OTLP's own vocabulary for a request it could not read, mapped onto HTTP.
_OTLP_STATUS = {
    "unsupported_media_type": status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    "unsupported_content_encoding": status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
}


@router.post("/v1/ingest", status_code=status.HTTP_202_ACCEPTED)
def ingest(payload: IngestPayload, session: DbSession, auth: Auth) -> Accepted:
    """Upsert traces and spans.

    Idempotent by construction: ids come from the client, so a retried export
    merges instead of duplicating. Late-arriving spans extend an existing trace.
    """
    traces = [model_to_wire(trace) for trace in payload.traces]
    for trace in traces:
        auth.require_project(trace.get("projectId"))
    accepted = service.ingest_traces(session, auth, traces)
    return Accepted(accepted=accepted)


@router.post("/v1/ingest/otlp/v1/traces")
async def ingest_otlp(request: Request, session: DbSession, auth: Auth) -> JSONResponse:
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

    accepted = service.ingest_traces(session, auth, readable)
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


@router.post("/v1/scores", status_code=status.HTTP_202_ACCEPTED)
def ingest_scores(payload: ScoreIngestPayload, session: DbSession, auth: Auth) -> Accepted:
    scores = [model_to_wire(score) for score in payload.scores]
    for score in scores:
        auth.require_project(score.get("projectId"))
    return Accepted(accepted=service.add_scores(session, auth, scores))
