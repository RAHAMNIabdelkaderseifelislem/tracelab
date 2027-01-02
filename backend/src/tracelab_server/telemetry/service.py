"""Telemetry service: the parity-critical core.

Every function here had a counterpart in the retired TypeScript store
(``apps/api/src/store.ts``, removed in v0.9.0 per ADR-0033) and produced the
same observable result. Where drift was possible, the TypeScript behaviour
is quoted in a comment and, while both implementations lived, the parity
fixture pinned it.

Two deliberate differences from the prototype, both contract decisions:

* **scores are idempotent** — a retried export updates the existing score instead
  of appending a duplicate row.
* **a trace id may not cross projects** — the TypeScript prototype keys traces by
  id alone; here a foreign id is a 403, because tenancy is the point of v0.2.0.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session
from tracelab_core.clock import now, parse_iso, to_iso
from tracelab_core.ids import new_id
from tracelab_core.redact import redact

from tracelab_server.config import get_settings
from tracelab_server.core.errors import forbidden, invalid_payload, not_found
from tracelab_server.core.shaping import project_stats, to_trace_list_item
from tracelab_server.db.models import Score, Span, Trace
from tracelab_server.telemetry import semconv
from tracelab_server.tenancy.service import AuthContext


def _since(epoch_seconds: float) -> datetime:
    """A tz-aware UTC cut-off from an epoch timestamp.

    Written as a helper because the same expression guards both the trace and the
    score windows, and an inline ``__import__`` made that unreadable.
    """
    return datetime.fromtimestamp(epoch_seconds, tz=UTC)


DEFAULT_LIMIT = 50
MAX_LIMIT = 200

#: Escape character for LIKE patterns. A user's `%` or `_` must match itself:
#: without this, ``search=%`` returned the whole project while the reference
#: returned nothing, and ``search=_efund`` matched "refund".
LIKE_ESCAPE = "\\"


def like_literal(value: str) -> str:
    """Escape LIKE metacharacters so the term is matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filter_time(value: str, field: str) -> datetime:
    """Parse a ``from``/``to`` filter, rejecting garbage with a 400.

    The reference silently ignores an unparseable date; the Python API answers
    ``400 invalid_payload`` (a deliberate hardening difference) because silently dropping
    a time filter is how a dashboard lies about a window. What it must never do
    is what it did before this change: raise ``ValueError`` out of the handler
    and answer ``500``.
    """
    from tracelab_server.core.errors import invalid_payload

    try:
        parsed = parse_iso(value)
    except (ValueError, TypeError):
        raise invalid_payload(
            [{"path": field, "message": "Expected an ISO-8601 timestamp"}]
        ) from None
    return parsed


def effective_limit(limit: int | None) -> int:
    """Page size, clamped exactly like the reference.

    ``limit <= 0`` means "no opinion": the reference answers 50 there, not 1.
    """
    if limit is None or limit <= 0:
        return DEFAULT_LIMIT
    return min(limit, MAX_LIMIT)


# ---------------------------------------------------------------------------
# Serialisation (row -> wire)
# ---------------------------------------------------------------------------


def _prune(value: dict[str, Any]) -> dict[str, Any]:
    """Drop nulls so an omitted field stays omitted, as in the reference."""
    return {key: item for key, item in value.items() if item is not None}


def serialize_span(row: Span) -> dict[str, Any]:
    """A span in the shape the TypeScript API returns."""
    return _prune(
        {
            "id": row.id,
            "traceId": row.trace_id,
            "parentId": row.parent_id,
            "name": row.name,
            "type": row.type,
            # The graph identity the span declared (migration 0007); pruned when
            # absent, so a span from an SDK that never named its component simply
            # has no componentId rather than a fabricated one.
            "componentId": row.component_id,
            "startTime": to_iso(row.start_time),
            "endTime": to_iso(row.end_time) if row.end_time else None,
            "durationMs": float(row.duration_ms) if row.duration_ms is not None else None,
            "status": row.status,
            "level": row.level,
            "model": row.model,
            "provider": row.provider,
            "input": row.input,
            "output": row.output,
            "usage": row.usage,
            "costUsd": float(row.cost_usd) if row.cost_usd is not None else None,
            "attributes": row.attributes,
            # Pruned by _prune when empty: spans that arrived over the generic
            # ingest API carry no OTLP mapping metadata, and emitting {} for
            # them would invent a field the TypeScript reference (and the
            # parity golden) does not have — for no information.
            "attributesMeta": row.attributes_meta or None,
            "error": row.error,
        }
    )


def serialize_trace(row: Trace, spans: list[Span], project_slug: str) -> dict[str, Any]:
    payload = {
        "id": row.id,
        "projectId": project_slug,
        "name": row.name,
        "sessionId": row.session_id,
        "userId": row.user_id,
        "timestamp": to_iso(row.timestamp),
        "tags": list(row.tags or []),
        "metadata": row.metadata_,
        "input": row.input,
        "output": row.output,
        "release": row.release,
        "environment": row.environment,
        "bookmarked": bool(row.bookmarked),
        "spans": [serialize_span(span) for span in spans],
    }
    if not payload["bookmarked"]:
        payload.pop("bookmarked")
    return _prune(payload)


def serialize_score(row: Score, project_slug: str) -> dict[str, Any]:
    return _prune(
        {
            "id": row.id,
            "projectId": project_slug,
            "traceId": row.trace_id,
            "spanId": row.span_id,
            "name": row.name,
            "value": float(row.value),
            "dataType": row.data_type,
            "comment": row.comment,
            "source": row.source,
            "evaluatorId": row.evaluator_id,
            "createdAt": to_iso(row.created_at),
        }
    )


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------


def _is_sqlite(session: Session) -> bool:
    return session.get_bind().dialect.name == "sqlite"


def _upsert_trace(session: Session, values: dict[str, Any], ctx: AuthContext) -> None:
    """Insert or merge one trace row, keyed by id.

    Late-arriving spans extend an existing trace, so the merge keeps the original
    creation-time fields when the retry omits them — that is what makes ingest
    idempotent rather than destructive.
    """
    existing = session.get(Trace, values["id"])
    if existing is not None and existing.project_id != ctx.project_id:
        raise forbidden(f"Trace {values['id']} belongs to another project")
    if existing is None:
        session.add(Trace(**values))
        session.flush()
        return
    for key, value in values.items():
        if key in {"id", "org_id", "project_id"}:
            continue
        if value is None and key not in {"session_id", "user_id", "release", "environment"}:
            continue
        setattr(existing, key, value)
    existing.updated_at = now()
    session.flush()


def _upsert_span(session: Session, values: dict[str, Any], ctx: AuthContext) -> None:
    existing = session.get(Span, values["id"])
    if existing is not None:
        if existing.project_id != ctx.project_id or existing.trace_id != values["trace_id"]:
            raise forbidden(f"Span {values['id']} belongs to another project or trace")
        for key, value in values.items():
            if key in {"id", "org_id", "project_id", "trace_id"}:
                continue
            setattr(existing, key, value)
        session.flush()
        return
    session.add(Span(**values))
    session.flush()


def _trace_status(session: Session, trace_id: str, metadata: dict[str, Any] | None) -> str:
    has_error_span = session.scalar(
        select(func.count())
        .select_from(Span)
        .where(Span.trace_id == trace_id, Span.status == "error")
    )
    if has_error_span:
        return "error"
    return "error" if (metadata or {}).get("error") else "ok"


def _redacted(value: Any) -> Any:
    """Apply the SDK's redaction policy to a payload field.

    Exactly the fields the SDK redacts (trace input/output/metadata, span
    input/output/attributes), so a payload posted through the SDK and the same
    payload posted raw are stored identically. Error messages are left alone,
    as they are in the SDK.
    """
    if value is None or not get_settings().server_redaction:
        return value
    return redact(value)


def validate_unique_ids(traces: list[dict[str, Any]]) -> None:
    """Reject a batch that names the same trace or span twice.

    Both implementations used to accept it and keep the last copy, which means a
    client that batched a retry with a changed payload replaced data with no
    signal. A duplicate inside one request is a client bug; say so instead of
    guessing. The same id in two *requests* is an idempotent replay and stays
    accepted.
    """
    issues: list[dict[str, str]] = []
    seen_traces: dict[str, int] = {}
    seen_spans: dict[str, int] = {}
    for index, trace in enumerate(traces):
        trace_id = str(trace.get("id", ""))
        if trace_id in seen_traces:
            issues.append(
                {
                    "path": f"traces.{index}.id",
                    "message": f"Duplicate trace id {trace_id!r}; also at "
                    f"traces.{seen_traces[trace_id]}.id",
                }
            )
        else:
            seen_traces[trace_id] = index
        for span_index, span in enumerate(trace.get("spans") or []):
            span_id = str(span.get("id", ""))
            if span_id in seen_spans:
                issues.append(
                    {
                        "path": f"traces.{index}.spans.{span_index}.id",
                        "message": f"Duplicate span id {span_id!r} in this batch",
                    }
                )
            else:
                seen_spans[span_id] = index
    if issues:
        raise invalid_payload(issues)


def ingest_traces(session: Session, ctx: AuthContext, traces: list[dict[str, Any]]) -> int:
    """Upsert traces and their spans. Returns how many traces were accepted."""
    validate_unique_ids(traces)
    for trace in traces:
        trace_id = trace["id"]
        trace_ts = parse_iso(trace["timestamp"])
        values = {
            "id": trace_id,
            "org_id": ctx.org_id,
            "project_id": ctx.project_id,
            "name": trace["name"],
            "timestamp": trace_ts,
            "session_id": trace.get("sessionId"),
            "user_id": trace.get("userId"),
            "tags": list(trace.get("tags") or []),
            "metadata_": _redacted(trace.get("metadata")),
            "input": _redacted(trace.get("input")),
            "output": _redacted(trace.get("output")),
            "release": trace.get("release"),
            "environment": trace.get("environment"),
            "bookmarked": bool(trace.get("bookmarked") or False),
            "status": "ok",
        }
        _upsert_trace(session, values, ctx)

        for span in trace.get("spans") or []:
            usage = span.get("usage")
            raw_cost = span.get("costUsd")
            meta = span.get("attributesMeta") or span.get("attributes_meta") or {}
            _upsert_span(
                session,
                {
                    "id": span["id"],
                    "org_id": ctx.org_id,
                    "project_id": ctx.project_id,
                    "trace_id": trace_id,
                    "parent_id": span.get("parentId"),
                    "name": span["name"],
                    "type": span["type"],
                    "start_time": parse_iso(span["startTime"]),
                    "end_time": parse_iso(span["endTime"]) if span.get("endTime") else None,
                    "duration_ms": span.get("durationMs"),
                    "status": span.get("status") or "unset",
                    "level": span.get("level"),
                    "model": span.get("model"),
                    "provider": span.get("provider"),
                    "input": _redacted(span.get("input")),
                    "output": _redacted(span.get("output")),
                    "usage": usage,
                    "cost_usd": raw_cost,
                    "attributes": _redacted(span.get("attributes")),
                    # Not redacted: this is our reading of the attributes, not
                    # the attributes themselves, and it holds names rather than
                    # values (mapping version, recognised/unknown keys, OTLP
                    # scope). Redacting a list of key names would be theatre.
                    "attributes_meta": meta,
                    "component_id": meta.get("componentId")
                    or semconv.component_id_of(span.get("attributes")),
                    "error": span.get("error"),
                },
                ctx,
            )

        status = _trace_status(session, trace_id, trace.get("metadata"))
        row = session.get(Trace, trace_id)
        if row is not None and row.status != status:
            row.status = status
    return len(traces)


def score_idempotency_key(
    *,
    project_id: str,
    trace_id: str,
    span_id: str | None,
    name: str,
    source: str,
    evaluator_id: str | None,
) -> str:
    material = "|".join([project_id, trace_id, span_id or "", name, source, evaluator_id or ""])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def add_scores(session: Session, ctx: AuthContext, scores: list[dict[str, Any]]) -> int:
    """Upsert scores. A retried export must not double-count a measurement."""
    created_at = now()
    for score in scores:
        trace_id = score["traceId"]
        trace = session.get(Trace, trace_id)
        if trace is None or trace.project_id != ctx.project_id:
            raise not_found(f"No trace {trace_id}")
        raw_value = score["value"]
        data_type = score.get("dataType") or (
            "boolean" if isinstance(raw_value, bool) else "numeric"
        )
        numeric = (1.0 if raw_value else 0.0) if isinstance(raw_value, bool) else float(raw_value)
        numeric = min(1.0, max(0.0, numeric))
        source = score.get("source") or "api"
        evaluator_id = score.get("evaluatorId")
        span_id = score.get("spanId")
        key = score_idempotency_key(
            project_id=ctx.project_id,
            trace_id=trace_id,
            span_id=span_id,
            name=score["name"],
            source=source,
            evaluator_id=evaluator_id,
        )
        existing = session.scalar(select(Score).where(Score.idempotency_key == key))
        if existing is not None:
            existing.value = numeric
            existing.data_type = data_type
            existing.comment = score.get("comment")
            continue
        session.add(
            Score(
                id=new_id("scr"),
                org_id=ctx.org_id,
                project_id=ctx.project_id,
                trace_id=trace_id,
                span_id=span_id,
                name=score["name"],
                value=numeric,
                data_type=data_type,
                comment=score.get("comment"),
                source=source,
                evaluator_id=evaluator_id,
                idempotency_key=key,
                created_at=created_at,
            )
        )
    session.flush()
    return len(scores)


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------


def encode_cursor(timestamp: str, trace_id: str) -> str:
    """Opaque cursor, base64url of ``timestamp|id`` — same encoding as the TS API."""
    raw = f"{timestamp}|{trace_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str] | None:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    timestamp, _, trace_id = raw.partition("|")
    if not timestamp or not trace_id:
        return None
    return timestamp, trace_id


def _spans_by_trace(session: Session, trace_ids: list[str]) -> dict[str, list[Span]]:
    if not trace_ids:
        return {}
    rows = session.scalars(
        select(Span)
        .where(Span.trace_id.in_(trace_ids))
        .order_by(Span.trace_id, Span.start_time, Span.id)
    ).all()
    grouped: dict[str, list[Span]] = {}
    for span in rows:
        grouped.setdefault(span.trace_id, []).append(span)
    return grouped


def list_traces(
    session: Session,
    ctx: AuthContext,
    *,
    search: str | None = None,
    status: str | None = None,
    tags: list[str] | None = None,
    from_: str | None = None,
    to: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """One page of trace list rows, newest first, cursor-paginated.

    Ordering matches the reference: ``timestamp DESC, id ASC``; the cursor filter
    is ``timestamp < cursor.ts OR (timestamp = cursor.ts AND id > cursor.id)``.
    """
    page_size = effective_limit(limit)
    stmt = select(Trace).where(Trace.project_id == ctx.project_id)
    if search:
        # Name matching is case-insensitive (both sides lowered); id matching is
        # literal, as in the reference. Both escape LIKE metacharacters.
        stmt = stmt.where(
            func.lower(Trace.name).like(f"%{like_literal(search.lower())}%", escape=LIKE_ESCAPE)
            | cast(Trace.id, String).like(f"%{like_literal(search)}%", escape=LIKE_ESCAPE)
        )
    if status in {"ok", "error"}:
        stmt = stmt.where(Trace.status == status)
    if from_:
        stmt = stmt.where(Trace.timestamp >= _filter_time(from_, "from"))
    if to:
        stmt = stmt.where(Trace.timestamp <= _filter_time(to, "to"))
    for tag in tags or []:
        stmt = stmt.where(
            cast(Trace.tags, String).like(f'%"{like_literal(tag)}"%', escape=LIKE_ESCAPE)
        )
    if cursor:
        decoded = decode_cursor(cursor)
        if decoded is None:
            from tracelab_server.core.errors import invalid_payload

            raise invalid_payload([{"path": "cursor", "message": "Malformed cursor"}])
        cursor_ts, cursor_id = decoded
        cursor_dt = parse_iso(cursor_ts)
        stmt = stmt.where(
            (Trace.timestamp < cursor_dt)
            | ((Trace.timestamp == cursor_dt) & (Trace.id > cursor_id))
        )
    stmt = stmt.order_by(Trace.timestamp.desc(), Trace.id.asc()).limit(page_size + 1)

    rows = session.scalars(stmt).all()
    has_more = len(rows) > page_size
    page = rows[:page_size]
    spans = _spans_by_trace(session, [row.id for row in page])
    items = [
        to_trace_list_item(serialize_trace(row, spans.get(row.id, []), ctx.project_slug))
        for row in page
    ]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(last["timestamp"], last["id"])
    return {"items": items, "nextCursor": next_cursor}


def get_trace(session: Session, ctx: AuthContext, trace_id: str) -> dict[str, Any]:
    row = session.get(Trace, trace_id)
    if row is None or row.project_id != ctx.project_id:
        raise not_found(f"No trace {trace_id}")
    spans = session.scalars(
        select(Span).where(Span.trace_id == trace_id).order_by(Span.start_time, Span.id)
    ).all()
    return serialize_trace(row, list(spans), ctx.project_slug)


def list_scores(session: Session, ctx: AuthContext, trace_id: str) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Score)
        .where(Score.project_id == ctx.project_id, Score.trace_id == trace_id)
        .order_by(Score.created_at, Score.id)
    ).all()
    return [serialize_score(row, ctx.project_slug) for row in rows]


def stats(session: Session, ctx: AuthContext, window_hours: int = 24) -> dict[str, Any]:
    """Project statistics over a window, computed exactly like the reference."""
    since = now().timestamp() - window_hours * 3600
    traces = session.scalars(
        select(Trace).where(
            Trace.project_id == ctx.project_id,
            Trace.timestamp >= _since(since),
        )
    ).all()
    spans = _spans_by_trace(session, [row.id for row in traces])
    trace_docs = [serialize_trace(row, spans.get(row.id, []), ctx.project_slug) for row in traces]
    score_rows = session.scalars(
        select(Score).where(
            Score.project_id == ctx.project_id,
            Score.created_at >= _since(since),
        )
    ).all()
    scores = [serialize_score(row, ctx.project_slug) for row in score_rows]
    return project_stats(
        project_id=ctx.project_slug,
        window_hours=window_hours,
        traces=trace_docs,
        scores=scores,
    )


def reprice_trace(session: Session, trace_id: str) -> int:
    """Recompute span costs from the current price book (job handler).

    Unknown models keep their stored cost: "we do not know" must not silently
    become "free".
    """
    from tracelab_core.cost import compute_cost_usd

    spans = session.scalars(select(Span).where(Span.trace_id == trace_id)).all()
    updated = 0
    for span in spans:
        cost = compute_cost_usd(span.model, span.usage)
        if cost is not None and cost != span.cost_usd:
            span.cost_usd = cost
            updated += 1
    return updated
