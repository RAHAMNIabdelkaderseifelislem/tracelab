# ADR-0027 — A metric that cannot run reports a reason, never a zero

**Status:** Accepted · **Date:** 2026-12-27
**Relates to:** ADR-0026 (observability levels), ADR-0012 (three-valued verdicts), ADR-0024 (deterministic evaluation first)

## Context

An evaluation report that silently substitutes `0` for "we could not measure
this" is worse than no report: it turns missing instrumentation into a quality
regression, and it makes a target look broken when the fault is in the harness.
The same applies in reverse — a metric that could not run must never be counted
as a pass, or a broken evaluation becomes a green build.

## Decision

Every metric evaluation returns one of exactly two shapes:

- **measured** — a numeric `value` in `[0, 1]` plus a boolean `passed` and a
  human-readable `reason`;
- **unavailable** — `value = NULL` and a non-empty `unavailable_reason` saying
  what was missing and what would fix it ("requires observability level L1; this
  case reached L0", "this case has no `metadata.expectedTool`", "invalid regular
  expression: unterminated group").

Enforced at three layers so it cannot drift:

1. `MetricOutcome` raises if `value is None` and no reason is given.
2. The database CHECK `(value IS NULL) = (unavailable_reason IS NOT NULL)` on
   `run_scores` rejects any row that breaks the pairing.
3. A test asserts `count(*) WHERE value IS NULL AND unavailable_reason IS NULL`
   is zero after a real run.

Downstream, unavailability is surfaced rather than averaged away:

- case status becomes `unknown` when *nothing* could be measured — never `pass`;
- the run summary lists unavailable metrics with the distinct reasons given;
- `metricCoverage` reports measured / passed / failed / unavailable per metric;
- caveats state the consequence in words ("1 metric(s) need response metadata
  (L1) and were unavailable: tool_call_present …");
- mean score is computed over measured cases only, and `null` if none.

## Consequences

**Good**

- A user can tell the difference between "the agent is wrong" and "TraceLab
  cannot see this yet", which is the entire premise of the level system.
- Coverage is a first-class number, so an evaluation that measures one of five
  metrics cannot masquerade as a full evaluation.

**Bad, and accepted**

- Reports are more verbose: reasons, coverage and caveats take space.
- `NULL` propagates, so every consumer must handle a missing score. This is
  deliberate friction: the alternative is a consumer that mistakes absence for a
  zero.

**Revisit trigger**

None anticipated. If a metric genuinely cannot be expressed three-valued, that
is a signal the metric is two metrics.

## Alternatives considered

- **Score unavailable as 0.0 with `passed=false`.** Rejected: indistinguishable
  from a real failure, and it punishes the user for missing instrumentation.
- **Score unavailable as 1.0.** Rejected: inflates results and hides the gap.
- **Drop unmeasured cases from the report.** Rejected: silent sample shrinkage is
  how a 10-case run gets reported as a 3-case success.
