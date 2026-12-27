# ADR-0028 — Runs execute inline before a worker exists

**Status:** Accepted · **Date:** 2026-12-27 · **Supersedes:** nothing
**Relates to:** ADR-0004 (sync SQLAlchemy), ADR-0006 (PostgreSQL job queue), ADR-0024 (deterministic evaluation first)

## Context

A v0.2.0 run evaluates a golden dataset against a user's registered endpoint. The
full architecture places run execution on a worker consuming a PostgreSQL job
queue (ADR-0006), which is the right shape once runs are long, cancellable and
retryable.

The evaluation-first slice of v0.2.0 needs the *result*, not the machinery: a
user registers a target, uploads a dataset, POSTs a run, and reads ranked
findings. Introducing a queue, a worker process, heartbeats, lease expiry and
cancellation semantics before a single run has ever produced a report would mean
designing an unreliable-job protocol against imagined failure modes.

## Decision

In v0.2.0 a run executes **inline, in the API process**, inside the request that
created it.

- Cases execute concurrently on a bounded thread pool (`TRACELAB_RUN_CONCURRENCY`).
- Execution is **two-phase**: `execute_cases` runs with no database session open,
  then `execute_run` persists the cases, scores and findings in one transaction.
  A database connection is never held across a call to a user's endpoint.
- A run is capped at `TRACELAB_MAX_CASES_PER_RUN` (500) so an inline request
  cannot become an unbounded one. Over the cap, the run is rejected with a clear
  error, not silently truncated.
- `POST /v1/runs` returns the **completed** run. There is no `queued` state a
  client can poll, because there is nothing to poll.
- `GET /v1/meta/capabilities` declares this in `incompleteFeatures`, so a client
  cannot be surprised by a timeout that is really a design limit.

## Consequences

**Good**

- One process to run and debug; the whole loop is testable end to end.
- No job-queue failure modes to fake: a crash mid-run leaves no half-claimed job.
- The report is the deliverable from day one.

**Bad, and accepted**

- A long run holds an HTTP connection. With a slow target and 500 cases, a client
  can time out while the run continues and is still persisted — the run id is not
  returned to that client, so it must be found in `GET /v1/runs`.
- Concurrency is bounded by the API process, so scaling runs means scaling the
  API.
- No cancellation, no retry-as-new-run, no partial-progress reporting.

**Exit route (v0.3.0)**

ADR-0006 becomes the implementation: `POST /v1/runs` inserts a `queued` run and
returns `202`; a worker claims it with `FOR UPDATE SKIP LOCKED`, writes case rows
incrementally, and renews a lease. The persisted shape does not change — `runs`,
`run_cases`, `run_scores` and `case_findings` already carry what the worker
needs — so this is a change of driver, not of schema. The two-phase executor was
written with that split in mind: `execute_cases` becomes the worker's body.

## Alternatives considered

- **Worker now.** Rejected: the job protocol would be specified without a single
  real run to calibrate timeouts and failure handling against.
- **Background thread inside the API with a `queued` status.** Rejected: it
  presents the interface of a durable queue (pollable status) backed by
  process-local memory that dies with the process — a claim the system cannot
  keep. An honest synchronous response is better than a queue that loses runs.
