"""Write endpoints: traces, spans and scores."""

from __future__ import annotations

from fastapi import APIRouter, status

from tracelab_server.api.deps import Auth, DbSession
from tracelab_server.api.schemas import (
    Accepted,
    IngestPayload,
    ScoreIngestPayload,
    model_to_wire,
)
from tracelab_server.telemetry import service

router = APIRouter()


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


@router.post("/v1/scores", status_code=status.HTTP_202_ACCEPTED)
def ingest_scores(payload: ScoreIngestPayload, session: DbSession, auth: Auth) -> Accepted:
    scores = [model_to_wire(score) for score in payload.scores]
    for score in scores:
        auth.require_project(score.get("projectId"))
    return Accepted(accepted=service.add_scores(session, auth, scores))
