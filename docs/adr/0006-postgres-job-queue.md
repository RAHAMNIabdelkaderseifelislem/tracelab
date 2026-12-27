# ADR-0006: PostgreSQL as the durable job queue; Redis optional

**Status:** Accepted - **Date:** 2026-12-27

## Context

The product needs background work: evaluation runs, rollups, retention, alert
evaluation, diagnosis, webhook delivery. Options are Celery or RQ with Redis, a
broker such as SQS or RabbitMQ, or the database already running.

A self-hostable product must not require a second stateful service merely to be
correct; every mandatory service is an adoption cost and a new failure mode for
someone running this on a single VM.

## Decision

**PostgreSQL is the queue**, using `FOR UPDATE SKIP LOCKED` over a `jobs` table,
with visibility timeouts (`locked_until`), exponential backoff with jitter,
`max_attempts`, and a `dead_letter` terminal state. Redis is **optional**, used
only for rate-limit counters, hot caches and wake-up hints; losing Redis must
never lose work.

## Consequences

**Positive**
- Transactional enqueue: the job and the row that justified it commit together,
  eliminating the "row exists but the job never ran" window.
- One fewer service to run, back up and monitor; air-gapped installs stay simple.
- Job state is queryable with SQL, so the dashboard shows dead letters for free.

**Negative**
- Polling adds latency (default 500 ms); `LISTEN/NOTIFY` reduces it to single-digit
  milliseconds at the cost of a dedicated connection.
- Not suitable beyond a few hundred jobs per second; index maintenance and
  autovacuum pressure grow with throughput.
- Long jobs must heartbeat `locked_until` or they will be re-claimed and run twice.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Celery + Redis as the default | Two mandatory services for correctness; the task semantics actually used (retry, idempotency) are ~200 lines to own |
| SQS or Cloud Tasks | Not self-hostable; provider lock-in contradicts PP-1 |
| A pg-boss style library | No mature Python equivalent; the primitive is small enough to own |
| In-process asyncio background tasks | Loses work on restart, which is unacceptable for evaluation runs |

## Revisit trigger

Sustained more than 200 jobs/s, or job polling measurably degrading ingest
latency. Then introduce a broker behind the same `jobs.enqueue()` interface.
