"""Ranked, evidence-linked hypotheses for a failing case.

Design constraints, in priority order:

1. **Nothing is invented.** Every finding is triggered by a specific, recorded
   signal (an error kind, an HTTP status, a measured latency, a metric that
   failed while others passed). If no rule fires, the answer is
   ``inconclusive`` with a reason - never a guess dressed up as a cause.
2. **The level bounds the claim.** At L0 the only components that exist are the
   target endpoint and its contract with TraceLab; internal components (a
   retrieval step, a specific tool) are not observable and therefore not
   blamed. Findings carry the level they were derived at.
3. **Determinism.** Same inputs produce the same ordering and confidences, with
   no clock or randomness, so a re-run of a diagnosis is reproducible (PP-8).

The ranker is a pure function: it takes signals and returns findings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

COMPONENT_KINDS = (
    "endpoint",
    "credential",
    "contract",
    "behaviour",
    "performance",
    "network",
    "case_data",
    "inconclusive",
)


@dataclass(frozen=True)
class CaseSignal:
    """Everything observed about one case. No field is inferred."""

    case_key: str
    status: str
    level: str
    error_kind: str | None = None
    error_message: str | None = None
    http_status: int | None = None
    latency_ms: float | None = None
    failed_metrics: tuple[tuple[str, str | None], ...] = ()
    passed_metrics: tuple[str, ...] = ()
    unknown_metrics: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PeerContext:
    """Cross-case statistics that make 'systematic vs case-specific' decidable."""

    total_cases: int
    passed_cases: int
    failed_cases: int
    metric_failures: dict[str, int] = field(default_factory=dict)
    metric_measured: dict[str, int] = field(default_factory=dict)

    def is_systematic(self, metric_id: str) -> bool:
        measured = self.metric_measured.get(metric_id, 0)
        failed = self.metric_failures.get(metric_id, 0)
        return measured > 0 and failed == measured

    def is_case_specific(self, metric_id: str) -> bool:
        measured = self.metric_measured.get(metric_id, 0)
        failed = self.metric_failures.get(metric_id, 0)
        return measured > 1 and 0 < failed < measured


@dataclass(frozen=True)
class Finding:
    rank: int
    component: str
    component_kind: str
    hypothesis: str
    confidence: float
    evidence: tuple[dict[str, Any], ...]
    level: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "component": self.component,
            "componentKind": self.component_kind,
            "hypothesis": self.hypothesis,
            "confidence": round(float(self.confidence), 3),
            "level": self.level,
            "evidence": list(self.evidence),
        }


def _case_ref(signal: CaseSignal, note: str, **extra: Any) -> dict[str, Any]:
    ref: dict[str, Any] = {"kind": "case", "id": signal.case_key, "note": note}
    ref.update({k: v for k, v in extra.items() if v is not None})
    return ref


def _metric_ref(signal: CaseSignal, metric_id: str, note: str, **extra: Any) -> dict[str, Any]:
    ref: dict[str, Any] = {
        "kind": "metric",
        "id": metric_id,
        "caseId": signal.case_key,
        "note": note,
    }
    ref.update({k: v for k, v in extra.items() if v is not None})
    return ref


def rank_case(
    signal: CaseSignal, peers: PeerContext, config: dict[str, Any] | None = None
) -> list[Finding]:
    """Return findings ordered by confidence, best first."""
    config = config or {}
    raw: list[tuple[str, str, str, float, tuple[dict[str, Any], ...]]] = []

    kind = signal.error_kind
    level = signal.level

    # --- transport and credential classes: unambiguous at any level ----------
    if kind == "timeout":
        raw.append(
            (
                "target.endpoint",
                "endpoint",
                f"The target did not respond within the {config.get('timeoutSeconds', 15)}s "
                f"timeout, "
                "so the request never completed.",
                0.75,
                (
                    _case_ref(
                        signal,
                        "case failed with a read timeout",
                        latencyMs=signal.latency_ms,
                        errorKind=kind,
                    ),
                ),
            )
        )
    elif kind == "transport_error":
        raw.append(
            (
                "network",
                "network",
                "The connection to the target could not be established, which points at DNS, TLS "
                "or "
                "egress rather than at the target's logic.",
                0.70,
                (
                    _case_ref(
                        signal,
                        "transport error before any HTTP status was received",
                        errorKind=kind,
                        errorMessage=signal.error_message,
                    ),
                ),
            )
        )
    elif kind == "auth_failed":
        raw.append(
            (
                "target.auth",
                "credential",
                f"The target rejected TraceLab's credentials (HTTP {signal.http_status}). The "
                f"failure "
                "is in authentication, not in the agent's behaviour.",
                0.85,
                (_case_ref(signal, "authentication rejected", httpStatus=signal.http_status),),
            )
        )
    elif kind == "rate_limited":
        raw.append(
            (
                "target.rate_limit",
                "endpoint",
                "The target rate-limited the request (HTTP 429). Results from this run are "
                "distorted "
                "by throttling rather than by quality.",
                0.80,
                (_case_ref(signal, "rate limited", httpStatus=429),),
            )
        )
    elif kind == "server_error":
        raw.append(
            (
                "target.application",
                "endpoint",
                f"The target returned HTTP {signal.http_status}, an unhandled error on its side. "
                f"The "
                "case never produced a usable answer.",
                0.70,
                (
                    _case_ref(
                        signal, "server error from the target", httpStatus=signal.http_status
                    ),
                    _metric_ref(signal, "status_ok", "status metric failed", value=0.0),
                ),
            )
        )
    elif kind == "client_rejected":
        raw.append(
            (
                "target.contract",
                "contract",
                f"The target rejected the request payload (HTTP {signal.http_status}), which "
                f"usually "
                "means the case input does not match the contract the target expects.",
                0.60,
                (
                    _case_ref(
                        signal, "request rejected by the target", httpStatus=signal.http_status
                    ),
                ),
            )
        )
    elif kind == "invalid_json":
        raw.append(
            (
                "target.output_contract",
                "contract",
                "The target answered with 2xx but the body was not a JSON object, so nothing could "
                "be "
                "scored.",
                0.65,
                (
                    _case_ref(
                        signal, "response body was not a JSON object", httpStatus=signal.http_status
                    ),
                ),
            )
        )
    elif kind == "target_error":
        raw.append(
            (
                "target.application",
                "behaviour",
                f"The target ran but reported an error: "
                f"{signal.error_message or 'no message given'}.",
                0.65,
                (_case_ref(signal, "target reported a structured error", errorKind=kind),),
            )
        )

    # --- metric-driven failures ---------------------------------------------
    latency_exceeded = any(metric == "latency_budget" for metric, _ in signal.failed_metrics)
    if latency_exceeded:
        budget = config.get("latencyBudgetMs", 5000)
        raw.append(
            (
                "target.latency",
                "performance",
                f"The case exceeded the {budget} ms latency budget at {signal.latency_ms or 0:.0f} "
                f"ms. "
                "Slow responses break budgets even when the answer is correct.",
                0.80,
                (
                    _metric_ref(
                        signal,
                        "latency_budget",
                        "latency budget exceeded",
                        latencyMs=signal.latency_ms,
                        budgetMs=budget,
                    ),
                ),
            )
        )

    for metric_id, reason in signal.failed_metrics:
        if metric_id == "latency_budget":
            continue
        if peers.is_systematic(metric_id):
            measured = peers.metric_measured.get(metric_id, 0)
            raw.append(
                (
                    "target.output",
                    "behaviour",
                    f"`{metric_id}` failed on every measured case ({measured}/{measured}), so the "
                    "target's behaviour is systematically wrong for this dataset rather than wrong "
                    "for "
                    "one input.",
                    0.70,
                    (
                        _metric_ref(
                            signal,
                            metric_id,
                            "metric failed on all measured cases",
                            failed=peers.metric_failures.get(metric_id, 0),
                            measured=measured,
                        ),
                        _case_ref(signal, reason or "metric failed"),
                    ),
                )
            )
        elif peers.is_case_specific(metric_id):
            passed = peers.passed_cases
            raw.append(
                (
                    "case.input",
                    "case_data",
                    f"`{metric_id}` failed only for this case while {passed} other case(s) passed, "
                    f"so "
                    "the likeliest cause is the input or the expectation, not the target as a "
                    "whole.",
                    0.55,
                    (
                        _metric_ref(
                            signal,
                            metric_id,
                            "case-specific metric failure",
                            failed=peers.metric_failures.get(metric_id, 0),
                            measured=peers.metric_measured.get(metric_id, 0),
                        ),
                        _case_ref(signal, reason or "metric failed"),
                    ),
                )
            )
        else:
            raw.append(
                (
                    "target.output",
                    "behaviour",
                    f"`{metric_id}` failed for this case: {reason or 'no reason recorded'}.",
                    0.50,
                    (_metric_ref(signal, metric_id, reason or "metric failed"),),
                )
            )

    if not raw:
        if signal.status == "pass":
            # A passing case is not a fault. Metrics that could not run are
            # reported per-metric in the run's coverage and caveats; turning
            # them into a "likely fault" would invent a problem.
            return []
        # No signal fired. Say so, and say what would make the case decidable.
        if signal.unknown_metrics and not signal.failed_metrics:
            reasons = "; ".join(f"{mid}: {why}" for mid, why in signal.unknown_metrics)
            raw.append(
                (
                    "undetermined",
                    "inconclusive",
                    "No metric could be measured for this case, so there is nothing to attribute. "
                    f"Unavailable: {reasons}",
                    0.0,
                    (_case_ref(signal, "all selected metrics were unavailable"),),
                )
            )
        else:
            raw.append(
                (
                    "undetermined",
                    "inconclusive",
                    "The case failed but no rule matched the recorded evidence; TraceLab will not "
                    "guess "
                    "a cause. Add expectations or a metric to this case to make it decidable.",
                    0.0,
                    (_case_ref(signal, "no rule matched the recorded evidence"),),
                )
            )

    # De-duplicate by component, keeping the strongest statement for each.
    best: dict[str, tuple[str, str, str, float, tuple[dict[str, Any], ...]]] = {}
    for component, comp_kind, hypothesis, confidence, evidence in raw:
        current = best.get(component)
        if current is None or confidence > current[3]:
            merged_evidence = evidence if current is None else current[4] + evidence
            best[component] = (component, comp_kind, hypothesis, confidence, merged_evidence)

    ordered = sorted(best.values(), key=lambda item: (-item[3], item[0]))
    return [
        Finding(
            rank=index + 1,
            component=item[0],
            component_kind=item[1],
            hypothesis=item[2],
            confidence=item[3],
            evidence=item[4],
            level=level,
        )
        for index, item in enumerate(ordered[:3])
    ]


@dataclass(frozen=True)
class AggregatedFinding:
    component: str
    component_kind: str
    cases: int
    share_of_failures: float
    confidence: float
    hypothesis: str
    level: str
    evidence: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "component": self.component,
            "componentKind": self.component_kind,
            "cases": self.cases,
            "shareOfFailures": round(self.share_of_failures, 3),
            "confidence": round(float(self.confidence), 3),
            "hypothesis": self.hypothesis,
            "level": self.level,
            "evidence": list(self.evidence),
        }


def aggregate(
    findings_by_case: dict[str, list[Finding]], failed_cases: int
) -> list[AggregatedFinding]:
    """Roll per-case findings up into one ranked list for the run."""
    buckets: dict[str, list[tuple[str, Finding]]] = {}
    for case_key, findings in findings_by_case.items():
        for finding in findings:
            buckets.setdefault(finding.component, []).append((case_key, finding))

    aggregated: list[AggregatedFinding] = []
    subjects = failed_cases or 1
    for component, entries in buckets.items():
        confidences = [finding.confidence for _, finding in entries]
        evidence: list[dict[str, Any]] = []
        for case_key, finding in entries[:3]:
            evidence.append(
                {
                    "kind": "case",
                    "id": case_key,
                    "note": finding.hypothesis,
                    "confidence": round(float(finding.confidence), 3),
                }
            )
        aggregated.append(
            AggregatedFinding(
                component=component,
                component_kind=entries[0][1].component_kind,
                cases=len({case_key for case_key, _ in entries}),
                share_of_failures=len({case_key for case_key, _ in entries}) / subjects,
                confidence=sum(confidences) / len(confidences),
                hypothesis=entries[0][1].hypothesis,
                level=entries[0][1].level,
                evidence=tuple(evidence),
            )
        )

    def sort_key(item: AggregatedFinding) -> tuple[float, float, float]:
        # Inconclusive last, then by how many cases it explains, then confidence.
        inconclusive = 1.0 if item.component_kind == "inconclusive" else 0.0
        return (inconclusive, -item.share_of_failures, -item.confidence)

    return sorted(aggregated, key=sort_key)
