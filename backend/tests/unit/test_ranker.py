"""The ranker must be deterministic, evidence-bound, and honest when unsure."""

from __future__ import annotations

from tracelab.runs.ranker import CaseSignal, PeerContext, aggregate, rank_case


def peers(**overrides: int) -> PeerContext:
    base = {
        "total_cases": 4,
        "passed_cases": 1,
        "failed_cases": 3,
        "metric_failures": {},
        "metric_measured": {},
    }
    base.update(overrides)
    return PeerContext(**base)  # type: ignore[arg-type]


def test_auth_failure_blames_credentials_not_the_agent() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1", status="error", level="L0", error_kind="auth_failed", http_status=401
        ),
        peers(),
    )
    assert findings[0].component == "target.auth"
    assert findings[0].component_kind == "credential"
    assert findings[0].confidence >= 0.8


def test_systematic_metric_failure_points_at_target_behaviour() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1",
            status="fail",
            level="L0",
            failed_metrics=(("exact_match", "output differs"),),
        ),
        peers(metric_failures={"exact_match": 3}, metric_measured={"exact_match": 3}),
    )
    assert findings[0].component == "target.output"
    assert "systematically" in findings[0].hypothesis


def test_case_specific_failure_points_at_the_case_input() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1",
            status="fail",
            level="L0",
            failed_metrics=(("exact_match", "output differs"),),
        ),
        peers(metric_failures={"exact_match": 1}, metric_measured={"exact_match": 3}),
    )
    assert findings[0].component == "case.input"
    assert findings[0].component_kind == "case_data"


def test_timeout_and_rate_limit_are_classified_separately() -> None:
    timeout = rank_case(
        CaseSignal(case_key="c", status="error", level="L0", error_kind="timeout"), peers()
    )
    limited = rank_case(
        CaseSignal(
            case_key="c", status="error", level="L0", error_kind="rate_limited", http_status=429
        ),
        peers(),
    )
    assert timeout[0].component == "target.endpoint"
    assert limited[0].component == "target.rate_limit"


def test_no_signal_yields_inconclusive_not_a_guess() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1",
            status="unknown",
            level="L0",
            unknown_metrics=(("tool_call_present", "requires L1"),),
        ),
        peers(),
    )
    assert len(findings) == 1
    assert findings[0].component_kind == "inconclusive"
    assert findings[0].confidence == 0.0
    assert "requires L1" in findings[0].hypothesis


def test_findings_are_bounded_and_ranked_by_confidence() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1",
            status="fail",
            level="L0",
            latency_ms=9000.0,
            failed_metrics=(("latency_budget", "too slow"), ("exact_match", "differs")),
        ),
        peers(
            metric_failures={"latency_budget": 3, "exact_match": 3},
            metric_measured={"latency_budget": 3, "exact_match": 3},
        ),
        {"latencyBudgetMs": 500},
    )
    assert len(findings) <= 3
    assert [f.rank for f in findings] == list(range(1, len(findings) + 1))
    confidences = [f.confidence for f in findings]
    assert confidences == sorted(confidences, reverse=True)


def test_ranking_is_deterministic() -> None:
    signal = CaseSignal(
        case_key="c1", status="error", level="L0", error_kind="server_error", http_status=503
    )
    first = [f.as_dict() for f in rank_case(signal, peers())]
    second = [f.as_dict() for f in rank_case(signal, peers())]
    assert first == second


def test_a_passing_case_never_produces_a_fault() -> None:
    findings = rank_case(
        CaseSignal(
            case_key="c1",
            status="pass",
            level="L0",
            unknown_metrics=(("tool_call_present", "requires L1"),),
        ),
        peers(),
    )
    assert findings == [], "unavailable metrics on a passing case are coverage, not faults"


def test_aggregate_puts_inconclusive_last_and_counts_cases() -> None:
    by_case = {
        "c1": rank_case(
            CaseSignal(
                case_key="c1", status="error", level="L0", error_kind="auth_failed", http_status=401
            ),
            peers(),
        ),
        "c2": rank_case(
            CaseSignal(
                case_key="c2", status="error", level="L0", error_kind="auth_failed", http_status=403
            ),
            peers(),
        ),
        "c3": rank_case(CaseSignal(case_key="c3", status="unknown", level="L0"), peers()),
    }
    aggregated = aggregate(by_case, failed_cases=3)
    assert aggregated[0].component == "target.auth"
    assert aggregated[0].cases == 2
    assert aggregated[-1].component_kind == "inconclusive"
