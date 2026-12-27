"""Metric catalog behaviour: measured, unavailable-with-reason, never a bare zero."""

from __future__ import annotations

import pytest

from tracelab.catalog.metrics import CATALOG, MetricContext, evaluate_case


def ctx(**overrides: object) -> MetricContext:
    base = {
        "output": "Paris",
        "expected": "Paris",
        "case_metadata": {},
        "http_status": 200,
        "latency_ms": 100.0,
        "level": "L0",
    }
    base.update(overrides)
    return MetricContext(**base)  # type: ignore[arg-type]


def test_catalog_entries_declare_their_level() -> None:
    for metric_id, spec in CATALOG.items():
        assert spec.requires_level in ("L0", "L1", "L2"), metric_id
        assert spec.id == metric_id
        assert spec.description


def test_exact_match_ignores_case_and_whitespace() -> None:
    outcome = CATALOG["exact_match"].evaluate(ctx(output="  paris ", expected="PARIS"))
    assert outcome.value == 1.0 and outcome.passed is True


def test_exact_match_without_expectation_is_unavailable_not_zero() -> None:
    outcome = CATALOG["exact_match"].evaluate(ctx(expected=None))
    assert outcome.value is None
    assert outcome.unavailable_reason and "no `expected`" in outcome.unavailable_reason


def test_contains_scores_partial_coverage() -> None:
    outcome = CATALOG["contains"].evaluate(
        ctx(output="Paris is the capital", expected=["Paris", "France"])
    )
    assert outcome.value == 0.5
    assert outcome.passed is False
    assert outcome.reason and "missing" in outcome.reason


def test_latency_budget_uses_the_run_configuration() -> None:
    spec = CATALOG["latency_budget"]
    within = spec.evaluate(ctx(latency_ms=120.0, config={"latencyBudgetMs": 500}))
    over = spec.evaluate(ctx(latency_ms=900.0, config={"latencyBudgetMs": 500}))
    assert within.passed is True and within.value is not None and within.value > 0.5
    assert over.passed is False and over.value == 0.0


def test_l1_metric_at_l0_says_why_it_cannot_run() -> None:
    outcomes = evaluate_case(["tool_call_present"], ctx(case_metadata={"expectedTool": "search"}))
    outcome = outcomes["tool_call_present"]
    assert outcome.value is None
    assert "L1" in (outcome.unavailable_reason or "")


def test_l1_metric_runs_when_metadata_is_present() -> None:
    outcomes = evaluate_case(
        ["tool_call_present", "token_budget"],
        ctx(
            level="L1",
            case_metadata={"expectedTool": "lookup_country"},
            response_envelope={
                "toolCalls": [{"name": "lookup_country"}],
                "usage": {"totalTokens": 40},
            },
            config={"tokenBudget": 100},
        ),
    )
    assert outcomes["tool_call_present"].passed is True
    assert outcomes["token_budget"].passed is True


def test_invalid_regex_is_reported_as_unavailable() -> None:
    outcome = CATALOG["regex_match"].evaluate(ctx(case_metadata={"regex": "([unclosed"}))
    assert outcome.value is None
    assert "invalid" in (outcome.unavailable_reason or "")


def test_numeric_range_extracts_the_first_number() -> None:
    outcome = CATALOG["numeric_range"].evaluate(
        ctx(output="the answer is 42 degrees", case_metadata={"range": {"min": 40, "max": 45}})
    )
    assert outcome.passed is True


def test_metric_outcome_refuses_a_value_without_reason_when_missing() -> None:
    from tracelab.catalog.metrics import MetricOutcome

    with pytest.raises(ValueError):
        MetricOutcome(value=None, passed=None, unavailable_reason=None)
