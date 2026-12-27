# Architecture

TraceLab is a monorepo of small, independently usable packages around one shared
domain model. The goal is that each layer can be adopted alone: the SDK without
the evaluators, the evaluators without the API, the API without the dashboard.

```
┌─────────────────────────────────────────────────────────────────┐
│  your application                                               │
│    @tracelab/sdk  ── traces, spans, generations, scores         │
└───────────────┬─────────────────────────────────────────────────┘
                │ HTTP (bearer auth), redacted in-process
                ▼
┌──────────────────────────────┐        ┌──────────────────────────┐
│  apps/api  (Fastify)         │        │  @tracelab/evaluators    │
│    POST /v1/ingest           │        │    runEval()             │
│    POST /v1/scores           │        │    assertNoRegression()  │
│    GET  /v1/traces           │        │    in CI, in app code    │
│    GET  /v1/stats            │        └───────────┬──────────────┘
│    POST /v1/eval-runs        │                    │ EvalRun
└───────────┬──────────────────┘ ◄──────────────────┘
            │  Store interface
   ┌────────┴─────────┐
   ▼                  ▼
MemoryStore      PostgresStore ──► db/migrations/0001_init.sql
(dev, tests)     (production)

            ▲
            │ read-only HTTP
┌───────────┴──────────────────────────────────────────────────────┐
│  apps/web  (Next.js)  — overview, trace explorer, eval history   │
└──────────────────────────────────────────────────────────────────┘
```

## Design decisions

**One domain model in `@tracelab/core`.** The wire format is defined once with
zod. SDKs validate before sending, the API validates on receipt, and the
dashboard reuses the inferred types. There is no second definition to drift.

**The transport is a seam, not a framework.** The SDK buffers completed traces
and hands them to an `Exporter`. Three ship today: HTTP, console, and in-memory
(used by the test suite). An exporter cannot crash the host process — failures
are reported through `onError` and re-queued once, bounded.

**Redaction happens client-side.** Telemetry is scrubbed inside the application
process, before serialisation. A server-side filter cannot protect you from a
misconfigured pipeline or a compromised collector.

**Scores are one scale.** Every evaluator returns `0..1`, higher is better.
Pass rates, run averages and regression gates are then trivial arithmetic, and
comparing a JSON-schema check against an LLM judge is meaningful instead of
apples-to-oranges.

**The regression gate is asymmetric.** Improving on a baseline never fails a
build; only downward drift does. Per-evaluator drift is tracked separately from
the run average, because one quietly degrading metric is exactly the failure
this project exists to catch.

**Storage is an interface with two implementations.** `MemoryStore` is the
reference behaviour and makes `npm run dev:api` work with no infrastructure.
`PostgresStore` mirrors it in SQL. New backends must satisfy the same contract.

## Concurrency model

The SDK keeps a per-async-context span stack in `AsyncLocalStorage`. Sequential
`generation()` calls nest naturally because an open span is the current parent
until it closes. Concurrent siblings should go through `client.span()`, which
snapshots the parent stack at call time instead of mutating it — so two parallel
tool calls become siblings, not parent and child.

## What is deliberately missing

Version `0.1.0` keeps the surface small. No background workers, no queue, no
websocket live-tail, no RBAC. The API is a single stateless process and the
store is the only stateful dependency, which is what makes it deployable as a
serverless function and reproducible in CI.
