# ADR-0001: Python/FastAPI backend supersedes the TypeScript prototype

**Status:** Superseded by ADR-0033 - **Date:** 2026-12-27 - **Supersedes:** the implicit stack of v0.1.0

## Context

v0.1.0 shipped a working implementation: Fastify + `pg` in `apps/api/`, domain
logic in `packages/core`, evaluators in `packages/evaluators`, a TS SDK, 137 tests
and a live-Postgres suite. The mandated architecture for the product is Python +
FastAPI + SQLAlchemy + Alembic + Pydantic.

Two stacks in one product is not a sustainable end state: it doubles the
evaluation implementations, which is exactly where correctness lives.

## Decision

The **Python backend is the product**. Concretely:

1. `backend/` (Python) becomes the API and worker and owns the schema via Alembic.
2. The TS API (`apps/api/`) is retained **only** until Python parity is proven,
   then removed. It is not extended, and no new features land in it.
3. The TS SDK survives, promoted to `sdks/ts/`, as a first-class client.
4. The TypeScript evaluators are **not** maintained as a second implementation;
   deterministic evaluation lives in Python. Cross-language behaviour is pinned by
   a shared golden corpus, not by parallel code.
5. The dashboard is rewritten from the TS API onto the Python API.

## Consequences

**Positive**
- One canonical implementation of every metric and every evaluator (PP-8).
- The mandated stack is satisfied; review focus is single-language for the core.
- SQLAlchemy + Alembic give the schema discipline the product needs: naming
  conventions, a single head, tested downgrades.

**Negative**
- A rewrite that delivers no user-visible feature. It is the largest cost in the
  roadmap and must be justified as debt repayment, not as progress.
- A period where two implementations coexist and can disagree. Mitigated by a
  parity fixture and by refusing new features in the TS API.
- CI needs both Python and Node toolchains, so a full pipeline run is slower.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Keep TypeScript, read the mandate loosely | The stack was specified as a requirement, not a preference. SQLAlchemy/Alembic/Pydantic have no close equivalent for schema discipline in the TS ecosystem. |
| Rewrite the dashboard at the same time | Two risky rewrites compounding. The dashboard moves only after the API is proven. |
| Port core/evaluators to Python but keep the Fastify API | Two HTTP layers and two auth implementations, one of them unmaintained. Worse than either clean option. |
| Strangler pattern: proxy TS to Python endpoint by endpoint | Attractive, but the data layer is the risky part; two ORMs writing one schema is a corruption risk for a marginal scheduling benefit. |

## Revisit trigger

If the Python API cannot meet the ingest performance budget (p95 <= 150 ms,
5000 spans/s) after the v0.3 optimisations, evaluate a Rust or Go ingest service
behind the same contract. Do not return to a second application-language core.
