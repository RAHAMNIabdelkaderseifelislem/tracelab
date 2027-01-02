# ADR-0033: Retire the TypeScript API

**Status:** Accepted - **Date:** 2026-12-27 - **Supersedes:** ADR-0001 decision point 2

## Context

ADR-0001 kept the v0.1.0 TypeScript API (`apps/api/`, Fastify + `pg`, 10 routes)
"only until Python parity is proven, then removed". The parity gate (ADR-0027)
replayed a shared 25-step fixture (`tools/parity/`) against both servers and
required identical observable behaviour. By v0.8.1 the Python API carried 98
route operations; the TypeScript API had not been extended since the tracing
loop it prototyped.

ARCHITECTURE_REVIEW R1 already recommended retiring `apps/api/` once the gate
criteria passed. This ADR records that the condition was met and the retirement
executed for the v0.9.0 release candidate.

## Evidence at decision time

- Parity harness final run (2026-12-27, on `main@52d0750`): both implementations
  match the recorded golden on all 25 fixture steps ("parity holds"). The
  harness exits non-zero on any drift; CI job `parity (typescript vs python)`
  was green for every release since the gate landed.
- Route inventory: every TypeScript route has a Python equivalent. The single
  structural delta is the v0.3+ rename `/v1/eval-runs*` → `/v1/runs*`, whose
  Python surface is a superset of the three prototype routes and is covered by
  the Python suite (the parity fixture never exercised eval-runs).
- The dashboard and all shipping clients already talk to the Python API; deploys
  of the TypeScript server were prototype-only (`docs/self-hosting.md` sections
  describing it were rewritten in the same change).

## Decision

Remove, in one change:

- `apps/api/` (Fastify server, in-memory and Postgres stores, its 3 test files)
- `tools/parity/` and `PARITY.md` (the harness has nothing left to compare)
- `db/migrations/0001_init.sql` (prototype schema; Alembic is the sole schema
  authority per ADR-0023 and nothing live mounted this file)
- The CI `parity` job and the TypeScript smoke step; root `tsconfig.json`
  reference; `test:live`/`dev:api` root scripts; the `apps/api` lockfile entry
  in `tools/check_versions.py`

Behavioural rules that originated in the parity contract remain documented in
the Python modules that own them (`telemetry/service.py`, `core/shaping.py`).

## Consequences

**Positive**

- One backend to secure, test and reason about; the security review surface
  halves. (The retired TS `PostgresStore` SSL handling tested by
  `store-postgres-ssl.test.ts` was prototype-only behaviour; PostgreSQL
  connectivity for the product is covered by the Python `python-postgres` CI
  job and `check_migrations.py`.)
- Removes `fastify`, `pg` and the API's `zod` instance from the dependency
  tree (lockfile regenerated; see the v0.9.0 readiness record).

**Negative / accepted**

- The golden fixture no longer guards the wire contract. The Python suite
  (800+ tests, including the contract tests for every route the fixture
  covered) is now the only guard; a future deliberate contract change has no
  second implementation to embarrass it.
- Anyone mid-migration from a v0.1/v0.2 deployment must move to the Python API
  (paths for runs changed in v0.3). This was already true in practice.

## Alternatives

- Keep the TS API as a dormant reference: rejected — dormant code still
  collects CVEs, and ADR-0001 set the exit condition in advance.
- Convert the harness to a Python-only golden replay: rejected for now; the
  pytest suite pins the same behaviour without a second snapshot to maintain.
  Revisit if contract regressions reach users.

## Revisit trigger

Re-open only if a second API implementation is ever proposed. The parity
fixture and golden survive in git history (`tools/parity/` at `52d0750`).
