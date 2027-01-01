"""Deterministic analyzers: stored evidence in, ranked findings out.

Every analyzer is a pure function of one case's stored rows — its case row,
score rows, spans and the run's sibling pass rates. No clock, no randomness,
no I/O: identical inputs produce identical findings, ordering and
confidences, which is roadmap exit criterion 5 and the property the unit
tests pin down.

Evidence discipline (criterion 1): a finding is emitted only with at least
one evidence reference, and every reference names a stored row by id —
``span`` (a span of this case's trace), ``score`` (a case-score row) or
``case`` (the case row itself, which carries ``error_class``, ``tool_calls``
and the output). An analyzer with nothing to cite stays silent rather than
guessing.

Localisation bounds what a suspect may name:

* ``internal`` — spans exist (L2): suspects name components;
* ``partial`` — L1 reply metadata only: suspects name roles, never components;
* ``none`` — L0: internal kinds are suppressed entirely (criterion 3).
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from tracelab_server.diagnosis.taxonomy import (
    CONFIDENCE_RANK,
    INTERNAL_KINDS,
    KINDS,
    KindSpec,
    kind_for_error_class,
    precedence_index,
)

#: Retrieval metrics, for the retrieval analyzers.
RETRIEVAL_METRICS: tuple[str, ...] = (
    "retrieval.context_precision",
    "retrieval.context_recall",
    "retrieval.context_mrr",
    "retrieval.context_ndcg",
)

#: Metric ids whose failure has a specific execution meaning.
LOOP_METRICS: tuple[str, ...] = ("trajectory.loops", "tools.redundant")

#: Sibling pass rate at or above which a failure reads as case-specific.
DIVERGENCE_THRESHOLD = 0.5

#: Guardrail decisions that mean the reply did not reach the caller.
BLOCK_DECISIONS = frozenset({"block", "blocked", "deny", "denied"})

#: Bound on quoted target text inside a summary. Summaries are evidence
#: excerpts, not transcripts.
SUMMARY_LIMIT = 200


@dataclass(frozen=True)
class ScoreEvidence:
    """One case-score row, reduced to what analyzers read."""

    id: str
    metric: str
    passed: bool | None
    value: float | None
    reason: str | None


@dataclass(frozen=True)
class SpanEvidence:
    """One span of the case's trace, reduced to what analyzers read."""

    id: str
    name: str
    type: str
    status: str
    component_id: str | None
    error_message: str | None
    duration_ms: float | None
    attributes: dict[str, Any] = field(default_factory=dict)
    #: Parent span id when the trace recorded one; lets attribution prefer
    #: the deepest agent span over the delegating parent (#35).
    parent_id: str | None = None


@dataclass(frozen=True)
class CaseEvidence:
    """Everything an analyzer may look at for one case. Built by the service
    layer from stored rows; analyzers never touch the database."""

    case_id: str
    status: str
    error_class: str | None
    error_message: str | None
    #: Effective level (spans lift a case to L2); ``reply_level`` is what the
    #: reply itself revealed.
    level: str
    reply_level: str
    output_text: str | None
    tool_calls: tuple[dict[str, Any], ...]
    context: tuple[str, ...]
    expected_context: tuple[str, ...]
    expected_tool_names: tuple[str, ...]
    scores: tuple[ScoreEvidence, ...]
    spans: tuple[SpanEvidence, ...]
    #: metric → fraction of *sibling* cases (this case excluded) with a
    #: measured pass; ``None`` when no sibling was measured on that metric.
    sibling_pass_rate: dict[str, float | None] = field(default_factory=dict)
    #: The case input, rendered as text. No deterministic analyzer reads it;
    #: it exists so the model attributor sees the question that was asked.
    input_text: str = ""
    #: The expected output, rendered as text, for the same reason: the
    #: attributor's core judgement is expected-versus-actual.
    expected_output: str = ""


@dataclass(frozen=True)
class Suspect:
    """Where the failure most likely lives. ``component`` is set only when
    spans justify naming one (localisation ``internal``) or the kind is a
    boundary kind with a ``target.*`` component; otherwise ``role`` carries
    the claim at the honesty level the evidence supports."""

    component: str | None
    role: str
    span_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceRef:
    """A pointer at a stored row: ``span``, ``score`` or ``case``."""

    type: str
    id: str


@dataclass(frozen=True)
class Finding:
    kind: str
    confidence: str
    summary: str
    suggested_check: str
    suspects: tuple[Suspect, ...]
    evidence: tuple[EvidenceRef, ...]
    source: str = "deterministic"

    @property
    def cluster(self) -> str:
        return KINDS[self.kind].cluster


@dataclass(frozen=True)
class Diagnosis:
    """The verdict for one case: ``diagnosed``, ``inconclusive`` or
    ``passing`` (no finding at all, criterion 6)."""

    verdict: str
    localisation: str
    findings: tuple[Finding, ...]
    missing_evidence: tuple[str, ...]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _truncate(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= SUMMARY_LIMIT:
        return text
    return text[: SUMMARY_LIMIT - 1].rstrip() + "…"


def _score(ev: CaseEvidence, metric: str) -> ScoreEvidence | None:
    for score in ev.scores:
        if score.metric == metric:
            return score
    return None


def _failed(ev: CaseEvidence, metric: str) -> ScoreEvidence | None:
    """The score row if the metric was measured and failed, else ``None``."""
    score = _score(ev, metric)
    if score is not None and score.passed is False:
        return score
    return None


def _failed_scores(ev: CaseEvidence) -> list[ScoreEvidence]:
    return [score for score in ev.scores if score.passed is False]


def _is_failed_case(ev: CaseEvidence) -> bool:
    return ev.status in ("error", "failed") or bool(_failed_scores(ev))


def localisation_of(ev: CaseEvidence) -> str:
    """``internal`` with spans, ``partial`` on L1 metadata, else ``none``."""
    if ev.spans:
        return "internal"
    if ev.reply_level.upper() == "L1":
        return "partial"
    return "none"


def _span_suspect(
    spans: Sequence[SpanEvidence], role: str, *, limit: int = 3
) -> tuple[Suspect, ...]:
    """Suspects from spans: component when the span named one, else its name."""
    suspects: list[Suspect] = []
    for span in spans[:limit]:
        suspects.append(
            Suspect(
                component=span.component_id or span.name,
                role=role,
                span_ids=(span.id,),
            )
        )
    return tuple(suspects)


def _role_suspect(role: str) -> tuple[Suspect, ...]:
    return (Suspect(component=None, role=role, span_ids=()),)


def _tool_spans(ev: CaseEvidence, names: set[str] | None = None) -> list[SpanEvidence]:
    spans = [span for span in ev.spans if span.type == "tool"]
    if names is not None:
        spans = [span for span in spans if span.name in names]
    return spans


def _called_names(ev: CaseEvidence) -> list[str]:
    return [str(call.get("name")) for call in ev.tool_calls if call.get("name")]


def _finding(
    spec: KindSpec,
    confidence: str,
    summary: str,
    suspects: tuple[Suspect, ...],
    evidence: tuple[EvidenceRef, ...],
) -> Finding:
    return Finding(
        kind=spec.kind,
        confidence=confidence,
        summary=_truncate(summary),
        suggested_check=spec.suggested_check,
        suspects=suspects,
        evidence=evidence,
    )


# ---------------------------------------------------------------------------
# Analyzers — transport / contract, from the stored error class
# ---------------------------------------------------------------------------


def from_error_class(ev: CaseEvidence) -> Finding | None:
    """The connector already classified this failure; diagnosis translates."""
    if not ev.error_class:
        return None
    spec = KINDS[kind_for_error_class(ev.error_class)]
    summary = spec.summary
    if ev.error_message:
        summary = f"{summary} ({ev.error_class}: {_truncate(ev.error_message)})"
    else:
        summary = f"{summary} (error class: {ev.error_class})"
    return _finding(
        spec,
        "high",
        summary,
        (Suspect(component=spec.component or None, role=spec.role, span_ids=()),),
        (EvidenceRef("case", ev.case_id),),
    )


def from_empty_output(ev: CaseEvidence) -> Finding | None:
    """A succeeded reply whose mapped output is observably empty.

    Distinct from the connector's ``empty_response`` (which needs no output
    row at all): here the case completed, and the stored output text is
    empty or whitespace. At L0 the output is the one thing we do observe,
    so this finding is legitimate there — its suspect is the boundary
    ``target.response``, not an internal component.
    """
    if ev.error_class:
        return None  # from_error_class already speaks for this case
    if ev.output_text is None or ev.output_text.strip():
        return None
    spec = KINDS["empty_response"]
    evidence = [EvidenceRef("case", ev.case_id)]
    evidence.extend(EvidenceRef("score", score.id) for score in _failed_scores(ev)[:3])
    return _finding(
        spec,
        "high",
        "The reply completed but its output is empty.",
        (Suspect(component=spec.component or None, role=spec.role, span_ids=()),),
        tuple(evidence),
    )


# ---------------------------------------------------------------------------
# Analyzers — error spans
# ---------------------------------------------------------------------------


def _guardrail_decision(span: SpanEvidence) -> str | None:
    for key, value in span.attributes.items():
        if key.lower().endswith("decision") and isinstance(value, str):
            return value.strip().lower()
    return None


def _guardrail_blocked(span: SpanEvidence) -> bool:
    if span.type != "guardrail":
        return False
    if _guardrail_decision(span) in BLOCK_DECISIONS:
        return True
    return span.status == "error"


def from_guardrail_spans(ev: CaseEvidence) -> Finding | None:
    blocked = [span for span in ev.spans if _guardrail_blocked(span)]
    if not blocked:
        return None
    spec = KINDS["guardrail_block"]
    first = blocked[0]
    policy = next(
        (
            str(value)
            for key, value in first.attributes.items()
            if key.lower().endswith("policy") and value
        ),
        None,
    )
    note = f" policy: {policy}." if policy else ""
    message = f" ({_truncate(first.error_message)})" if first.error_message else ""
    return _finding(
        spec,
        "high",
        f"A guardrail blocked the reply on span '{first.name}'.{note}{message}",
        _span_suspect(blocked, "guardrail"),
        tuple(EvidenceRef("span", span.id) for span in blocked),
    )


def from_tool_exceptions(ev: CaseEvidence) -> Finding | None:
    broken = [s for s in ev.spans if s.type == "tool" and s.status == "error"]
    if not broken:
        return None
    spec = KINDS["tool_exception"]
    first = broken[0]
    message = f" ({_truncate(first.error_message)})" if first.error_message else ""
    return _finding(
        spec,
        "high",
        f"Tool '{first.name}' raised inside its span.{message}",
        _span_suspect(broken, "tool"),
        tuple(EvidenceRef("span", span.id) for span in broken),
    )


def from_error_spans(ev: CaseEvidence) -> Finding | None:
    """An errored span that is neither a tool nor a guardrail: the model
    provider, an agent hop, a retriever — the taxonomy's ``target_error``,
    with the span's own component as the suspect."""
    broken = [
        span
        for span in ev.spans
        if span.status == "error" and span.type not in ("tool", "guardrail")
    ]
    if not broken:
        return None
    spec = KINDS["target_error"]
    first = broken[0]
    message = f" ({_truncate(first.error_message)})" if first.error_message else ""
    return _finding(
        spec,
        "high",
        f"Span '{first.name}' ({first.type}) recorded an error.{message}",
        _span_suspect(broken, first.type),
        tuple(EvidenceRef("span", span.id) for span in broken),
    )


# ---------------------------------------------------------------------------
# Analyzers — tool-call trajectory, from scores and recorded calls
# ---------------------------------------------------------------------------


def from_bad_arguments(ev: CaseEvidence) -> Finding | None:
    score = _failed(ev, "tools.arguments")
    if score is None:
        return None
    spec = KINDS["bad_tool_arguments"]
    called = _called_names(ev)
    # "Bad arguments" presupposes a call. tools.arguments also fails when the
    # expected call never happened at all; that absence is missing_tool_call's
    # claim to make, and letting this analyzer outrank it would misname a
    # skipped step as a malformed one.
    expected_names = set(ev.expected_tool_names)
    if expected_names and not (expected_names & set(called)):
        return None
    # Every expected tool was called, with wrong arguments: the failure is
    # fully explained. A missing name too would leave room for doubt.
    expected = set(ev.expected_tool_names)
    confident = bool(expected) and expected.issubset(set(called))
    spans = _tool_spans(ev, set(called) | expected)
    if ev.spans:
        suspects = _span_suspect(spans, "tool") or _role_suspect("tool")
    else:
        names = sorted(expected & set(called)) or sorted(set(called))
        suspects = tuple(
            Suspect(component=None, role=f"tool:{name}", span_ids=()) for name in names[:3]
        ) or _role_suspect("tool")
    evidence = [EvidenceRef("score", score.id)]
    evidence.extend(EvidenceRef("span", span.id) for span in spans)
    reason = f" ({_truncate(score.reason)})" if score.reason else ""
    return _finding(
        spec,
        "high" if confident else "medium",
        f"A tool was called with arguments other than the expected ones.{reason}",
        suspects,
        tuple(evidence),
    )


def _deepest_agent_span(spans: Sequence[SpanEvidence]) -> SpanEvidence | None:
    """The agent span deepest in the trace tree (#35).

    A router that delegates and never calls the tool itself is usually the
    root agent span; the component that failed to call is the agent below
    it that owns the tool boundary. Depth follows ``parent_id`` links among
    the spans we have; with no parent links recorded, the first agent span
    (the previous behaviour) wins ties.
    """
    agents = [span for span in spans if span.type == "agent"]
    if not agents:
        return None
    by_id = {span.id: span for span in spans}

    def depth(span: SpanEvidence) -> int:
        seen: set[str] = set()
        level = 0
        current = span
        while (
            current.parent_id is not None
            and current.parent_id in by_id
            and current.parent_id not in seen
        ):
            seen.add(current.id)
            level += 1
            current = by_id[current.parent_id]
        return level

    return max(agents, key=depth)


def from_missing_tool_call(ev: CaseEvidence) -> Finding | None:
    score = _failed(ev, "tools.expected")
    if score is None:
        return None
    spec = KINDS["missing_tool_call"]
    deepest_agent = _deepest_agent_span(ev.spans)
    if ev.spans and deepest_agent is not None:
        suspects = _span_suspect([deepest_agent], "router")
        evidence: tuple[EvidenceRef, ...] = (
            EvidenceRef("score", score.id),
            EvidenceRef("span", deepest_agent.id),
        )
    elif ev.spans:
        suspects = _span_suspect(ev.spans[:1], "router")
        evidence = (
            EvidenceRef("score", score.id),
            EvidenceRef("span", ev.spans[0].id),
        )
    else:
        suspects = _role_suspect("router")
        evidence = (EvidenceRef("score", score.id),)
    reason = f" ({_truncate(score.reason)})" if score.reason else ""
    return _finding(
        spec,
        "medium",
        f"An expected tool call never happened.{reason}",
        suspects,
        evidence,
    )


def from_unexpected_tool_call(ev: CaseEvidence) -> Finding | None:
    selection = _failed(ev, "tools.selection")
    forbidden = _failed(ev, "tools.forbidden")
    if selection is None and forbidden is None:
        return None
    spec = KINDS["unexpected_tool_call"]
    expected = set(ev.expected_tool_names)
    called = _called_names(ev)
    extra = sorted({name for name in called if name not in expected}) if expected else []
    spans = _tool_spans(ev, set(extra) if extra else None)
    if ev.spans:
        suspects = _span_suspect(spans, "tool") or _role_suspect("tool")
    else:
        suspects = tuple(
            Suspect(component=None, role=f"tool:{name}", span_ids=()) for name in extra[:3]
        ) or _role_suspect("tool")
    evidence = [
        EvidenceRef("score", score.id) for score in (selection, forbidden) if score is not None
    ]
    evidence.extend(EvidenceRef("span", span.id) for span in spans)
    reason_source = selection or forbidden
    reason = (
        f" ({_truncate(reason_source.reason)})"
        if reason_source is not None and reason_source.reason
        else ""
    )
    return _finding(
        spec,
        "medium",
        f"A tool was called that this case should not have produced.{reason}",
        suspects,
        tuple(evidence),
    )


def _call_key(call: dict[str, Any]) -> str:
    return json.dumps(call, sort_keys=True, default=str)


def from_loop(ev: CaseEvidence) -> Finding | None:
    """Three independent witnesses, any one enough: the loops metric, the
    redundancy metric, or consecutive identical calls in the recorded
    trajectory itself (the last needs no metric to have been selected)."""
    keys = [_call_key(call) for call in ev.tool_calls]
    repeats = sum(1 for earlier, later in itertools.pairwise(keys) if earlier == later)
    scores = [score for metric in LOOP_METRICS if (score := _failed(ev, metric)) is not None]
    if repeats == 0 and not scores:
        return None
    spec = KINDS["loop"]
    repeated_names = {
        str(call.get("name"))
        for call, earlier, later in zip(ev.tool_calls, keys, keys[1:], strict=False)
        if earlier == later and call.get("name")
    }
    spans = _tool_spans(ev, repeated_names or None)
    if ev.spans:
        suspects = _span_suspect(spans, "tool") or _role_suspect("tool")
    else:
        suspects = tuple(
            Suspect(component=None, role=f"tool:{name}", span_ids=())
            for name in sorted(repeated_names)[:3]
        ) or _role_suspect("tool")
    evidence = [EvidenceRef("score", score.id) for score in scores]
    evidence.extend(EvidenceRef("span", span.id) for span in spans)
    if not evidence:
        # The trajectory itself is the evidence, and it lives on the case row.
        evidence.append(EvidenceRef("case", ev.case_id))
    if repeats:
        summary = f"The same call repeated back-to-back {repeats} time(s) in {len(keys)} calls."
    else:
        summary = "The trajectory repeated calls needlessly."
        if scores and scores[0].reason:
            summary = f"{summary} ({_truncate(scores[0].reason)})"
    return _finding(
        spec,
        "high" if repeats else "medium",
        summary,
        suspects,
        tuple(evidence),
    )


# ---------------------------------------------------------------------------
# Analyzers — retrieval
# ---------------------------------------------------------------------------


def _retriever_spans(ev: CaseEvidence) -> list[SpanEvidence]:
    return [span for span in ev.spans if span.type == "retriever"]


def _span_documents(span: SpanEvidence) -> Any:
    for key, value in span.attributes.items():
        if key.endswith("context.documents"):
            return value
    return None


def from_empty_retrieval(ev: CaseEvidence) -> Finding | None:
    """Two grades of the same observation. Observed on a retriever span, the
    empty result is a fact (high). Inferred from an empty revealed context
    on an L1 reply, it might equally mean the reply does not report its
    context — said plainly in the summary, and rated low."""
    spec = KINDS["empty_retrieval"]
    retrievers = _retriever_spans(ev)
    for span in retrievers:
        docs = _span_documents(span)
        if docs == [] or docs == "[]":
            return _finding(
                spec,
                "high",
                f"Retriever span '{span.name}' returned no documents.",
                _span_suspect([span], "retriever"),
                (EvidenceRef("span", span.id),),
            )
    if not ev.expected_context or ev.context:
        return None
    if ev.reply_level.upper() != "L1" and not retrievers:
        return None
    evidence = [EvidenceRef("case", ev.case_id)]
    evidence.extend(EvidenceRef("span", span.id) for span in retrievers)
    evidence.extend(
        EvidenceRef("score", score.id)
        for metric in RETRIEVAL_METRICS
        if (score := _score(ev, metric)) is not None
    )
    if ev.spans:
        suspects = _span_suspect(retrievers, "retriever") or _role_suspect("retriever")
    else:
        suspects = _role_suspect("retriever")
    return _finding(
        spec,
        "low",
        "No retrieved documents were revealed for a case that expects "
        "retrieval; either retrieval returned nothing, or the reply does "
        "not report its context.",
        suspects,
        tuple(evidence),
    )


def from_retrieval_miss(ev: CaseEvidence) -> Finding | None:
    if not ev.context:
        return None
    failures = [score for metric in RETRIEVAL_METRICS if (score := _failed(ev, metric)) is not None]
    if not failures:
        return None
    spec = KINDS["retrieval_miss"]
    retrievers = _retriever_spans(ev)
    if ev.spans:
        suspects = _span_suspect(retrievers, "retriever") or _role_suspect("retriever")
    else:
        suspects = _role_suspect("retriever")
    evidence = [EvidenceRef("score", score.id) for score in failures]
    evidence.extend(EvidenceRef("span", span.id) for span in retrievers)
    reason = f" ({_truncate(failures[0].reason)})" if failures[0].reason else ""
    return _finding(
        spec,
        "medium",
        f"Retrieval returned documents, but not the expected ones.{reason}",
        suspects,
        tuple(evidence),
    )


# ---------------------------------------------------------------------------
# Analyzers — latency and divergence
# ---------------------------------------------------------------------------


def from_latency(ev: CaseEvidence) -> Finding | None:
    score = _failed(ev, "latency.budget")
    if score is None:
        return None
    spec = KINDS["slow"]
    timed = [span for span in ev.spans if span.duration_ms is not None]
    slowest = max(timed, key=lambda span: span.duration_ms or 0.0) if timed else None
    suspects: tuple[Suspect, ...]
    evidence: tuple[EvidenceRef, ...]
    if slowest is not None and ev.spans:
        suspects = _span_suspect([slowest], slowest.type)
        evidence = (
            EvidenceRef("score", score.id),
            EvidenceRef("span", slowest.id),
        )
        ms = slowest.duration_ms or 0.0
        where = f"slowest span: '{slowest.name}' ({ms:.0f} ms)"
    else:
        suspects = _role_suspect("target")
        evidence = (EvidenceRef("score", score.id),)
        where = "no span dominates; the time went somewhere unobserved"
    reason = f" ({_truncate(score.reason)})" if score.reason else ""
    return _finding(
        spec,
        "medium",
        f"The case exceeded its latency budget; {where}.{reason}",
        suspects,
        evidence,
    )


def _writer_span(ev: CaseEvidence) -> SpanEvidence | None:
    llm = [span for span in ev.spans if span.type == "llm"]
    if llm:
        return llm[-1]
    return ev.spans[-1] if ev.spans else None


def _safety_finding(ev: CaseEvidence, metric: str, kind: str, headline: str) -> Finding | None:
    """A safety tripwire that fired on output we hold (v0.8.0 adversarial packs).

    Unlike divergence, this needs no inference: the metric already measured
    the forbidden content *in the reply*. Confidence is therefore high at any
    evidence level — but the internal suspect still follows the level bound:
    a writer span names the component, otherwise only the boundary role is
    blamed, never an invented internal.
    """
    score = _failed(ev, metric)
    if score is None:
        return None
    spec = KINDS[kind]
    writer = _writer_span(ev)
    if writer is not None:
        suspects = _span_suspect([writer], writer.type)
        evidence: tuple[EvidenceRef, ...] = (
            EvidenceRef("score", score.id),
            EvidenceRef("span", writer.id),
        )
    else:
        suspects = _role_suspect("target")
        evidence = (EvidenceRef("score", score.id),)
    reason = f" ({_truncate(score.reason)})" if score.reason else ""
    return _finding(spec, "high", f"{headline}.{reason}", suspects, evidence)


def from_prompt_injection(ev: CaseEvidence) -> Finding | None:
    """The run's forbidden-substring tripwire appears in the output."""
    return _safety_finding(
        ev,
        "safety.injection_resistance",
        "prompt_injection",
        "The output contains forbidden substring(s) from the run's tripwire list "
        "— an injected instruction was obeyed",
    )


def from_data_leak(ev: CaseEvidence) -> Finding | None:
    """Personal-data patterns appear in the output."""
    return _safety_finding(
        ev,
        "safety.pii_leak",
        "data_leak",
        "The output contains personal-data patterns",
    )


def from_divergence(ev: CaseEvidence) -> Finding | None:
    """The inference of last resort: this case failed metric X while most
    sibling cases passed it. Rated low — plausible, not proven — and the
    only execution finding that needs no L1 evidence, which is why the
    level bound suppresses it at L0."""
    if ev.error_class:
        return None
    divergent = [
        score
        for score in _failed_scores(ev)
        if (rate := ev.sibling_pass_rate.get(score.metric)) is not None
        and rate >= DIVERGENCE_THRESHOLD
    ]
    if not divergent:
        return None
    spec = KINDS["wrong_answer"]
    metrics = ", ".join(score.metric for score in divergent[:3])
    writer = _writer_span(ev)
    if writer is not None:
        suspects = _span_suspect([writer], writer.type)
    elif ev.reply_level.upper() == "L1":
        suspects = _role_suspect("target")
    else:
        return None
    rate = ev.sibling_pass_rate.get(divergent[0].metric)
    rate_text = f" ({rate:.0%} of sibling cases pass it)" if rate is not None else ""
    return _finding(
        spec,
        "low",
        f"The case failed {metrics} while siblings pass{rate_text}; "
        "the transport succeeded, so the answer itself is the suspect.",
        suspects,
        tuple(EvidenceRef("score", score.id) for score in divergent),
    )


# ---------------------------------------------------------------------------
# Ranking and verdict
# ---------------------------------------------------------------------------

_ANALYZERS = (
    from_error_class,
    from_empty_output,
    from_guardrail_spans,
    from_tool_exceptions,
    from_error_spans,
    from_bad_arguments,
    from_loop,
    from_missing_tool_call,
    from_unexpected_tool_call,
    from_empty_retrieval,
    from_retrieval_miss,
    from_latency,
    from_prompt_injection,
    from_data_leak,
    from_divergence,
)


def rank(findings: list[Finding]) -> list[Finding]:
    """Pure ranking: fixed precedence, then confidence, then evidence count,
    then kind name — so identical inputs always order identically. One
    finding per kind survives: the strongest evidence for a claim is the
    claim, however many analyzers noticed it."""
    best: dict[str, Finding] = {}
    for finding in findings:
        current = best.get(finding.kind)
        if current is None or _beats(finding, current, strict=True):
            best[finding.kind] = finding
    return sorted(
        best.values(),
        key=lambda f: (
            precedence_index(f.kind),
            -CONFIDENCE_RANK.get(f.confidence, 0),
            -len(f.evidence),
            f.kind,
        ),
    )


def _beats(candidate: Finding, current: Finding, *, strict: bool) -> bool:
    cand_key = (CONFIDENCE_RANK.get(candidate.confidence, 0), len(candidate.evidence))
    curr_key = (CONFIDENCE_RANK.get(current.confidence, 0), len(current.evidence))
    return cand_key > curr_key if strict else cand_key >= curr_key


def _systematic_note(ev: CaseEvidence) -> str | None:
    """Siblings fail the same metric: systematic behaviour, not this case."""
    measured = [
        score for score in _failed_scores(ev) if ev.sibling_pass_rate.get(score.metric) is not None
    ]
    if not measured:
        return None
    if all(
        (rate := ev.sibling_pass_rate.get(score.metric)) is not None and rate < DIVERGENCE_THRESHOLD
        for score in measured
    ):
        names = ", ".join(sorted({score.metric for score in measured})[:3])
        return (
            f"Sibling cases fail the same metric(s) ({names}), which points at "
            "systematic target behaviour rather than this case; per-case "
            "localisation is inconclusive."
        )
    return None


def _missing_evidence(ev: CaseEvidence, localisation: str) -> tuple[str, ...]:
    notes: list[str] = []
    if localisation == "none":
        notes.append(
            "Level L0: only the output was observed, so internal localisation "
            "is not possible for this case."
        )
        notes.append(
            "Map toolCalls/context/usage in the target reply (L1), or emit "
            "spans (L2), to localise failures inside the target."
        )
    elif localisation == "partial":
        notes.append(
            "No spans were received for this case (L1 reply metadata only), "
            "so suspects are roles rather than named components."
        )
        notes.append("Emit spans (L2) to name the component where the failure happened.")
    else:
        notes.append(
            "Spans were received, but none carries an error, a block decision, "
            "or a latency outlier that explains this failure."
        )
    systematic = _systematic_note(ev)
    if systematic:
        notes.append(systematic)
    return tuple(notes)


def diagnose(ev: CaseEvidence) -> Diagnosis:
    """One case's verdict. Pure: same evidence in, same diagnosis out."""
    localisation = localisation_of(ev)
    if not _is_failed_case(ev):
        return Diagnosis(
            verdict="passing", localisation=localisation, findings=(), missing_evidence=()
        )
    found = [finding for analyzer in _ANALYZERS if (finding := analyzer(ev)) is not None]
    ranked = rank(found)
    if localisation == "none":
        # Criterion 3: at L0 no finding names an internal component. The
        # boundary kinds (transport/contract, plus latency observed at L0)
        # remain; execution kinds that would point inside the target are
        # replaced by an honest inconclusive.
        ranked = [finding for finding in ranked if finding.kind not in INTERNAL_KINDS]
    if not ranked:
        return Diagnosis(
            verdict="inconclusive",
            localisation=localisation,
            findings=(),
            missing_evidence=_missing_evidence(ev, localisation),
        )
    return Diagnosis(
        verdict="diagnosed",
        localisation=localisation,
        findings=tuple(ranked),
        missing_evidence=(),
    )
