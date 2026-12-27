# ADR-0002: Modular monolith with enforced module boundaries

**Status:** Accepted - **Date:** 2026-12-27

## Context

The product has five plausible services (ingest, evaluation compute, diagnosis,
alerting, providers) but a single team and no production traffic yet.
Microservices would buy independent scaling nobody needs and cost distributed
transactions, network failure modes and a debugging story hostile to
contributors, which is the opposite of an open-source adoption strategy.

## Decision

Ship a **modular monolith**: one API deployable, one worker deployable, one
database. Enforce boundaries mechanically (import-linter contracts, `__all__`
public surfaces, one schema owner per table, no cross-module transactions) so
extraction stays a deployment change rather than a redesign.

A module may be called only through its `api.py`. Modules coordinate side effects
through the `jobs` table, not through direct calls.

## Consequences

**Positive**
- Atomic transactions across what would otherwise be service boundaries: ingest
  writes trace, spans, model calls and scores in one commit.
- One process to run, one log stream, one trace: a contributor can hold the whole
  system in their head.
- Extraction is pre-designed; `telemetry`, `evaluation`, `diagnosis`, `alerting`
  and `providers` already meet the four extractability criteria.

**Negative**
- Scaling is coarse-grained until extraction; the worker scales as a unit.
- Boundaries decay without enforcement, so the CI contracts will feel
  bureaucratic exactly when someone is in a hurry.
- In-process calls hide latency that a network boundary would have made obvious.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Microservices from day one | Premature: no measured bottleneck and no team to operate them |
| Single-package monolith with no internal boundaries | Cheapest now, most expensive at extraction; the boundary discipline is the deliverable |
| Modular monolith with a database per module | Kills the cross-module transaction that makes ingest correct, for an unmeasured benefit |

## Revisit trigger

Extract a module when its documented trigger fires (ARCHITECTURE section 22):
ingest p95 breach, worker starvation, or a module needing independent scaling for
a measured reason. Never on architectural aesthetics.
