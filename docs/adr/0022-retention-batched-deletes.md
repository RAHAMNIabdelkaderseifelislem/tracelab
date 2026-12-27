# ADR-0022: Batched deletes; no partitioning initially

**Status:** Accepted - **Date:** 2026-12-27

## Context

Telemetry grows forever and retention is a product promise. The textbook answer is
time-based partitioning (monthly `traces` and `spans`), which makes dropping old
data O(1). Partitioning in PostgreSQL has a hard cost here: primary keys must
include the partition key, and **foreign keys referencing a partitioned table**
must also include it, which would force composite keys into every child
(`spans(trace_id, timestamp)`) and complicate every query and index.

## Decision

Do **not** partition `traces`, `spans`, `events` or `model_calls` initially.
Retention runs as a batched delete job (10 000 rows per statement, small sleep
between batches) scoped by `timestamp`, relying on the existing
`(project_id, timestamp DESC)` indexes and `ON DELETE CASCADE` for children.
Progress is logged and counted (`retention_rows_deleted_total`).

Partitioning is revisited on a **measured** trigger, not preemptively.

## Consequences

**Positive**
- Simple keys and FKs; the composite tenancy FKs (ADR-0011) stay clean.
- Deletes are interruptible and leave no bloat spike; ingest latency stays flat.
- No partition-maintenance job (create ahead, detach old) to operate.

**Negative**
- Deleting millions of rows generates WAL and needs autovacuum attention; on a
  small VM the sweep is the heaviest routine operation.
- Storage is released by vacuum, not immediately by a `DROP`, so disk-space
  reclamation is lazy.
- Table and index bloat accumulate if the sweep is ever disabled while ingest runs.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Monthly partitions from day one | Forces partition keys into PKs and every FK; large complexity before any measured need |
| `TRUNCATE`-style table-per-month with a view | Same FK problem, plus a routing layer in the application |
| Never delete (append only) | Contradicts the privacy promise and the spec's retention requirement |
| Object storage tiering | Needs an object store, violating the self-host minimalism principle for v1 |

## Revisit trigger

Retention sweep exceeding 30 minutes of daily runtime, `traces` above ~500M rows,
or sustained ingest above ~10M spans/day. Then partition `spans` and `model_calls`
(children only, keyed by `(project_id, timestamp)`) with `traces` following once
the FK strategy is re-evaluated.
