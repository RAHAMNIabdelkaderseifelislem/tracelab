# ADR-0007: Prefixed ULID text ids, client-generated for ingest

**Status:** Accepted - **Date:** 2026-12-27

## Context

Identifiers appear in logs, URLs, support tickets and API payloads. Ingest must be
idempotent under retry, which requires the client to know an id before the server
does. Bigint sequences are opaque and reveal volume; random UUIDv4 is unsortable
and unreadable.

## Decision

`text` primary keys of the form `<prefix>_<ULID>`: `org_`, `usr_`, `prj_`, `trc_`,
`spn_`, `run_`, `dsv_`, `evv_`, `dg_`, `job_`. ULID is Crockford base32,
time-ordered and 26 characters, and is generated **client-side** for traces and
spans so a retry reuses the same id and the write becomes an idempotent upsert.

Prefixes are validated in the API and asserted for every table in a test.

## Consequences

**Positive**
- Sortable by creation time, so index locality is far better than UUIDv4.
- The prefix makes logs and tickets self-describing: `spn_...` is obviously a span.
- Client generation makes retries safe without an idempotency table for telemetry.

**Negative**
- Larger than a bigint (26 bytes plus prefix versus 8), costing index size on the
  largest table, `spans`.
- ULIDs leak creation timestamps, which is acceptable because `timestamp` is stored
  anyway.
- Client-generated ids trust the client not to collide; a malicious tenant could
  attempt to reuse another id, which is why every write is project-scoped and
  conflicting content returns `409 identity_conflict`.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| `bigserial` | Not client-generatable, opaque in logs, leaks volume |
| UUIDv4 | Random index insertion, unreadable, no prefix affordance |
| UUIDv7 | Equivalent ordering benefit; loses the readable prefix and buys nothing the ULID does not already give |
| Composite natural keys | Break when a trace is renamed |

## Revisit trigger

If `spans` index size becomes a measured problem, switch storage to `uuid` with
ULID-compatible ordering while keeping the prefixed form at the API boundary.
