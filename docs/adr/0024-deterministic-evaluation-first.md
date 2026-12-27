# ADR-0024: Deterministic evaluation works with zero external AI

**Status:** Accepted - **Date:** 2026-12-27

## Context

The evaluation market assumes an LLM judge and a paid provider. The product
mandates: deterministic evaluation without external AI dependencies, optional
free-tier APIs, and Ollama-compatible local inference. If the product only works
with a paid provider, self-hosting and air-gapped use fail, and CI gates become
unavailable to anyone without a budget.

## Decision

1. The **default evaluator set is deterministic**: exact match, contains, regex,
   JSON schema, numeric range, latency budget, cost budget, retrieval overlap.
2. Judge-based evaluation is **opt-in per run**, recorded with provider, model,
   params and prompt hash so it is auditable.
3. Every feature that can use an LLM has a deterministic path: diagnosis
   (analyzers), prompt rendering (template engine), evaluation (deterministic
   suite). AI is additive, never load-bearing (PP-8, PP-9).
4. The `fake` provider makes the whole test suite and CI runnable with no network.
5. A gate run with judges requires the judge's calibration to be recorded
   (kappa >= 0.60), otherwise results are labelled `uncalibrated`.

## Consequences

**Positive**
- Full product usability offline, in air-gapped installs and on free tiers.
- Deterministic scores make replay and regression comparison meaningful; a judge
  score is only comparable when its configuration is pinned.
- CI gates cost nothing by default, which is essential for open-source adoption.

**Negative**
- Deterministic metrics are shallow proxies for quality; teams that need semantic
  judgement must configure a judge and accept its costs and variance.
- Two evaluation regimes to document and explain.
- Users may trust a cheap deterministic score more than it deserves; the docs must
  state what each metric does and does not measure.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Judge-first with deterministic as a fallback | Makes the product unusable without a provider and unbudgetable in CI |
| Deterministic only, no judges ever | The spec requires optional AI-assisted evaluation, and semantic quality needs it |
| Require a judge but ship a bundled local model | Turns a docker compose up into a multi-gigabyte download and a GPU question |

## Revisit trigger

If embedding-model-based semantic similarity becomes available as a small,
deterministic, locally-runnable artefact, evaluate adding it as a **fourth**
evaluator kind alongside deterministic, judge and human.
