# ADR-0025 — Evaluation ships before instrumentation in the Python port

**Status:** Accepted · **Date:** 2026-12-27 · **Amends:** ROADMAP v2.0.0 ordering
**Relates to:** ADR-0001 (Python backend), ADR-0013 (OTel compatibility), ADR-0024 (deterministic evaluation first)

## Context

ROADMAP 2.0.0 ordered the Python port as: skeleton → full 40-table schema →
trace ingestion (`POST /v1/ingest/traces`) → Python SDK → trace read path →
Tailwind dashboard. Evaluation (datasets, runs, gates) was scheduled for v0.3.0
and explicitly excluded from v0.2.0.

While building v0.2.0, one thing became clear: the ingest contract is defined by
the SDK's span model, and the SDK's span model is only worth settling once the
product knows which evaluations it must support. Evaluation is what decides
whether a span needs `toolCalls`, `usage` or `steps` — i.e. what the observability
levels must expose. Building ingestion first would mean specifying span payloads
against imagined metrics.

The v1.0.0 goal is stated as *catch regressions and explain why they happened*.
That goal is decided entirely by evaluation and attribution, not by ingestion
volume.

## Decision

The Python backend ships **evaluation first**:

1. Tenancy, targets, datasets, runs and audit (v0.2.0, this release).
2. Trace ingestion, the Python SDK, the trace read path and the dashboard port
   move to v0.3.0 — deferred, not dropped.

The v0.1.0 TypeScript implementation remains the running system for tracing in
the meantime. Nothing in this release removes or breaks it, and no compatibility
shim is offered between the two APIs (ADR-0018).

## Consequences

**Good**

- The evaluation loop reaches users against their *own* endpoint without waiting
  for an SDK: a target is an HTTP endpoint, not an instrumented process.
- The observability levels (ADR-0026) and the metric catalog are now the
  specification the SDK and the ingest payload must satisfy, rather than a guess.
- Schema risk surfaces early: 16 tables have now survived real migrations and
  real runs before the other 24 are written.

**Bad, and accepted**

- v0.2.0 does not deliver what ROADMAP 2.0.0 promised. Exit criterion 1 (first
  trace in the dashboard) and criterion 2 (SDK parity) **cannot be met** and are
  marked so in the roadmap rather than quietly redefined.
- A user of the new backend cannot yet see traces — only evaluation results.
- Two backends exist at once. This is deliberate and time-boxed to v0.3.0.

**Revisit trigger**

v0.3.0 begins with ingestion and the SDK. If the order must change again, the
trigger is a user-visible capability that evaluation cannot express.

## Alternatives considered

- **Follow the roadmap order literally.** Rejected: it defers the only feature
  that can produce a report, and settles the span contract before its consumers
  exist.
- **Do both in one release.** Rejected: a release that ships half of ingestion
  and half of evaluation meets neither exit criterion and can be tested end to
  end in neither direction.
