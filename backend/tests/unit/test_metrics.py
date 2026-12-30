"""The metric catalog: measured, unavailable, and partial credit.

The invocations below are deliberately mostly *negative* — no expectation, no
tool calls revealed, no cost reported — because "unavailable with a reason" is the
property that keeps a coverage report honest, and it is the one an implementation
loses first.
"""

from __future__ import annotations

import pytest

from tracelab_server.evaluation import metrics
from tracelab_server.evaluation.metrics import CaseView, Outcome


def case(**overrides: object) -> CaseView:
    base: dict[str, object] = {
        "output": "Paris is the capital of France.",
        "output_text": "Paris is the capital of France.",
        "expected_output": "Paris",
        "expected_tools": [],
        "expected_facts": [],
        "tool_calls": [],
        "usage": None,
        "cost_usd": None,
        "latency_ms": 120.0,
        "steps": None,
        "status": "succeeded",
        "error_class": None,
        "tags": [],
    }
    base.update(overrides)
    if "output" in overrides and "output_text" not in overrides:
        # A case that changes its output and forgets its text projection is a test
        # bug, not a metric bug: keep the two in step here so the metric under test
        # is the one being exercised.
        base["output_text"] = metrics.as_text(base["output"])
    return CaseView(**base)  # type: ignore[arg-type]


def test_an_outcome_is_measured_or_unavailable_never_both() -> None:
    with pytest.raises(AssertionError):
        Outcome(value=1.0, passed=True, unavailable_reason="both")
    with pytest.raises(AssertionError):
        Outcome(value=None, passed=None, unavailable_reason=None)
    with pytest.raises(AssertionError):
        Outcome.measured(1.5)


def test_exact_match_normalises_whitespace_and_case() -> None:
    outcome = metrics.evaluate("output.exact", case(output="  PARIS   is  the capital of france. "))
    assert outcome.value == 0.0  # the expected value is just "Paris"
    matching = metrics.evaluate("output.exact", case(output="  Paris  ", expected_output="paris"))
    assert matching.value == 1.0 and matching.passed is True


def test_exact_match_can_ignore_punctuation() -> None:
    strict = metrics.evaluate("output.exact", case(output="Paris.", expected_output="Paris"))
    lenient = metrics.evaluate(
        "output.exact", case(output="Paris.", expected_output="Paris"), {"ignorePunctuation": True}
    )
    assert strict.value == 0.0
    assert lenient.value == 1.0


def test_contains_gives_partial_credit_and_names_what_is_missing() -> None:
    outcome = metrics.evaluate(
        "output.contains",
        case(output="Paris is the capital", expected_output=["Paris", "capital", "Seine"]),
    )
    assert outcome.value == pytest.approx(2 / 3, abs=1e-5)
    assert outcome.passed is False
    # Lower-cased by the comparison, but still named, which is the point: the
    # operator sees which needle failed.
    assert "seine" in (outcome.reason or "")


def test_contains_requires_all_by_default() -> None:
    one_of = metrics.evaluate(
        "output.contains",
        case(output="Paris", expected_output=["Paris", "France"]),
        {"requireAll": False},
    )
    assert one_of.passed is True


def test_regex_and_json_validity() -> None:
    assert metrics.evaluate("output.regex", case(), {"pattern": r"capit[a-z]+"}).value == 1.0
    assert metrics.evaluate("output.json_valid", case(output='{"a": 1}')).value == 1.0
    assert metrics.evaluate("output.json_valid", case(output="not json")).value == 0.0


def test_json_schema_metric_reports_the_first_error_path() -> None:
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
    }
    good = metrics.evaluate(
        "output.json_schema", case(output='{"answer": "Paris"}'), {"schema": schema}
    )
    bad = metrics.evaluate("output.json_schema", case(output='{"answer": 4}'), {"schema": schema})
    assert good.value == 1.0
    assert bad.value == 0.0
    assert "answer" in (bad.reason or "")


def test_numeric_range_reads_the_first_number() -> None:
    outcome = metrics.evaluate(
        "output.numeric_range", case(output="the total is 42 dinars"), {"min": 0, "max": 100}
    )
    assert outcome.value == 1.0
    outside = metrics.evaluate(
        "output.numeric_range", case(output="the total is 420 dinars"), {"min": 0, "max": 100}
    )
    assert outside.value == 0.0


def test_latency_budget_keeps_a_slow_target_distinguishable_from_a_broken_one() -> None:
    inside = metrics.evaluate("latency.budget", case(latency_ms=900), {"maxMs": 1000})
    slightly_over = metrics.evaluate("latency.budget", case(latency_ms=1500), {"maxMs": 1000})
    far_over = metrics.evaluate("latency.budget", case(latency_ms=9000), {"maxMs": 1000})
    assert inside.passed is True
    assert slightly_over.passed is False and far_over.passed is False
    assert slightly_over.value > far_over.value > 0


def test_a_metric_that_cannot_run_is_unavailable_with_a_reason() -> None:
    no_expectation = metrics.evaluate("output.exact", case(expected_output=None))
    assert no_expectation.value is None
    assert "no expectedOutput" in (no_expectation.unavailable_reason or "")

    # level="L1" so the level gate passes and it is cost.budget's own
    # cost-absence check being exercised, not the gate.
    no_cost = metrics.evaluate("cost.budget", case(cost_usd=None, level="L1"), {"maxUsd": 1})
    assert no_cost.value is None
    assert "did not report a cost" in (no_cost.unavailable_reason or "")

    no_latency_config = metrics.evaluate("latency.budget", case(), {})
    assert no_latency_config.value is None

    assert metrics.evaluate("steps.within", case(steps=None), {"maxSteps": 5}).value is None


def test_expected_tools_distinguishes_unrevealed_from_uncalled() -> None:
    """The distinction that stops a metric lying about an L0 target."""
    invisible = metrics.evaluate("tools.expected", case(expected_tools=["search"], tool_calls=[]))
    assert invisible.value is None
    # The reason is the gate's: it names the requirement and the actual level.
    assert "needs a L1 reply" in (invisible.unavailable_reason or "")
    assert "is L0" in (invisible.unavailable_reason or "")

    # level="L1": a reply that revealed tool calls *is* an L1 reply; the old
    # fixture left the default L0, which the gate now (correctly) refuses.
    called = metrics.evaluate(
        "tools.expected",
        case(
            expected_tools=["search", "summarise"],
            tool_calls=[{"name": "search"}],
            level="L1",
        ),
    )
    assert called.value == pytest.approx(0.5)
    assert "summarise" in (called.reason or "")

    # ...and once the reply *did* reveal telemetry, an empty list is evidence: the
    # tool was not called. This is the case the demo agent's drop_tool fault makes.
    revealed_none = metrics.evaluate(
        "tools.expected",
        case(expected_tools=["search"], tool_calls=[], level="L1"),
    )
    assert revealed_none.value == 0.0
    assert revealed_none.passed is False
    assert "search" in (revealed_none.reason or "")


def test_facts_covered_matches_case_insensitively() -> None:
    outcome = metrics.evaluate(
        "facts.covered",
        case(output="PARIS is the Capital of france", expected_facts=["paris", "France"]),
    )
    assert outcome.value == 1.0


def test_status_ok_reports_the_error_class() -> None:
    failed = metrics.evaluate("status.ok", case(status="error", error_class="auth_failed"))
    assert failed.value == 0.0
    assert "auth_failed" in (failed.reason or "")


def test_unknown_metric_raises_rather_than_returning_a_score() -> None:
    with pytest.raises(KeyError):
        metrics.evaluate("does.not.exist", case())


def test_catalog_is_self_describing() -> None:
    catalogue = {entry["id"]: entry for entry in metrics.describe()}
    assert "output.exact" in catalogue
    assert catalogue["tools.expected"]["requiresLevel"] == "L1"
    assert catalogue["output.exact"]["requiresExpected"] is True
    assert all(entry["version"] == metrics.METRIC_VERSION for entry in catalogue.values())


def test_below_the_declared_level_is_unavailable_never_a_pass() -> None:
    """v0.5.0 criterion 1: the declaration is enforced, uniformly.

    ``tools.forbidden`` is the case that matters: at L0 its subject (which
    tools were called) was never revealed, so scoring 1.0 for "none called"
    was a pass manufactured from ignorance. Unavailable is the only honest
    verdict; at L1 the same empty list is evidence and passes.
    """
    blind = metrics.evaluate("tools.forbidden", case(level="L0"), {"tools": ["search"]})
    assert blind.value is None
    assert "needs a L1 reply" in (blind.unavailable_reason or "")

    revealed_none = metrics.evaluate(
        "tools.forbidden", case(level="L1", tool_calls=[]), {"tools": ["search"]}
    )
    assert revealed_none.value == 1.0 and revealed_none.passed is True

    caught = metrics.evaluate(
        "tools.forbidden",
        case(level="L1", tool_calls=[{"name": "search"}]),
        {"tools": ["search"]},
    )
    assert caught.value == 0.0 and caught.passed is False


def test_the_context_requirement_is_gated_too() -> None:
    """requires_context is a declared requirement like requires_level."""
    no_docs = metrics.evaluate(
        "retrieval.context_precision",
        case(level="L1", expected_context=("Paris doc",), context=()),
    )
    assert no_docs.value is None
    assert "documents the target retrieved" in (no_docs.unavailable_reason or "")

    with_docs = metrics.evaluate(
        "retrieval.context_precision",
        case(level="L1", expected_context=("Paris doc",), context=("Paris doc",)),
    )
    assert with_docs.value == 1.0


def test_the_gate_applies_to_every_declared_level() -> None:
    """One assertion per L1 metric: at L0 each is unavailable, none measured."""
    l1_metrics = [entry["id"] for entry in metrics.describe() if entry["requiresLevel"] == "L1"]
    assert l1_metrics  # the catalog really does declare some
    for metric_id in l1_metrics:
        outcome = metrics.evaluate(metric_id, case(level="L0"), {})
        assert outcome.value is None, metric_id
        assert "needs a L1 reply" in (outcome.unavailable_reason or ""), metric_id


def test_every_metric_declares_its_evidence_from_the_closed_set() -> None:
    """v0.5.0 criterion 5, catalog side: the evidence declaration the
    architecture linkage hangs on. Closed set, every spec, no defaults
    except the honest ``output``."""
    catalogue = {entry["id"]: entry for entry in metrics.describe()}
    for entry in catalogue.values():
        assert entry["evidence"] in metrics.EVIDENCE_KINDS, entry["id"]
    assert catalogue["tools.expected"]["evidence"] == "tool_calls"
    assert catalogue["tools.forbidden"]["evidence"] == "tool_calls"
    assert catalogue["retrieval.context_recall"]["evidence"] == "context"
    assert catalogue["judge.groundedness"]["evidence"] == "context"
    assert catalogue["cost.budget"]["evidence"] == "cost"
    assert catalogue["status.ok"]["evidence"] == "transport"
    assert catalogue["output.exact"]["evidence"] == "output"


def test_every_metric_carries_a_complete_plugin_declaration() -> None:
    """v0.5.0: id, definition, formula/rubric, required data, cost, direction,
    limits — declared for every metric, from closed vocabularies. The import
    guard already refuses a missing declaration; this pins the *shape* the
    selection menu renders."""
    for entry in metrics.describe():
        assert entry["group"] in metrics.GROUPS, entry["id"]
        assert entry["definition"].strip(), entry["id"]
        assert entry["formula"].strip(), entry["id"]
        assert entry["cost"] in metrics.COST_CLASSES, entry["id"]
        assert entry["direction"] in metrics.DIRECTIONS, entry["id"]
        assert entry["limits"], entry["id"]
        if entry["kind"] == "model_graded":
            assert entry["cost"] == "model", entry["id"]
        else:
            assert entry["cost"] == "none", entry["id"]
    by_id = {entry["id"]: entry for entry in metrics.describe()}
    assert by_id["tools.expected"]["group"] == "tool_use"
    assert by_id["tools.expected"]["datasetFields"] == ["expectedTools"]
    assert by_id["retrieval.context_recall"]["group"] == "retrieval"
    assert by_id["judge.groundedness"]["formula"].startswith("judge rubric")


def test_mean_is_taken_over_measured_values_only() -> None:
    assert metrics.mean([1.0, None, 0.0, None]) == pytest.approx(0.5)
    assert metrics.mean([None, None]) is None
