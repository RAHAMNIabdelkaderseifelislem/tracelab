"""Wire schemas.

Field names are camelCase on the wire and snake_case in Python, exactly like the
TypeScript contract. Unknown fields are **rejected** rather than ignored: silently
dropping a misspelled ``sessionID`` is how a customer loses data for a week.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel
from tracelab_core.clock import parse_iso

SpanType = Literal[
    "llm",
    "tool",
    "retriever",
    "agent",
    "chain",
    "embedding",
    "event",
    "memory",
    "guardrail",
    "handoff",
]
SpanStatus = Literal["ok", "error", "unset"]
ScoreSource = Literal["api", "evaluator", "human"]
ScoreDataType = Literal["numeric", "boolean", "categorical"]


class WireModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        str_strip_whitespace=False,
    )


def _validate_iso(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Expected an ISO-8601 date-time string")
    try:
        parse_iso(value)
    except ValueError as exc:  # pragma: no cover - message shape asserted in tests
        raise ValueError("Expected an ISO-8601 date-time string") from exc
    return value


class TokenUsage(WireModel):
    input: int | None = Field(default=None, ge=0)
    output: int | None = Field(default=None, ge=0)
    cache_read: int | None = Field(default=None, ge=0)
    cache_write: int | None = Field(default=None, ge=0)
    total: int | None = Field(default=None, ge=0)


class SpanError(WireModel):
    type: str | None = None
    message: str
    stack: str | None = None


class SpanIn(WireModel):
    id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)
    parent_id: str | None = None
    name: str = Field(min_length=1, max_length=256)
    type: SpanType
    start_time: str
    end_time: str | None = None
    duration_ms: float | None = Field(default=None, ge=0)
    status: SpanStatus = "unset"
    level: int | None = Field(default=None, ge=0)
    model: str | None = None
    provider: str | None = None
    input: Any | None = None
    output: Any | None = None
    usage: TokenUsage | None = None
    cost_usd: float | None = Field(default=None, ge=0)
    attributes: dict[str, Any] | None = None
    attributes_meta: dict[str, Any] | None = None
    error: SpanError | None = None

    _check_start = field_validator("start_time")(_validate_iso)
    _check_end = field_validator("end_time")(_validate_iso)

    @field_validator("type", mode="before")
    @classmethod
    def _accept_product_aliases(cls, value: Any) -> Any:
        """Accept the product spelling of a kind and store the wire spelling.

        The product words are *model* and *retrieval*; the stored words are
        ``llm`` and ``retriever``. Both are accepted on input so an
        instrumentor written against the release notes does not have to know
        which era named the column; only the wire spelling is ever stored, so the
        vocabulary in the database does not fork.
        """
        if isinstance(value, str):
            from tracelab_server.telemetry.semconv import canonical_kind

            canonical = canonical_kind(value)
            if canonical is not None:
                return canonical
        return value


class TraceIn(WireModel):
    id: str = Field(min_length=1)
    #: Required, as in the TypeScript schema: an ingest without a project is a
    #: bug in the client, not something to default away silently.
    project_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    session_id: str | None = None
    user_id: str | None = None
    timestamp: str
    tags: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] | None = None
    input: Any | None = None
    output: Any | None = None
    release: str | None = None
    environment: str | None = None
    bookmarked: bool | None = None

    _check_timestamp = field_validator("timestamp")(_validate_iso)


class TraceWithSpans(TraceIn):
    spans: list[SpanIn] = Field(default_factory=list, max_length=500)


class IngestPayload(WireModel):
    traces: list[TraceWithSpans] = Field(min_length=1, max_length=200)


class ScoreIn(WireModel):
    trace_id: str = Field(min_length=1)
    span_id: str | None = None
    name: str = Field(min_length=1, max_length=128)
    value: float | bool
    data_type: ScoreDataType | None = None
    comment: str | None = Field(default=None, max_length=4000)
    source: ScoreSource = "api"
    evaluator_id: str | None = None
    project_id: str | None = Field(default=None, min_length=1, max_length=128)


class ScoreIngestPayload(WireModel):
    scores: list[ScoreIn] = Field(min_length=1, max_length=500)


class JobRequest(WireModel):
    kind: Literal["trace.reprice", "project.recost"]
    payload: dict[str, Any] = Field(default_factory=dict)


class Accepted(BaseModel):
    accepted: int


def model_to_wire(model: BaseModel) -> dict[str, Any]:
    """camelCase dict with nulls dropped.

    The reference implementation stores and returns exactly what the client sent,
    so a field the client omitted must stay omitted — otherwise ``null`` and
    "absent" become observably different between the two backends.
    """
    return model.model_dump(by_alias=True, mode="python", exclude_none=True)


def iso_or_none(value: datetime | None) -> str | None:
    from tracelab_core.clock import to_iso

    return to_iso(value) if value is not None else None
