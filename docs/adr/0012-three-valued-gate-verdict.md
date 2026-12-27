# ADR-0012: Three-valued gate verdicts

**Status:** Accepted - **Date:** 2026-12-27

## Context

A regression gate must answer "did quality get worse?". With 8 evaluation cases,
the answer is often "nothing detectable". A boolean gate has to choose between
passing silently (false green, which ships a regression) and failing (false red,
which trains people to disable the gate).

## Decision

Gate verdicts are **three-valued**: `pass`, `regression`, `inconclusive`. Any
comparison below a declared minimum sample size, any evaluator that failed to run,
and any metric with unknown inputs produce `inconclusive`, which names what is
missing. CLI exit codes: 0 pass, 1 regression, 2 inconclusive, with the workflow
free to treat 2 as blocking or warning.

`inconclusive` is never coerced to `pass`, and no p-value is invented when the
sample cannot support one.

## Consequences

**Positive**
- The gate cannot silently approve a change it could not measure (PP-10).
- Users learn the honest limit of their dataset instead of a false confidence.
- CI configuration stays explicit: a team chooses whether uncertainty blocks.

**Negative**
- More states for users to learn, and a new failure mode: teams that "just want
  green" will configure `inconclusive` as pass, which is legitimate but must be a
  conscious, visible choice.
- Statistical rigour has a floor: the Wilson-bound check (spec Q5) is deferred, so
  `pass` on a small-but-above-threshold sample is still approximate.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Boolean pass/fail | Forces a false claim in both directions |
| Boolean plus a `warning` field | Warnings are ignored; the verdict itself must carry the uncertainty |
| Always block on uncertainty | Teaches users to disable the gate |

## Revisit trigger

When the statistical significance module ships (post-1.0), `inconclusive` gains a
confidence interval rather than only a sample-size reason. The three-valued shape
does not change.
