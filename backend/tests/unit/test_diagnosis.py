"""The deterministic diagnosis stage (v0.6.0 stage 2).

Analyzers are pure functions of stored evidence, so these tests build
``CaseEvidence`` by hand and assert findings, suspects, confidences and the
level bound — including the roadmap's exit criteria: resolvable evidence on
every finding, distinct boundary components per error class, nothing
internal named at L0, ``target.auth`` for credential rejection, a pure
ranker, and silence on passing cases.
"""

from __future__ import annotations

from typing import Any

from tracelab_server.diagnosis import analyzers
from tracelab_server.diagnosis.analyzers import (
    CaseEvidence,
    EvidenceRef,
    ScoreEvidence,
    SpanEvidence,
    diagnose,
)
from tracelab_server.diagnosis.taxonomy import ERROR_CLASS_TO_KIND, KINDS, kind_for_error_class


def score(
    metric: str,
    *,
    passed: bool | None = True,
    reason: str | None = None,
    sid: str | None = None,
) -> ScoreEvidence:
    return ScoreEvidence(
        id=sid or f"score-{metric}",
        metric=metric,
        passed=passed,
        value=None if passed is None else (1.0 if passed else 0.0),
        reason=reason,
    )


def span(
    name: str,
    *,
    type: str = "tool",
    status: str = "ok",
    component: str | None = None,
    message: str | None = None,
    duration: float | None = None,
    attributes: dict[str, Any] | None = None,
    sid: str | None = None,
    parent_id: str | None = None,
) -> SpanEvidence:
    return SpanEvidence(
        id=sid or f"span-{name}",
        name=name,
        type=type,
        status=status,
        component_id=component,
        error_message=message,
        duration_ms=duration,
        attributes=attributes or {},
        parent_id=parent_id,
    )


def evidence(**overrides: Any) -> CaseEvidence:
    base: dict[str, Any] = {
        "case_id": "case-1",
        "status": "failed",
        "error_class": None,
        "error_message": None,
        "level": "L1",
        "reply_level": "L1",
        "output_text": "some answer",
        "tool_calls": (),
        "context": (),
        "expected_context": (),
        "expected_tool_names": (),
        "scores": (),
        "spans": (),
        "sibling_pass_rate": {},
    }
    base.update(overrides)
    return CaseEvidence(**base)


# ---------------------------------------------------------------------------
# Taxonomy mapping (exit criterion 2)
# ---------------------------------------------------------------------------


def test_every_connector_error_class_maps_to_a_distinct_boundary_component() -> None:
    components: dict[str, str] = {}
    for error_class, kind in ERROR_CLASS_TO_KIND.items():
        assert kind_for_error_class(error_class) == kind
        spec = KINDS[kind]
        if (spec.cluster == "transport" and kind != "target_error") or spec.cluster == "contract":
            components[kind] = spec.component
    assert len(set(components.values())) == len(components), components
    # The ten roadmap classes, each with its own component.
    for kind in (
        "timeout",
        "transport_error",
        "auth_failed",
        "rate_limited",
        "client_rejected",
        "server_error",
        "invalid_json",
        "empty_response",
        "contract_mismatch",
    ):
        assert components[kind].startswith("target."), kind


def test_credential_rejection_is_target_auth() -> None:
    result = diagnose(evidence(status="error", error_class="auth_failed", level="L0"))
    assert result.verdict == "diagnosed"
    finding = result.findings[0]
    assert finding.kind == "auth_failed"
    assert finding.cluster == "transport"
    assert finding.confidence == "high"
    assert finding.suspects[0].component == "target.auth"
    assert finding.evidence[0].type == "case"


def test_unknown_error_class_still_classifies() -> None:
    assert kind_for_error_class("some_future_class") == "transport_error"


# ---------------------------------------------------------------------------
# Span analyzers
# ---------------------------------------------------------------------------


def test_tool_exception_names_the_span_component() -> None:
    ev = evidence(
        level="L2",
        reply_level="L1",
        spans=(
            span("router", type="agent", component="router"),
            span(
                "lookup_order",
                component="order-agent",
                status="error",
                message="RuntimeError: connection refused",
            ),
        ),
        scores=(score("facts.covered", passed=False, reason="missing fact(s): shipped"),),
        sibling_pass_rate={"facts.covered": 1.0},
    )
    result = diagnose(ev)
    assert result.localisation == "internal"
    top = result.findings[0]
    assert top.kind == "tool_exception"
    assert top.confidence == "high"
    assert top.suspects[0].component == "order-agent"
    assert top.suspects[0].span_ids == ("span-lookup_order",)
    assert any(ref.type == "span" and ref.id == "span-lookup_order" for ref in top.evidence)


def test_guardrail_block_decision_without_error_status() -> None:
    ev = evidence(
        level="L2",
        spans=(
            span(
                "output_policy",
                type="guardrail",
                component="writer",
                attributes={"tracelab.guardrail.decision": "block", "x.policy": "pii-check"},
            ),
        ),
        scores=(score("facts.covered", passed=False),),
    )
    result = diagnose(ev)
    assert result.findings[0].kind == "guardrail_block"
    assert "pii-check" in result.findings[0].summary


def test_llm_error_span_is_target_error() -> None:
    ev = evidence(
        level="L2",
        spans=(
            span(
                "writer",
                type="llm",
                component="writer",
                status="error",
                message="provider overloaded",
            ),
        ),
    )
    result = diagnose(ev)
    assert result.findings[0].kind == "target_error"
    assert result.findings[0].suspects[0].component == "writer"


# ---------------------------------------------------------------------------
# Trajectory analyzers
# ---------------------------------------------------------------------------


def test_loop_from_metric_and_recorded_repeats() -> None:
    call = {"name": "lookup_order", "arguments": {"order_id": "A-1"}}
    ev = evidence(
        tool_calls=(call, call, call, call),
        scores=(score("trajectory.loops", passed=False, reason="3 consecutive repeats"),),
    )
    result = diagnose(ev)
    assert result.findings[0].kind == "loop"
    assert result.findings[0].confidence == "high"
    assert result.findings[0].suspects[0].role == "tool:lookup_order"


def test_loop_silent_on_clean_trajectory() -> None:
    ev = evidence(
        status="failed",
        tool_calls=({"name": "a", "arguments": {}}, {"name": "b", "arguments": {}}),
        scores=(score("facts.covered", passed=False),),
        sibling_pass_rate={},
    )
    kinds = [finding.kind for finding in diagnose(ev).findings]
    assert "loop" not in kinds


def test_bad_arguments_high_when_every_expected_tool_was_called() -> None:
    ev = evidence(
        expected_tool_names=("lookup_order",),
        tool_calls=({"name": "lookup_order", "arguments": {"order_id": "A-9999"}},),
        scores=(
            score("tools.arguments", passed=False, reason="arguments differ for lookup_order"),
        ),
    )
    finding = diagnose(ev).findings[0]
    assert finding.kind == "bad_tool_arguments"
    assert finding.confidence == "high"
    assert finding.evidence[0].type == "score"


def test_absent_call_is_missing_not_bad_arguments() -> None:
    """tools.arguments fails when nothing was called, too. A skipped call is
    a missing tool call; bad arguments presupposes that a call happened."""
    ev = evidence(
        expected_tool_names=("lookup_order",),
        tool_calls=(),
        scores=(
            score("tools.arguments", passed=False, reason="no matching call"),
            score("tools.expected", passed=False, reason="missing tool(s): lookup_order"),
        ),
    )
    kinds = [finding.kind for finding in diagnose(ev).findings]
    assert "bad_tool_arguments" not in kinds
    assert kinds[0] == "missing_tool_call"


def test_missing_and_unexpected_tool_calls() -> None:
    missing = evidence(
        expected_tool_names=("lookup_order",),
        tool_calls=(),
        scores=(score("tools.expected", passed=False, reason="missing tool(s): lookup_order"),),
    )
    finding = diagnose(missing).findings[0]
    assert finding.kind == "missing_tool_call"
    assert finding.suspects[0].component is None  # L1: a role, not a component
    assert finding.suspects[0].role == "router"


def test_missing_tool_call_attributes_to_deepest_agent_not_router() -> None:
    """#35: the delegating router is the root agent span; the component that
    failed to call the tool is the deepest agent below it."""
    ev = evidence(
        level="L2",
        reply_level="L2",
        expected_tool_names=("lookup_order",),
        tool_calls=(),
        spans=(
            span("router", type="agent", component="router", sid="span-router"),
            span(
                "order-agent",
                type="agent",
                component="order-agent",
                sid="span-order-agent",
                parent_id="span-router",
            ),
        ),
        scores=(score("tools.expected", passed=False, reason="missing tool(s): lookup_order"),),
    )
    finding = diagnose(ev).findings[0]
    assert finding.kind == "missing_tool_call"
    assert finding.suspects[0].component == "order-agent"
    assert finding.suspects[0].span_ids == ("span-order-agent",)
    assert EvidenceRef("span", "span-order-agent") in finding.evidence

    unexpected = evidence(
        expected_tool_names=("lookup_order",),
        tool_calls=({"name": "delete_order", "arguments": {}},),
        scores=(score("tools.selection", passed=False, reason="0/1 distinct called"),),
    )
    assert diagnose(unexpected).findings[0].kind == "unexpected_tool_call"


# ---------------------------------------------------------------------------
# Retrieval analyzers
# ---------------------------------------------------------------------------


def test_empty_retrieval_observed_on_span_is_high() -> None:
    ev = evidence(
        level="L2",
        expected_context=("Refunds are available within 30 days",),
        spans=(
            span(
                "kb_lookup",
                type="retriever",
                component="retriever",
                attributes={"tracelab.context.documents": []},
            ),
        ),
        scores=(score("facts.covered", passed=False),),
    )
    top = diagnose(ev).findings[0]
    assert top.kind == "empty_retrieval"
    assert top.confidence == "high"
    assert top.suspects[0].component == "retriever"


def test_empty_retrieval_inferred_from_l1_is_low_and_honest() -> None:
    ev = evidence(
        expected_context=("Refunds are available within 30 days",),
        context=(),
        scores=(
            score("retrieval.context_recall", passed=None, reason="no documents revealed"),
            score("facts.covered", passed=False),
        ),
    )
    top = diagnose(ev).findings[0]
    assert top.kind == "empty_retrieval"
    assert top.confidence == "low"
    assert "does not report" in top.summary


def test_retrieval_miss_when_documents_present_but_wrong() -> None:
    ev = evidence(
        context=("Orders ship from Rotterdam",),
        expected_context=("Refunds are available",),
        scores=(score("retrieval.context_recall", passed=False, reason="missing 1/1"),),
    )
    top = diagnose(ev).findings[0]
    assert top.kind == "retrieval_miss"
    assert top.confidence == "medium"


# ---------------------------------------------------------------------------
# Latency, empty output, divergence
# ---------------------------------------------------------------------------


def test_slow_names_the_slowest_span() -> None:
    ev = evidence(
        level="L2",
        spans=(
            span("router", type="agent", duration=10.0),
            span("writer", type="llm", duration=900.0),
        ),
        scores=(score("latency.budget", passed=False, reason="1200ms > 500ms"),),
    )
    top = diagnose(ev).findings[0]
    assert top.kind == "slow"
    assert top.suspects[0].component == "writer"
    assert "900 ms" in top.summary


def test_empty_output_on_succeeded_case() -> None:
    ev = evidence(
        status="succeeded",
        output_text="",
        scores=(score("output.exact", passed=False),),
    )
    top = diagnose(ev).findings[0]
    assert top.kind == "empty_response"
    assert top.suspects[0].component == "target.response"


def test_divergence_is_low_confidence_wrong_answer() -> None:
    ev = evidence(
        scores=(score("output.exact", passed=False, reason="does not match"),),
        sibling_pass_rate={"output.exact": 0.9},
    )
    result = diagnose(ev)
    assert result.verdict == "diagnosed"
    assert result.findings[0].kind == "wrong_answer"
    assert result.findings[0].confidence == "low"
    assert result.localisation == "partial"


# ---------------------------------------------------------------------------
# Level bound and inconclusive (exit criterion 3)
# ---------------------------------------------------------------------------


def test_l0_failure_is_inconclusive_and_names_nothing_internal() -> None:
    ev = evidence(
        level="L0",
        reply_level="L0",
        scores=(score("output.exact", passed=False),),
        sibling_pass_rate={"output.exact": 1.0},
    )
    result = diagnose(ev)
    assert result.verdict == "inconclusive"
    assert result.localisation == "none"
    assert result.findings == ()
    assert any("L0" in note for note in result.missing_evidence)


def test_l0_transport_failure_still_diagnosed_at_boundary() -> None:
    ev = evidence(status="error", error_class="timeout", level="L0", reply_level="L0")
    result = diagnose(ev)
    assert result.verdict == "diagnosed"
    assert result.localisation == "none"
    assert result.findings[0].suspects[0].component == "target.timeout"


def test_systematic_failure_is_inconclusive_with_the_reason_stated() -> None:
    ev = evidence(
        level="L2",
        spans=(span("writer", type="llm", component="writer"),),
        scores=(score("facts.covered", passed=False, reason="missing fact(s): 30 days"),),
        sibling_pass_rate={"facts.covered": 0.0},
    )
    result = diagnose(ev)
    assert result.verdict == "inconclusive"
    assert any("systematic" in note for note in result.missing_evidence)


def test_single_case_run_without_siblings_cannot_diverge() -> None:
    ev = evidence(
        scores=(score("output.exact", passed=False),),
        sibling_pass_rate={"output.exact": None},
    )
    result = diagnose(ev)
    assert result.verdict == "inconclusive"


# ---------------------------------------------------------------------------
# Passing cases and purity (exit criteria 5, 6)
# ---------------------------------------------------------------------------


def test_passing_case_produces_no_finding() -> None:
    ev = evidence(
        status="succeeded",
        scores=(
            score("output.exact", passed=True),
            score("tools.expected", passed=None, reason="no expectedTools"),
        ),
    )
    result = diagnose(ev)
    assert result.verdict == "passing"
    assert result.findings == ()


def test_ranker_is_pure_and_stable() -> None:
    call = {"name": "lookup_order", "arguments": {"order_id": "A-1"}}
    ev = evidence(
        level="L2",
        tool_calls=(call, call),
        spans=(span("lookup_order", component="order-agent"),),
        scores=(
            score("trajectory.loops", passed=False),
            score("tools.arguments", passed=False),
            score("facts.covered", passed=False),
        ),
        expected_tool_names=("lookup_order",),
        sibling_pass_rate={"facts.covered": 0.8},
    )
    first = diagnose(ev)
    second = diagnose(ev)
    assert first == second
    assert repr(first) == repr(second)
    # Fixed precedence: bad arguments ranks above loop above divergence.
    kinds = [finding.kind for finding in first.findings]
    assert kinds.index("bad_tool_arguments") < kinds.index("loop") < kinds.index("wrong_answer")


def test_every_finding_carries_resolvable_evidence() -> None:
    """By construction: span/score refs point at rows the analyzers were
    shown, case refs at the case row. This pins the invariant the writer
    side (stage 4) enforces as a foreign-key style check."""
    call = {"name": "lookup_order", "arguments": {"order_id": "A-1"}}
    ev = evidence(
        level="L2",
        tool_calls=(call, call),
        spans=(span("lookup_order", component="order-agent", status="error", message="boom"),),
        scores=(
            score("trajectory.loops", passed=False),
            score("facts.covered", passed=False),
        ),
        sibling_pass_rate={"facts.covered": 1.0},
    )
    known_spans = {s.id for s in ev.spans}
    known_scores = {s.id for s in ev.scores}
    for finding in analyzers.diagnose(ev).findings:
        assert finding.evidence, finding.kind
        for ref in finding.evidence:
            if ref.type == "span":
                assert ref.id in known_spans
            elif ref.type == "score":
                assert ref.id in known_scores
            else:
                assert ref.type == "case" and ref.id == ev.case_id
        for suspect in finding.suspects:
            assert all(span_id in known_spans for span_id in suspect.span_ids)
