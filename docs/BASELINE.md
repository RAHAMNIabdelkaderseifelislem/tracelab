# Baseline — what v0.1.0 actually is

**Status:** Verified · **Date:** 2026-12-27 · **Subject:** the `v0.1.0` release of
TraceLab (TypeScript implementation), verified at commit `237acfb` on `main`
plus the fixes recorded below.
**Purpose:** separate what runs from what is drawn. Every claim here was produced
by executing something; the command and its result are in §1.

This document is the reference point for the roadmap: the gaps in §4 are the
work in [ROADMAP.md](../ROADMAP.md), and nothing in §3 is claimed as a feature.

---

## 1. Verification record

Environment: Node v20.20.2, npm 10.8.2, PostgreSQL 18.6 (local cluster),
Ubuntu 24.04 sandbox. No Docker daemon, so the Compose stack was **not**
exercised here; CI does not build the images either (§5).

| # | Command | Result |
| --- | --- | --- |
| 1 | `npm ci` | Installs in ~60 s. One warning: `cookie@2.0.2` declares `node >=22` and is a transitive dependency of `light-my-request` (test injection); see §5 |
| 2 | `npm run build` | ✅ Next.js 16.5.3 compiles; 5 routes generated (`/`, `/traces`, `/traces/[id]`, `/evals`, `/_not-found`) |
| 3 | `npm run typecheck` | ✅ `tsc -b --force`, no output (clean), strict project references |
| 4 | `npm run lint` | ✅ `biome check .` — 61 files, no findings |
| 5 | `npm test` | ✅ **142 tests pass**, 8 skipped (the live suite, skipped without a database) |
| 6 | `TRACELAB_TEST_DATABASE_URL=…?sslmode=disable npm run test:live` | ✅ **8 of 8 pass** against PostgreSQL 18.6 with `db/migrations/0001_init.sql` applied |
| 7 | `npm audit` | ✅ **0 vulnerabilities** (was 7: 3 critical, 1 high, 3 moderate) |

### 1.1 What was broken, and is now fixed

All fixes are on this branch, each with the reason it was found:

| Defect | Effect | Fix |
| --- | --- | --- |
| `tinypool` (critical, via vitest 2.1.9) prototype-pollution → RCE; `vite`/`esbuild` dev-server request leak; `@vitest/mocker` path traversal and mock code injection | A malicious test dependency could execute code; the dev server could be read by any website | `vitest` 2.1.9 → **4.1.12** (all four advisories gone) |
| `zod` < 4.6.6 memory exhaustion on oversized constrained collections | A crafted ingest payload could exhaust process memory while validating | `zod` 3.25.76 → **4.6.7**; three `z.record(...)` call sites now pass an explicit key schema (the only v4 breakage in this codebase) |
| `vitest.config.ts` loaded as CommonJS while using ESM syntax | Warning on every run; would break when Vite makes the native loader the default | Renamed to `vitest.config.mts` |
| `PostgresStore` forced TLS on: `ssl: { rejectUnauthorized: false }` unconditionally | **Every** self-hosted PostgreSQL without TLS failed with "The server does not support SSL connections" — the live suite could only ever pass against a managed pooler | `sslmode` in the connection string now decides, as libpq does; managed-provider default unchanged; 5 new unit tests (`apps/api/test/store-postgres-ssl.test.ts`) |

The last one matters beyond the test suite: `docker compose up` starts a
PostgreSQL **without** TLS, so the documented self-hosting path could not work
with `TRACELAB_STORE=postgres` before this fix.

### 1.2 What was *not* verified here

| Not verified | Why | Where it is covered |
| --- | --- | --- |
| Compose stack end to end | No Docker daemon in this environment | Manual drill, tracked as a v0.9.0 exit criterion |
| Container image builds | CI has no image build step | Same |
| The hosted dashboard against a live API | The deploy has no API behind it by design (§2.5) | v0.4.0 exit criterion 7 |
| Node 22 | Only Node 20 ran here | CI runs both; green at `237acfb` |
| Python | Does not exist yet in `main` | v0.2.0 |

---

## 2. What truly works today

Everything in this section is executed by at least one of the 142 hermetic tests
or the 8 live tests, or was run by hand as described.

### 2.1 Domain core — `packages/core` (35 tests)

- Wire schemas for traces, spans, scores and the ingest payloads, validated with
  zod; ids with a stable prefix scheme; `isoDateTime` refinement.
- **Secret redaction by default**, in-process before export: secret-shaped keys
  replaced wholesale, credential-shaped substrings (provider keys, bearer tokens,
  JWTs, AWS key ids) scrubbed from free text.
- **Price book** with cache-token support; an unknown model yields `costUsd: null`,
  never `$0`.
- Percentile and regression statistics used by the gate.

### 2.2 SDK — `packages/sdk` (23 tests)

- `TraceLab` client with `trace()`, nested `span()`, `generation()`, `score()`,
  `scoreSpan()`, `flush()`, `shutdown()`, nesting via `AsyncLocalStorage`.
- HTTP and console exporters; a bounded retry budget proven by test (`gives up
  after the retry budget`); an in-memory exporter for tests.
- Never-throw contract: exporter failure does not surface in the host code path.

### 2.3 Evaluators and gate — `packages/evaluators` (53 tests)

- Deterministic: `exact-match`, `contains`, `regex-match`, `json-schema`,
  `numeric-range`, `latency-budget`, `cost-budget`.
- `llm-judge` (provider-agnostic: you pass the function).
- `runEval()` with bounded concurrency, per-case results and a summary.
- `assertNoRegression()` + `formatRegressionReport()`: per-evaluator drift with a
  pass/regress verdict, ignoring improvements.

### 2.4 API — `apps/api` (26 tests)

Fastify 5, bearer auth compared in constant time, two `Store` implementations
(`MemoryStore`, `PostgresStore`) behind one contract:

| Route | Auth | Behaviour |
| --- | --- | --- |
| `GET /health` | no | Service status |
| `POST /v1/ingest` | yes | Batch ingest of traces with spans |
| `POST /v1/scores` | yes | Attach scores to traces or spans |
| `GET /v1/traces` | no | List with filters, cursor pagination |
| `GET /v1/traces/:id` | no | Trace with spans |
| `GET /v1/traces/:id/scores` | no | Scores for a trace |
| `GET /v1/stats` | no | Window aggregates |
| `POST /v1/eval-runs` | yes | Persist an eval run with results |
| `GET /v1/eval-runs`, `/v1/eval-runs/:id` | no | Eval run history and detail |

`PostgresStore` is verified against a **real** database: nested spans, project
scoping, search and tag filters, cursor pagination, score range handling, eval-run
persistence and aggregates (8 live tests). The schema is
`db/migrations/0001_init.sql`: **4 tables** (`traces`, `spans`, `scores`,
`eval_runs`) — not the 40 designed in `DATABASE_SCHEMA.md`.

### 2.5 Dashboard — `apps/web`

Next.js 16 App Router, five routes: overview, trace list, trace detail with a span
waterfall, eval history, not-found. It renders a **labelled demo dataset**
(`lib/demo.ts`) when no API is reachable — the hosted deployment
(`tracelab-web.vercel.app`) is in that state, and says so in a banner.

### 2.6 Tooling

npm workspaces, strict TypeScript project references, Biome, Vitest, GitHub
Actions (Node 20/22: lint → typecheck → test → build → API smoke), CodeQL,
tag-driven release workflow, Dockerfiles and a Compose file (postgres + api), and
a runnable example in `examples/quickstart`.

---

## 3. What is only designed (no code)

These exist as documents — some in great detail — and **must not be presented as
features**. The line counts are of specification, not implementation.

| Area | Where it is designed | State |
| --- | --- | --- |
| **Target evaluation** — target registry, connectors, probe, black-box and instrumented runs, architecture map, fault localisation, metric catalog with levels | PRODUCT_SPECIFICATION §8 M19 (26 requirements) | ⛔ Nothing implemented. The central module of the product does not exist yet |
| Dataset and dataset-version management | Spec M08, DATABASE_SCHEMA §8.2 | ⛔ Datasets live in code, not in the database |
| Experiments, replay, comparison | Spec M09 | ⛔ A run is persisted; nothing groups or replays it |
| Prompt and config versioning | Spec M10 | ⛔ |
| Regression gate on stored baselines | Spec M11 | 🟡 The library computes drift between two in-memory runs; there is no server-side baseline, no CLI, no exit-code contract |
| Alerts, alert events, incidents | Spec M12, DATABASE_SCHEMA §10.2–10.3 | ⛔ **After 1.0** (ADR-0029) |
| Fault localisation / diagnosis engine | Spec M13, ARCHITECTURE §11 | ⛔ |
| Python SDK (canonical, per ADR-0027) | Spec M01, ARCHITECTURE §7 | ⛔ |
| OTel-compatible ingest, span mapping | Spec M02, ADR-0013 | ⛔ |
| Multi-user auth, roles, project-scoped keys | Spec M16, SECURITY_MODEL | ⛔ Single shared key and local mode only |
| Audit log | Spec M17, DATABASE_SCHEMA §10.6 | ⛔ |
| Retention policies, backup tooling | Spec M18, ADR-0022 | ⛔ |
| Job queue and worker | ARCHITECTURE §12, ADR-0006 | ⛔ Everything is synchronous in-process |
| Tailwind + shadcn/ui dashboard | ADR-0020 | ⛔ Hand-written CSS |
| 43-table schema | DATABASE_SCHEMA.md | ⛔ Design target; 4 tables installed (ADR-0028: they arrive per release) |
| Row-level security | ADR-0016 | ⛔ Deferred with a named trigger |

---

## 4. Gaps against the product goal

The product goal is: *catch quality regressions in an agentic system before users
do, and explain why.* Measured against that, the baseline is missing the middle
of the sentence.

| Gap | Why it blocks the goal | Closed by |
| --- | --- | --- |
| **No target registry or connectors** | There is nothing to evaluate except an already-instrumented process. "Evaluate my agent" requires writing SDK code first | v0.3.0 |
| **No golden datasets in the database** | Evaluation cases live in the caller's code, so a result cannot be reproduced by anyone else, and cannot be re-run after the code moves | v0.3.0 |
| **No observability levels** | Nothing distinguishes "the agent made no tool call" from "we could not see tool calls". Reports silently imply the first | v0.3.0–v0.5.0 |
| **Metrics are code constants, not a catalog** | A metric cannot declare what it needs, so unavailability cannot be explained; each new metric is a code change and an API change | v0.5.0 |
| **No fault localisation** | A failing case yields a score and nothing else. The user still has to read the trace and guess | v0.6.0 |
| **No benchmark of the gate itself** | Nobody has proven the regression gate fires on a real regression and stays quiet on a control. Until then the gate is unvalidated code | v0.7.0 |
| **No server-side baselines or CLI gate** | The gate cannot run in CI without bespoke glue | v0.7.0 |
| **No architecture map** | The system's declared shape and its observed shape are never compared, so "which component is at fault" has no vocabulary | v0.4.0 |
| **No multi-turn evaluation** | Agents are conversational; single call-in/call-out cases measure a slice of the behaviour | v0.8.0 |
| **No tenancy beyond one key** | A team cannot use it; every user shares one credential and the audit trail names nobody | v0.8.0 (root fixed in v0.2.0) |
| **No alerting** | Nobody is told when quality drops while they sleep — deliberately deferred to after 1.0 (ADR-0029) | post-1.0 |
| **No Python** | The stack the product is mandated to run on does not exist; the SDK is TypeScript-only | v0.2.0 → v0.4.0 |

Two structural gaps are worth naming separately, because they are not features:

1. **The schema is 4 tables against a design of 40.** The design is not wrong; it
   was simply never installed. ADR-0028 replaces the big-bang migration with
   per-release delivery, so "designed" and "installed" stop diverging.
2. **The tenancy root was ambiguous.** The spec said workspace, the schema said
   organisation. ADR-0025 settles it on the organisation before any query is
   written against the wrong predicate.

---

## 5. Known limits and accepted risks

| Item | Severity | Status |
| --- | --- | --- |
| `cookie@2.0.2` requires Node ≥ 22 but is pulled in on Node 20 by `light-my-request` | Low | Accepted. The served API path does not use cookies (bearer auth only); the affected code is Fastify's test-injection helper, which passes on Node 20. Revisit when engines move to ≥ 22 or Fastify's dependency updates |
| Dashboard runs on demo data in the hosted deployment | Medium | By design: no API is deployed behind it. Labelled in the UI and in README |
| Two implementations, one product | Medium | Deliberate and time-boxed; the TypeScript implementation is the oracle until v0.4.0 parity, retired at v0.7.0 |
| Containers unbuilt in CI | Medium | The Compose path is documented but unproven; v0.9.0 drill |
| Coverage measured only for `core`, `sdk`, `evaluators`, `apps/api` | Low | Reported by `npm run test:coverage`; the 85% floor is a v0.2.0→v0.3.0 CI gate |
| 19 Dependabot alerts were open at the start of this work | High | **Resolved**: `npm audit` reports 0 (see §1.1). Alerts are re-checked on the next CI run against the new lockfile |
| No row-level security | Medium | Deferred with a named trigger (ADR-0016); tenancy is enforced in the query layer plus composite FKs once v0.2.0 lands |
| `openapi.json` is not generated or diffed | Medium | No contract test exists; the v0.3.0 exit criteria add it |

---

## 6. What "works today" means for a user

Concretely, a user can: install the SDK, trace an LLM call with nested spans and
token cost, get secrets redacted, send it to a self-hosted API, score it, run an
evaluation suite in code with seven deterministic evaluators plus a judge, and
fail a CI step when scores drift between two runs they hold in memory.

A user **cannot**: point TraceLab at an agent endpoint, keep a dataset in the
product, re-run someone else's evaluation, be told which component is at fault,
see a metric's unavailability explained, use Python, or be alerted when quality
drops. Those are the roadmap.

---

## Appendix — v0.2.0 verification record (2026-12-27)

Same rule as above: every row was produced by running the command, on this tree,
on branch `feat/v0.2.0-python-core`.

Environment: Node v20.20.2, Python 3.13, PostgreSQL 16 (local cluster,
`/tmp/pgsock`). No Docker daemon in the sandbox, so `docker compose up` was **not**
exercised here — `make dev` (the same processes, started directly) was, and CI
runs the database half of the stack on a Postgres service container.

| # | Command | Result |
| --- | --- | --- |
| 1 | `cd backend && .venv/bin/pytest tests -q` | ✅ **97 tests pass** on SQLite (27 Postgres-only tests skipped) |
| 2 | `TRACELAB_DATABASE_URL=postgresql+psycopg://… .venv/bin/pytest tests -q` | ✅ **97 of 97 pass**, nothing skipped |
| 3 | `TRACELAB_DATABASE_URL=…/tracelab_migrations python scripts/check_migrations.py` | ✅ `ok: 8 tables upgrade, match the models, and downgrade` (also on SQLite) |
| 4 | `cd sdk/python && pytest tests -q` | ✅ **9 of 9 pass** |
| 5 | `ruff check backend sdk/python shared tools examples` | ✅ no findings (54 files); `ruff format --check` clean |
| 6 | `mypy src` in `backend/`, `sdk/python/`, `shared/` | ✅ strict, no issues (26 + 3 + 5 files) |
| 7 | `python tools/parity/run.py --start-typescript --start-python` | ✅ `ok typescript vs golden`, `ok python vs golden` — **parity holds**, 25 steps |
| 8 | `npm run lint` / `typecheck` / `test` / `build` | ✅ 70 files; clean; **142 tests pass**, 8 skipped; 4 routes (`/`, `/traces`, `/traces/[id]`, `/_not-found`) |
| 9 | `make dev` then `make example` | ✅ dashboard lists `support-agent` at `/traces`; `/traces/<id>` renders 4 spans and 2 scores |
| 10 | `make example-fail` | ✅ error trace: 3 spans, `status=error`, `errorRate 0.5` after both runs |

What the loop produces, end to end and observable in the dashboard: an ingested
trace with a retriever span, two `llm` spans with usage and cost, a tool span, and
two scores; the list, the waterfall and `/v1/stats` all agree with the TypeScript
reference over the shared fixture.

### 10.1 The container path, short of a daemon

No Docker daemon here, so the images were checked by the strongest means
available instead of assumed:

| Check | Result |
| --- | --- |
| `docker-compose.yml` against the official Compose specification JSON schema | ✅ valid |
| `hadolint` 2.12.0 on both Dockerfiles | ✅ no findings (two documented ignores) |
| `sh -n` on the API image's `CMD` chain | ✅ valid |
| The image's install path, simulated: fresh venv + non-editable `pip install ./shared ./backend ./sdk/python`, then `tracelab-db upgrade`, `tracelab-db ensure`, `tracelab-api`, `tracelab-worker` | ✅ migrations applied, project provisioned, `/health` green, worker started and stopped cleanly |

That last row found a real defect: `tracelab-db` computed its Alembic root from
`__file__`, which is correct in a source checkout and wrong in an installed
package — the container would have failed with *No 'script_location' key found in
configuration* on first boot. The wheel now carries `alembic.ini` and the
revisions, and `TRACELAB_ALEMBIC_ROOT` overrides the lookup.

A `docker` CI job builds both images and smoke-tests the API image's own `CMD`, so
the next occurrence is caught by the gate rather than by a user.

### 10.2 The first CI run, and what it caught

The first run of the new jobs on PR #23 was green for `parity`, `docker`, both
`verify` jobs and the audit, and red for both Python test jobs. The cause was
worth the red build: starlette's `TestClient` requires **httpx2** from starlette
0.49 on, and the local venv had an older starlette that still accepted `httpx`.
A hand-written `pip install pytest pytest-asyncio …` in CI had drifted from the
package's own `dev` extra.

Fixed by making the extra the single source of truth — `pip install -e
"./backend[dev]"` in CI, with `httpx2` and `httpx` both listed so the suite runs
against either starlette — and the suite was re-run on a clean venv built exactly
the way CI builds it before pushing.

The second run fixed that and caught the next one: on the Postgres job the
migration check ran against the same database the test suite had just migrated,
so it refused to start (*database is not empty*). Reversibility can only be proven
from empty, so CI now creates a dedicated `tracelab_migrations` database for it,
and the script says why it refused instead of looking like a schema bug. Both
failures were reproducible locally by running the jobs' steps in order — which is
now the pre-push check.

Not verified here, and why: the images themselves (no daemon — the `docker` job
covers them), Vercel deployment (no CLI), and the new CI jobs (defined, first run
on the pull request).
