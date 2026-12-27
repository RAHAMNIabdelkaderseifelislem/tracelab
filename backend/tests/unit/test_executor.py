"""Case verdicts. A graded score below 1.0 is not a failure unless the metric says so."""

from __future__ import annotations

from tracelab.catalog.metrics import MetricOutcome
from tracelab.runs.executor import CaseExecution, derive_status
from tracelab.targets.client import KIND_OK, KIND_SERVER_ERROR, KIND_TIMEOUT, TargetCall


def execution(outcomes: dict[str, MetricOutcome], kind: str = KIND_OK) -> CaseExecution:
    return CaseExecution(
        case_key="c1",
        item_id="itm_1",
        status="pending",
        level="L0",
        call=TargetCall(
            kind=kind, http_status=200 if kind == KIND_OK else None, latency_ms=10.0, output="Paris"
        ),
        outcomes=outcomes,
        input_payload={"input": {}},
    )


def test_graded_score_below_one_still_passes() -> None:
    case = execution({"latency_budget": MetricOutcome(value=0.97, passed=True)})
    assert derive_status(case) == "pass"
    assert case.failed_metrics == ()
    assert case.passed_metrics == ("latency_budget",)


def test_explicit_failure_fails_the_case() -> None:
    case = execution({"exact_match": MetricOutcome(value=0.0, passed=False, reason="differs")})
    assert derive_status(case) == "fail"
    assert case.failed_metrics == (("exact_match", "differs"),)


def test_no_measurable_metric_is_unknown_not_pass() -> None:
    case = execution(
        {
            "tool_call_present": MetricOutcome(
                value=None, passed=None, unavailable_reason="requires L1"
            )
        }
    )
    assert derive_status(case) == "unknown"
    assert case.unknown_metrics == (("tool_call_present", "requires L1"),)
    assert case.measured_count == 0


def test_target_error_wins_over_metrics() -> None:
    case = execution({"exact_match": MetricOutcome(value=1.0, passed=True)}, kind=KIND_TIMEOUT)
    assert derive_status(case) == "error"


def test_a_single_failure_among_passes_fails_the_case() -> None:
    case = execution(
        {
            "status_ok": MetricOutcome(value=1.0, passed=True),
            "exact_match": MetricOutcome(value=0.0, passed=False, reason="differs"),
        }
    )
    assert derive_status(case) == "fail"


def test_server_error_is_an_error_case() -> None:
    assert derive_status(execution({}, kind=KIND_SERVER_ERROR)) == "error"
