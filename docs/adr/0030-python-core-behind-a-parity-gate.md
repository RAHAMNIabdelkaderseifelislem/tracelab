# ADR-0030 — The Python core replaces the prototype behind a parity gate

**Status:** Accepted · **Date:** 2026-12-27 · **Supersedes:** the v0.2.0 row of ADR-0028's delivery table
**Relates to:** ADR-0023 (Alembic is the only schema authority), ADR-0027 (Python is the canonical SDK), ADR-0028 (tables arrive per release)

## Context

v0.1.x shipped a TypeScript prototype: a Fastify API with an in-memory store and
a Postgres store, a TypeScript SDK, and a dashboard. It works — the observe →
evaluate → gate loop is tested end to end — and it is the thing users have run.

v0.2.0 has to hand the product backend to Python/FastAPI, because that is where
the rest of the roadmap lives (ADR-0027). The obvious approaches are both bad:

- **Rewrite and hope.** Port the endpoints, write tests for the new service, tag
  it. The tests describe what the author believed the old behaviour was, not what
  it is. Every divergence — a cursor encoded the other way, `p95` over a
  different population, 400 instead of 401 — survives into production and only
  surfaces as a dashboard that disagrees with an alert.
- **Big-bang cutover with a compatibility shim.** Keeps both code paths alive,
  doubles the maintenance, and contradicts ADR-0018 (no shim for the v0.1 API).

## Decision

**The TypeScript API is the reference implementation until a mechanical parity
check passes.** Python must reproduce its observable behaviour; where Python is
tempted to improve on it, the reference wins or the deviation is documented.

1. **One fixture, replayed against both.** `tools/parity/fixture.json` is 25
   ordered steps — ingest (including an idempotent replay), scores, health, trace
   list with filters/search/paging, detail, missing trace, stats, four error
   cases, an unauthenticated write, and an unknown route. The harness starts both
   servers, replays the same steps, and diffs the responses structurally.
2. **A recorded golden.** The reference's normalised responses are committed
   (`tools/parity/golden/parity.json`). A Python change that breaks parity fails
   against the golden even when the TypeScript server is not running.
3. **Only environment differences are normalised** — timestamps, generated
   `scr_*`/`job_*` ids, the process identity keys in `/health`, and absent versus
   null optional fields. Floats compare at 1e-9. Error *wording* inside
   validation issues is not part of the contract; status, error code and issue
   paths are. The list is in [PARITY.md](../../PARITY.md).
4. **CI enforces it.** The `parity` job runs the harness on every push and pull
   request. A behaviour change that lands in one implementation and not the other
   is a red build, not a code review.
5. **Two deviations, documented, invisible to the fixture:** scores are
   idempotent (a retried export updates rather than duplicates) and a trace id may
   not cross projects (403 instead of silently accepting it), because tenancy is
   the point of this release.

### Schema for this release

ADR-0028's table schedule put `traces`/`spans` at v0.4.0 and `users`/`audit_logs`
at v0.2.0. That ordering assumed tracing was the v0.4.0 story. It is not: the
parity gate is defined over the ingestion and query path, so v0.2.0 must own the
tables it queries. This ADR **supersedes the v0.2.0 row** of that schedule:

| Shipped in v0.2.0 | Why |
| --- | --- |
| `organizations`, `workspaces`, `projects`, `api_keys` | the tenancy root, and the key the SDK presents |
| `traces`, `spans`, `scores` | the ingestion and query path the fixture exercises |
| `jobs` | the worker's Postgres queue |

`users` and `audit_logs` move to the release that queries them (v0.8.0 access
control), per ADR-0028's own rule that a table may not arrive before its
consumer.

## Consequences

- The port is falsifiable. "It works" means "it produced 589 lines of identical
  responses", reproducible with one command.
- Eight defects in the Python service were found and fixed by the gate before
  review — including 401-before-400 ordering and one validation issue per field.
  The list is in [PARITY.md](../../PARITY.md#correcting-the-python-service-instead).
- The TypeScript API stays in the tree as the reference, and therefore must keep
  running in CI until the gate is retired. That is deliberate cost: it is the
  only thing preventing silent drift.
- The gate is a *behaviour* check, not a *quality* check. It says nothing about
  whether the reference behaviour was right; it only guarantees the port did not
  change it.
- Retiring the reference (planned for v0.3.0, when evaluation endpoints are added
  to a service that no longer matches step for step) means freezing the golden
  and re-pointing the harness at it.
