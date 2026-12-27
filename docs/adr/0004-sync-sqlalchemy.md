# ADR-0004: Synchronous SQLAlchemy 2.0 sessions with psycopg 3

**Status:** Accepted - **Date:** 2026-12-27

## Context

FastAPI is async-first, so the reflex is async SQLAlchemy plus asyncpg. Async ORM
sessions bring session and transaction lifetime bugs that surface only under load,
greenlet spawn errors, awkward interaction with CPU-bound work, and interleaved
stack traces. The actual workload is mostly short queries plus CPU-bound
evaluation logic.

## Decision

Use **synchronous** SQLAlchemy 2.0 sessions with synchronous psycopg 3. FastAPI
runs blocking endpoints in its threadpool. Endpoints are declared `def` (not
`async def`) when they touch the database; `async def` is reserved for fan-out or
streaming paths that never hold a session.

The worker is a synchronous loop with a thread pool for job kinds that benefit
from concurrency. Deterministic evaluation stays synchronous and pure, which is
also what makes it trivially testable.

## Consequences

**Positive**
- Transaction boundaries are ordinary context managers; the common bugs cannot
  happen.
- Any blocking library (provider SDK, CSV parser) is safe to call.
- Stack traces are linear and on-call debugging is far easier.
- Tests run without an event loop.

**Negative**
- Concurrency is bounded by the threadpool (default 40); under high connection
  counts that becomes the ceiling.
- A long query occupies a thread instead of yielding.
- Mixing `def` and `async def` needs a written rule or the codebase drifts.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Async SQLAlchemy + asyncpg everywhere | Higher ceiling, worse failure modes; the product optimises for maintainability and the ceiling is not yet a measured constraint |
| Raw psycopg without an ORM | Loses Alembic autogenerate and typed models; more SQL to review |
| Sync SQLAlchemy plus a separate async ingest service | Correct eventually, premature now |

## Revisit trigger

Ingest p95 above 150 ms at target load attributable to threadpool saturation, or
a sustained need for more than 40 concurrent in-flight DB operations per
instance. Then convert the ingest path only, under measurement, not the whole app.
