"""What we actually observed, as opposed to what the reply claimed.

The observability level has two sources and they are not equal:

* **What the reply revealed** — tool calls, token usage, retrieved context in the
  HTTP body. A target that answers with JSON can reveal a lot without being
  instrumented at all. This is what ``run_cases.level`` stores.
* **What we observed** — spans that arrived for the trace id we sent in
  ``traceparent``. This can only come from an instrumented target, and it is the
  evidence that makes a case ``L2``.

Neither number is asserted by the caller. This module reads the spans table and
answers, so a target whose README claims full tracing but sends nothing is ``L0`` —
which is the honest answer, and the one the release is judged on.

Late evidence counts
--------------------
Exporters batch: spans often arrive a second or two *after* the response that
produced them. So the level is derived when it is read, not frozen when the case
finished; ``run.level`` is a snapshot taken at completion, and a span that lands
afterwards still raises what a reader sees. Freezing the earlier answer would make
"instrumented" depend on export timing, which is not a property of the target.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracelab_server.db.models import RunCase, Span

#: Weakest first. A run reports the weakest level across its cases.
LEVEL_ORDER: dict[str, int] = {"L0": 0, "L1": 1, "L2": 2}


def span_counts(session: Session, trace_ids: list[str]) -> dict[str, int]:
    """How many spans we hold for each trace id, in one query."""
    wanted = [trace for trace in trace_ids if trace]
    if not wanted:
        return {}
    rows = session.execute(
        select(Span.trace_id, func.count()).where(Span.trace_id.in_(wanted)).group_by(Span.trace_id)
    ).all()
    return {str(trace_id): int(count) for trace_id, count in rows}


def case_span_counts(session: Session, cases: list[RunCase]) -> dict[str, int]:
    """Span count per case id, for the cases that carry a trace id."""
    counts = span_counts(session, [case.trace_id or "" for case in cases])
    return {case.id: counts.get(case.trace_id or "", 0) for case in cases}


def effective_level(reply_level: str | None, span_count: int) -> str:
    """The level a reader should see.

    Spans are the strongest evidence there is, so any span makes the case ``L2``
    regardless of what the reply revealed. Otherwise the reply's own level stands,
    and a case with neither is ``L0``.
    """
    if span_count > 0:
        return "L2"
    level = (reply_level or "L0").upper()
    return level if level in LEVEL_ORDER else "L0"


def weakest(levels: list[str]) -> str:
    """The weakest level in the list — how a run reports itself."""
    if not levels:
        return "L0"
    return min(levels, key=lambda level: LEVEL_ORDER.get(level, 0))


def run_evidence(session: Session, cases: list[RunCase]) -> dict[str, object]:
    """The per-run summary a report needs: how much of it is observed."""
    counts = case_span_counts(session, cases)
    levels = [effective_level(case.level, counts.get(case.id, 0)) for case in cases]
    return {
        "level": weakest(levels),
        "cases": len(cases),
        "casesWithSpans": sum(1 for count in counts.values() if count),
        "spans": sum(counts.values()),
    }
