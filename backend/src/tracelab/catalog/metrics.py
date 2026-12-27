"""The deterministic metric catalog.

Every metric declares:

* the observability level it needs (so it can say *why* it is unavailable),
* whether it needs a golden `expected` value or extra case metadata,
* a pure evaluation function.

A metric never returns 0 for "I could not measure this". It returns
`MetricOutcome(value=None, unavailable_reason=...)`, and the database enforces
that pairing (`run_scores.unknown_has_reason`). This module is deterministic by
construction: no clock, no network, no randomness (PP-8).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

CATALOG_VERSION = "1"


@dataclass(frozen=True)
class MetricContext:
    """Everything a metric may look at. Nothing here is inferred."""

    output: Any
    expected: Any
    case_metadata: dict[str, Any]
    http_status: int | None
    latency_ms: float | None
    level: str
    response_envelope: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MetricOutcome:
    value: float | None
    passed: bool | None
    reason: str | None = None
    unavailable_reason: str | None = None

    def __post_init__(self) -> None:
        if self.value is None and self.unavailable_reason is None:
            raise ValueError("a metric with no value must explain why it is unavailable")
        if self.value is not None and self.unavailable_reason is not None:
            raise ValueError("a measured metric cannot also be unavailable")
        if self.value is not None and not 0.0 <= self.value <= 1.0:
            raise ValueError(f"metric value must be within 0..1, got {self.value}")


def unavailable(reason: str) -> MetricOutcome:
    return MetricOutcome(value=None, passed=None, unavailable_reason=reason)


def measured(value: float, passed: bool, reason: str | None = None) -> MetricOutcome:
    return MetricOutcome(value=round(min(max(value, 0.0), 1.0), 5), passed=passed, reason=reason)


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


class Metric(Protocol):
    id: str
    name: str
    description: str
    requires_level: str
    requires_expected: bool
    evaluate: Callable[[MetricContext], MetricOutcome]


@dataclass(frozen=True)
class MetricSpec:
    id: str
    name: str
    description: str
    requires_level: str
    requires_expected: bool
    evaluate: Callable[[MetricContext], MetricOutcome]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "requiresLevel": self.requires_level,
            "requiresExpected": self.requires_expected,
            "catalogVersion": CATALOG_VERSION,
        }


def _status_ok(ctx: MetricContext) -> MetricOutcome:
    if ctx.http_status is None:
        return unavailable("the target returned no HTTP status")
    ok = 200 <= ctx.http_status < 300
    return measured(1.0 if ok else 0.0, ok, f"HTTP {ctx.http_status}")


def _no_target_error(ctx: MetricContext) -> MetricOutcome:
    error = ctx.response_envelope.get("error")
    if error is None:
        return measured(1.0, True, "no error reported in the response envelope")
    message = error.get("message") if isinstance(error, dict) else str(error)
    return measured(0.0, False, f"target reported an error: {message}")


def _exact_match(ctx: MetricContext) -> MetricOutcome:
    if ctx.expected is None:
        return unavailable("this case has no `expected` value, so exact match cannot be computed")
    actual, want = _as_text(ctx.output), _as_text(ctx.expected)
    if actual is None:
        return unavailable("the target returned no output")
    ok = _normalise(actual) == _normalise(want or "")
    return measured(
        1.0 if ok else 0.0,
        ok,
        "output matches the expected value" if ok else "output differs from the expected value",
    )


def _contains(ctx: MetricContext) -> MetricOutcome:
    if ctx.expected is None:
        return unavailable("this case has no `expected` value, so `contains` cannot be computed")
    actual = _as_text(ctx.output)
    if actual is None:
        return unavailable("the target returned no output")
    needles = ctx.expected if isinstance(ctx.expected, list) else [ctx.expected]
    missing = [str(n) for n in needles if _normalise(str(n)) not in _normalise(actual)]
    if not needles:
        return unavailable("`expected` is an empty list, so there is nothing to look for")
    score = 1.0 - len(missing) / len(needles)
    return measured(
        score,
        not missing,
        "all expected fragments present"
        if not missing
        else f"missing {len(missing)} of {len(needles)} fragments",
    )


def _regex_match(ctx: MetricContext) -> MetricOutcome:
    pattern = ctx.case_metadata.get("regex")
    if not isinstance(pattern, str) or not pattern:
        return unavailable("this case has no `metadata.regex`, so `regex_match` cannot be computed")
    actual = _as_text(ctx.output)
    if actual is None:
        return unavailable("the target returned no output")
    try:
        matched = re.search(pattern, actual) is not None
    except re.error as exc:
        return unavailable(f"the case's regex is invalid: {exc}")
    return measured(
        1.0 if matched else 0.0, matched, f"pattern {'matched' if matched else 'did not match'}"
    )


def _json_valid(ctx: MetricContext) -> MetricOutcome:
    output = ctx.output
    if output is None:
        return unavailable("the target returned no output")
    if isinstance(output, (dict, list)):
        return measured(1.0, True, "output is already structured JSON")
    try:
        json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return measured(0.0, False, "output is not valid JSON")
    return measured(1.0, True, "output parses as JSON")


def _numeric_range(ctx: MetricContext) -> MetricOutcome:
    bounds = ctx.case_metadata.get("range")
    if not isinstance(bounds, dict) or "min" not in bounds or "max" not in bounds:
        return unavailable("this case has no `metadata.range` with min and max")
    actual = _as_text(ctx.output)
    if actual is None:
        return unavailable("the target returned no output")
    numbers = re.findall(r"-?\d+(?:\.\d+)?", actual)
    if not numbers:
        return unavailable("no number could be found in the output")
    value = float(numbers[0])
    low, high = float(bounds["min"]), float(bounds["max"])
    ok = low <= value <= high
    return measured(
        1.0 if ok else 0.0, ok, f"extracted {value} from output; expected {low}..{high}"
    )


def _latency_budget(ctx: MetricContext) -> MetricOutcome:
    budget = ctx.config.get("latencyBudgetMs", 5000)
    if ctx.latency_ms is None:
        return unavailable("latency was not measured for this case")
    budget = float(budget)
    if budget <= 0:
        return unavailable("latency budget is not a positive number")
    ok = ctx.latency_ms <= budget
    score = 0.0 if not ok else max(0.0, 1.0 - (ctx.latency_ms / budget) * 0.5)
    return measured(
        round(score, 5), ok, f"{ctx.latency_ms:.0f} ms against a {budget:.0f} ms budget"
    )


def _tool_call_present(ctx: MetricContext) -> MetricOutcome:
    wanted = ctx.case_metadata.get("expectedTool")
    if not isinstance(wanted, str) or not wanted:
        return unavailable("this case has no `metadata.expectedTool`")
    tool_calls = ctx.response_envelope.get("toolCalls")
    if not isinstance(tool_calls, list):
        return unavailable(
            "tool calls are not visible at this observability level; the target returned no "
            "`toolCalls` metadata (requires L1)"
        )
    names = [str(call.get("name")) for call in tool_calls if isinstance(call, dict)]
    ok = wanted in names
    return measured(
        1.0 if ok else 0.0, ok, f"tool calls seen: {', '.join(names) or 'none'}; expected {wanted}"
    )


def _token_budget(ctx: MetricContext) -> MetricOutcome:
    budget = ctx.config.get("tokenBudget")
    if budget is None:
        return unavailable("no token budget configured for this run")
    usage = ctx.response_envelope.get("usage")
    if not isinstance(usage, dict) or "totalTokens" not in usage:
        return unavailable(
            "token usage is not visible at this observability level; the target returned no "
            "`usage` metadata (requires L1)"
        )
    total = float(usage["totalTokens"])
    ok = total <= float(budget)
    return measured(1.0 if ok else 0.0, ok, f"{total:.0f} tokens against a {budget} token budget")


CATALOG: dict[str, MetricSpec] = {
    spec.id: spec
    for spec in [
        MetricSpec(
            "status_ok",
            "Status OK",
            "The target returned a 2xx HTTP status.",
            "L0",
            False,
            _status_ok,
        ),
        MetricSpec(
            "no_target_error",
            "No target error",
            "The response envelope does not report an error.",
            "L0",
            False,
            _no_target_error,
        ),
        MetricSpec(
            "exact_match",
            "Exact match",
            "Output equals the case's expected value, ignoring case and whitespace.",
            "L0",
            True,
            _exact_match,
        ),
        MetricSpec(
            "contains",
            "Contains",
            "Output contains every expected fragment (string or list).",
            "L0",
            True,
            _contains,
        ),
        MetricSpec(
            "regex_match",
            "Regex match",
            "Output matches the regex in case metadata.",
            "L0",
            False,
            _regex_match,
        ),
        MetricSpec("json_valid", "Valid JSON", "Output parses as JSON.", "L0", False, _json_valid),
        MetricSpec(
            "numeric_range",
            "Numeric range",
            "The first number in the output is inside the case's expected range.",
            "L0",
            False,
            _numeric_range,
        ),
        MetricSpec(
            "latency_budget",
            "Latency budget",
            "Case latency is within the run's latency budget.",
            "L0",
            False,
            _latency_budget,
        ),
        MetricSpec(
            "tool_call_present",
            "Expected tool called",
            "The target reports the expected tool call (needs L1 metadata).",
            "L1",
            False,
            _tool_call_present,
        ),
        MetricSpec(
            "token_budget",
            "Token budget",
            "Reported token usage is within the run's token budget (needs L1 metadata).",
            "L1",
            False,
            _token_budget,
        ),
    ]
}

DEFAULT_METRICS: tuple[str, ...] = ("status_ok", "no_target_error")


def get_metric(metric_id: str) -> MetricSpec | None:
    return CATALOG.get(metric_id)


def evaluate_case(metric_ids: list[str], ctx: MetricContext) -> dict[str, MetricOutcome]:
    """Evaluate the requested metrics. Unknown ids are a caller error, not a
    silent skip - a typo must not look like a passing run."""
    outcomes: dict[str, MetricOutcome] = {}
    for metric_id in metric_ids:
        spec = CATALOG[metric_id]
        if ctx.level and not _level_supports(ctx.level, spec.requires_level):
            outcomes[metric_id] = unavailable(
                f"requires observability level {spec.requires_level}; this case reached {ctx.level}"
            )
            continue
        outcomes[metric_id] = spec.evaluate(ctx)
    return outcomes


def _level_supports(level: str, required: str) -> bool:
    order = ("L0", "L1", "L2")
    return order.index(level) >= order.index(required)
