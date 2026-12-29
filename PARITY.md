# Parity: the Python core against the TypeScript reference

v0.2.0 replaces the TypeScript API with a Python service. The risk in that move
is not that the new service is broken — tests catch that — it is that it is
*subtly different*: a cursor encoded the other way, an error answered 400
instead of 401, `p95` computed over a different population. Clients would not
notice until their dashboards disagreed with their alerts.

So the rule for this release, from [ADR-0027](docs/adr/0027-python-is-the-canonical-sdk.md),
is: **the TypeScript API is the reference until the parity check passes.** The
Python service is correct when it is indistinguishable from the reference.

## What runs

```
tools/parity/fixture.json    25 ordered steps: method, path, body, expectations
tools/parity/run.py          replays the fixture, normalises, diffs structurally
tools/parity/golden/parity.json  the TypeScript reference's responses, recorded
```

```bash
# the gate: replay against both implementations
backend/.venv/bin/python tools/parity/run.py --start-typescript --start-python

# re-record the reference after an intended behaviour change
backend/.venv/bin/python tools/parity/run.py --start-typescript --start-python --write-golden
```

Both servers are started by the harness: the TypeScript API on `127.0.0.1:8787`
(in-memory store), the Python API on `127.0.0.1:8001` (a throwaway SQLite file,
bootstrapped with a fresh project named `parity`). If either port is already
taken the harness exits instead of comparing against a stranger's service — a
stray `make dev` used to produce a wall of 401s that looked like a parity bug.

Exit status is non-zero on the first difference, and the diff is printed as
`target[step].path: expected != actual`. CI runs this as the `parity` job, so a
behaviour change that only one implementation gets turns the build red.

## What the fixture covers

| # | Steps | Behaviour pinned |
| --- | --- | --- |
| 1 | ingest ×3 | two traces with three spans; replaying the same batch (idempotent upsert) |
| 2 | scores ×3 | numeric, boolean and a score attached to a span |
| 3 | `GET /health` | liveness shape |
| 4 | `GET /v1/traces` | default page, `limit`, `search` by name and by id, `status=error`, `status=ok`, `tags=prod,beta`, `from`, `to` |
| 5 | `GET /v1/traces/{id}` | detail, `404` for a missing id, and `/scores` |
| 6 | `GET /v1/stats` | default 24h window, explicit window, over-large window |
| 7 | errors | malformed payload (400), forbidden trace id (403), unauthenticated write (401), unknown route (404) |

Every `GET` and every score body carries `projectId=parity`. The TypeScript
reference defaults to `default`, so without it the two implementations are asked
different questions and the comparison is meaningless.

## The four normalisations

Only values that genuinely differ between two runs of the *same* implementation
are normalised. Everything else — every field, in every response — must match
exactly, floats to 1e-9.

1. **Timestamps.** ISO-8601 strings become `<ts:epochMillis>`. The fixture
   supplies all timestamps, so a mismatch means the two implementations
   interpreted an input differently. Exception: `createdAt`, the server's own
   clock for a score, becomes `<now>`.
2. **Generated ids.** `scr_*` and `job_*` values become `<id>`. Trace, span and
   key ids come from the fixture or the caller and are compared.
3. **Process identity in `/health`.** `version`, `store` and `uptimeSeconds`
   describe the process, not the behaviour, so they become `<version>`,
   `<store>`, `<uptimeSeconds>`.
4. **Absent-versus-null optional fields.** A key listed in `OPTIONAL_KEYS` may be
   missing on one side when its value is `null`, `{}` or `[]`. Both
   implementations prune nulls from stored payloads; the reference then adds
   `sessionId: null` / `userId: null` back on derived *list* items, and the
   Python service does the same, so this tolerance only absorbs fields the
   fixture never sets.

Framework wording is **not** part of the contract: the message inside
`issues[n]` is ignored (zod and Pydantic phrase things differently), while the
status code, the `error` code and the issue **paths** are compared.

## The two documented deviations

Both are deliberate, both are invisible to the fixture, and both are recorded
in the docstring of `backend/src/tracelab_server/telemetry/service.py`:

1. **Scores are idempotent.** A retried export updates the existing score row
   instead of appending a duplicate. The reference appends. The fixture sends
   each score once, so the two agree on everything it can observe; the difference
   is what a retry does, and losing a score to a network blip is worse.
2. **A trace id may not cross projects.** The reference keys traces by id alone;
   in the Python service a trace id owned by another project is a `403`. Tenancy
   is the point of v0.2.0, and this is the one place the reference is simply
   wrong.

Neither deviation can grow silently: widening either one requires changing this
file, which is a reviewable diff.

### Hardening the reference does not have

Parity is over the *fixture*: well-formed requests. Two kinds of input are
deliberately answered differently, because the reference's answer is a defect.
Neither is exercised by the fixture, and neither weakens parity on it:

| Input | Reference | Python | Why |
|---|---|---|---|
| `GET /v1/traces?from=not-a-date` | `200`, filter ignored | `400 invalid_payload` | Silently ignoring a filter returns the wrong rows |
| body over 8 MiB, declared or chunked | parsed | `413 payload_too_large` | The reference will parse a 5 MiB span; batches are bounded, bytes were not |
| duplicate trace/span id inside one batch | last copy wins, `202` | `400 invalid_payload` | An ambiguous batch is a client bug; overwriting silently loses data |

### The gate does not expire

The fixture's traces are stamped `2026-12-27T10:00Z` and one step asks for the
*default* statistics window — 24 hours. Measured from a real clock that step is
correct for exactly one day: on 2026-12-28 the gate failed with
`traceCount 0 != 2` on **both** implementations, which is a statement about the
calendar, not about parity. Both servers now read `TRACELAB_FIXED_NOW`, and the
harness pins it to `2026-12-27T10:05:00.000Z` — after the fixture's data, before
the end of its window. Python: `tracelab_core.clock.now()`. TypeScript:
`apps/api/src/clock.ts`. Start a server by hand to compare against it and you
must set the same variable; the harness does it for you when it starts them.

Two more behaviours the fixture happens to be blind to, so they carry their own
tests instead of a golden step:

- **Ingest redaction.** The server re-applies the SDK's policy, and the fixture
  never reads back a secret-bearing field (step 16 reads `trc_parity_2`, whose
  payload carries no credential). If a future step does read one back, the gate
  will fail on purpose: that is the moment to record the divergence here.
- **Job payloads in `GET /v1/jobs`.** The fixture has no job steps.

Two more are now *identical* to the reference and were divergences until the
review fixed them: `limit<=0` (both return 50) and LIKE metacharacters in
`search`/`tags` (both treat `%` and `_` as literals).

## Correcting the Python service instead

The first parity run failed on eight things, and in every case the reference won:

- `projectId` is required on an ingested trace (it was optional).
- Nulls are pruned from stored and returned payloads (`exclude_none=True` plus a
  `_prune` on serialisers); `bookmarked` is absent unless true.
- **401 before 400.** FastAPI validates the body before dependencies run, so an
  unauthenticated malformed request was answered `400`. Fixed by authenticating
  in middleware, before routing.
- The `404` body includes the query string:
  `No route for GET /v1/nope?projectId=parity`.
- One validation issue per field path (Pydantic reports one per union member).
- An `OPTIONS` catch-all route was shadowing real routes and turning them into
  `405`s; it is gone.
