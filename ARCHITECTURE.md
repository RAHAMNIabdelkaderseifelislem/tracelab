# Architecture

**Status:** Accepted for implementation planning · **Version:** 2.1.0 · **Date:** 2026-12-27
**Supersedes:** v1.x of this file (TypeScript/Fastify backend, now a reference prototype)
**Implements:** [PRODUCT_SPECIFICATION.md](docs/PRODUCT_SPECIFICATION.md) v1.1.0 (19 modules; M19 Target Evaluation)
**Companions:** [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) · [API_DESIGN.md](API_DESIGN.md) · [SECURITY_MODEL.md](SECURITY_MODEL.md) · [ROADMAP.md](ROADMAP.md) · [docs/adr/](docs/adr/README.md) · [docs/ARCHITECTURE_REVIEW.md](docs/ARCHITECTURE_REVIEW.md)

---

## 0. How to read this document

| If you want to know… | Read |
| --- | --- |
| The shape of the system in one page | §2 |
| Which directory a file belongs in | §4 |
| Where to put a new feature without breaking boundaries | §5 |
| How a trace travels from SDK to screen | §8 |
| How an evaluation run executes and fails | §9 |
| How regression verdicts and diagnosis are computed | §10, §11 |
| How work runs in the background | §12 |
| Exact tables, types, indexes, retention | [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) |
| Exact endpoints, payloads, errors | [API_DESIGN.md](API_DESIGN.md) |
| Authn/authz, secrets, threat model | [SECURITY_MODEL.md](SECURITY_MODEL.md) |
| Why a decision was made and what it cost | [docs/adr/](docs/adr/README.md) |
| What is still undecided | [docs/ARCHITECTURE_REVIEW.md](docs/ARCHITECTURE_REVIEW.md) §4 |
| What exists today versus what is drawn | [docs/BASELINE.md](docs/BASELINE.md) |

**2.1.0 amendments** (this document describes the *target* architecture; the
schedule below it follows ROADMAP 3.0.0):

1. **The organisation is the tenancy root** (ADR-0025). Workspaces group projects
   inside an org and are not a security boundary; §13 item 6 and §15 apply it to
   storage and to every scoped query.
2. **Tables arrive per release** (ADR-0028). `DATABASE_SCHEMA.md` is the design
   target, not an installed artifact; §1.2 of that file maps each table to the
   release that creates it. There is no 43-table first migration.
3. **Alerts and incidents are designed but unscheduled** (ADR-0029). The
   `alerting` module survives in §5.2 so the boundary is not lost; its tables, its
   job kinds (`alert_evaluate`, `webhook_deliver`) and its API surface are
   **post-1.0**. Nothing in the 0.x line blocks on them.
4. **Python is the canonical SDK** (ADR-0027); §7 describes it, and the
   TypeScript SDK mirrors it through a shared fixture corpus.

Rules of the document: statements are normative unless marked *planned*. Every
non-obvious decision carries an ADR reference. §23 lists the invariants that a
reviewer can check mechanically.

---

## 1. Context, constraints and forces

### 1.1 Mandated technology (fixed, not negotiable)

| Layer | Technology | Notes |
| --- | --- | --- |
| Backend language | Python ≥ 3.11 | 3.11 for `TaskGroup`/`ExceptionGroup`; 3.12 tested in CI |
| Web framework | FastAPI | Async ASGI, OpenAPI as the contract source |
| ORM | SQLAlchemy 2.0 | Declarative, typed `Mapped[]` style, sync `Session` (ADR-0004) |
| Migrations | Alembic | One head, autogenerate reviewed by hand, no destructive autogen |
| Validation | Pydantic v2 | Shared request/response models; OpenAPI generated from them |
| Frontend | Next.js (App Router) | React Server Components for reads |
| Frontend language | TypeScript, strict | Types generated from OpenAPI, never hand-written |
| Styling | Tailwind CSS + shadcn/ui | Tokens in one place; components vendored into the repo |
| Database | PostgreSQL ≥ 15 | 16 recommended; 15 is the compatibility floor |
| Cache/queue (optional) | Redis | Optional acceleration only — never a correctness dependency |
| Containers | Docker + Docker Compose | Compose is the self-host contract |
| CI | GitHub Actions | Path-filtered, matrixed, container-building |
| Frontend hosting | Vercel | Dashboard only; the API is not hosted there |
| AI | Provider-independent adapters, optional free-tier APIs, Ollama-compatible local inference, deterministic evaluation with zero external AI | The product must be fully usable with no LLM provider configured |
| Observability | OpenTelemetry-compatible, structured JSON logs, correlation IDs, distributed trace IDs, span parent/child, error records, CI/CD telemetry | TraceLab instruments itself with the model it observes |

### 1.2 Forces

| Force | Consequence |
| --- | --- |
| Self-hostability is a product principle (PP-3) | No mandatory external service. Redis, object storage and LLM providers are all optional. One `docker compose up` must work offline after images are present. |
| Provider and framework independence (PP-1, PP-2) | All vendor contact happens behind one narrow port (`LLMProvider`). No vendor SDK in domain code. |
| Reproducibility (PP-4) and determinism (PP-8) | Versions and price books are immutable and content-addressed; every number records how it was derived. |
| Evidence-based diagnosis (PP-5) | Findings must reference stored artifacts; the schema must be able to express those references. |
| No fabricated metrics (PP-10) | `NULL` is a first-class value. Unknown cost is unknown, not zero. |
| Avoid enterprise complexity before 1.0 (spec §12) | No SSO, no SAML, no multi-region, no plugin sandbox, no billing. |
| Two language ecosystems | Python backend, TypeScript frontend and TS SDK. The boundary must be an OpenAPI contract, not shared code. |

### 1.3 Non-goals for this version

Kubernetes operators, event streaming (Kafka), a separate query engine
(ClickHouse/Druid), a plugin marketplace, real-time tail (WebSocket) ingestion,
and a hosted multi-tenant SaaS control plane. Each has a documented revisit
trigger in §22.

---

## 2. High-level architecture

TraceLab is a **modular monolith**: one Python deployable that is also a worker,
one PostgreSQL database, one Next.js app, and SDKs that talk to the API. Modules
are separated by explicit interfaces and enforced import rules, so any module can
be extracted later without rewriting its callers.

```
                    ┌─────────────────────────────────────────────┐
   User's LLM app   │  Python SDK  (tracelab)   TS SDK (@tracelab/sdk)
   ────────────────▶│  buffer · redact · batch · never throw      │
                    └───────────────┬─────────────────────────────┘
                                    │ HTTPS  POST /v1/ingest/*   (bearer API key)
                                    ▼
   Browser ───────────────┐   ┌───────────────────────────────────────────┐
   (Next.js on Vercel)    │   │            tracelab-api  (FastAPI)        │
   server components      ├──▶│  middleware: correlation, authn, tenancy, │
   + BFF route handlers   │   │  rate limit, error envelope, audit hook    │
                          │   │  routers → services → repositories         │
   CI job ────────────────┘   └───────┬───────────────────────────┬───────┘
   (gate CLI)                         │ SQLAlchemy 2.0 (sync)     │ enqueue
                                      ▼                           ▼
                            ┌───────────────────┐      ┌────────────────────┐
                            │  PostgreSQL ≥ 15  │◀─────│  tracelab-worker    │
                            │  data · queue     │      │  SKIP LOCKED loop   │
                            │  (jobs table)     │      │  eval · rollups ·   │
                            └───────────────────┘      │  retention · alerts │
                                      ▲                 │  · diagnosis        │
                            ┌─────────┴─────────┐       └──────────┬──────────┘
                            │  Redis (optional) │                  │
                            │  cache · limits   │       ┌──────────▼──────────┐
                            └───────────────────┘       │ LLMProvider adapters │
                                                        │ openai-compatible ·  │
                                                        │ anthropic · ollama ·  │
                                                        │ vllm · fake          │
                                                        └──────────────────────┘
```

### 2.1 Three planes

| Plane | Contents | Shared nothing? |
| --- | --- | --- |
| **Data plane (write)** | Ingestion, span/trace persistence, score writes | Must stay available and cheap; the SDK contract is "never block the app" |
| **Compute plane** | Evaluation runs, rollups, retention, diagnosis, alert evaluation | Latency-tolerant, retryable, cancellable, runs in the worker |
| **Control plane** | Users, orgs, projects, keys, prompts, datasets, alerts, audit | Low volume, high value, audited and transactional |

The split matters because the planes have contradictory requirements: ingestion
optimises for tail latency and never throwing; compute optimises for
determinism and completeness; control optimises for auditability. Keeping them
in one process is fine at first (ADR-0002); keeping their **interfaces** separate
from day one is what makes later extraction cheap.

### 2.2 Two deployables, one codebase

`tracelab-api` and `tracelab-worker` are the same image with different entrypoints
(`tracelab.api.main:app` vs `tracelab.worker.main:run`). This keeps business
logic single-sourced: a service function does not know whether it was called by
HTTP or by a job.

---

## 3. Component architecture

| Component | Responsibility | Owns | Must not |
| --- | --- | --- | --- |
| `tracelab-api` | HTTP surface, authn/authz, validation, error envelope, audit hooks | Request lifecycle | Contain business logic beyond orchestration |
| `tracelab-worker` | Async execution of queued work | Job lifecycle, retries, cancellation | Serve user HTTP |
| Scheduler (§12.6) | Enqueues time-based work (rollups, retention, alert evaluation, calibration) | Cron semantics | Be the only way recurring work happens |
| PostgreSQL | Durable state **and** the job queue | Transactions, referential integrity | Hold secrets in plaintext |
| Redis (optional) | Rate-limit counters, hot read cache, job-wakeup hints | Ephemeral acceleration | Hold data whose loss changes a result |
| Next.js app | Dashboard, trace explorer, review UI, BFF proxy | Rendering, session cookie | Hold long-lived API keys |
| Python SDK | In-process instrumentation for user apps | Buffering, redaction, context propagation | Throw into user code paths, or block them |
| TS SDK | Same contract for Node/edge/Next apps | Same | Same |
| Provider adapters | One narrow port to LLMs (ADR-0017) | Request shaping, timeouts, retries, cost | Leak vendor types upward |
| Gate CLI (`tracelab`) | CI entrypoint: run gates, print reports, exit codes | Exit-code contract | Require a browser session |
| OTel pipeline | Self-instrumentation, OTLP export | Spans, metrics, log correlation | Become mandatory for correctness |

---

## 4. Repository structure

```
tracelab/
├── ARCHITECTURE.md              # this file
├── DATABASE_SCHEMA.md
├── API_DESIGN.md
├── SECURITY_MODEL.md
├── ROADMAP.md
├── README.md · CHANGELOG.md · CONTRIBUTING.md · CODE_OF_CONDUCT.md · SECURITY.md · LICENSE
├── Makefile                     # single entrypoint: make dev/test/lint/migrate/e2e
├── docker-compose.yml           # the self-host contract
├── .env.example                 # every variable, no values
│
├── backend/                     # ── Python · the product's brain ───────────
│   ├── pyproject.toml           # uv-managed, ruff + mypy strict + pytest
│   ├── uv.lock                  # committed: reproducible installs
│   ├── alembic.ini
│   ├── Dockerfile               # multi-stage; api + worker share it
│   ├── migrations/              # Alembic: versions/, env.py
│   ├── src/tracelab/
│   │   ├── core/                # domain primitives, ids, errors, clock, config
│   │   ├── db/                  # engine, session, base, types, pagination
│   │   ├── tenancy/             # orgs, users, members, sessions, api keys
│   │   ├── projects/            # projects, environments, settings, retention cfg
│   │   ├── telemetry/           # traces, spans, events, model calls; ingest+query
│   │   ├── registry/            # providers, models, price books
│   │   ├── metrics/             # rollups, timeseries, aggregation SQL
│   │   ├── prompts/             # prompts, versions, aliases, config sets
│   │   ├── evaluation/          # datasets, evaluators, runs, results, experiments
│   │   ├── regression/          # baselines, gate verdicts, reports
│   │   ├── diagnosis/           # analyzers, evidence, ranking, narration gate
│   │   ├── alerting/            # rules, events, incidents, webhook delivery
│   │   ├── audit/               # append-only audit writes and queries
│   │   ├── jobs/                # queue, worker runtime, job-kind registry
│   │   ├── providers/           # LLMProvider port + adapters
│   │   ├── observability/       # OTel setup, JSON logging, correlation ids
│   │   ├── api/                 # FastAPI app: routers, schemas, deps, middleware
│   │   └── worker/              # worker entrypoint, scheduler entrypoint
│   └── tests/                   # unit · integration · contract · golden · perf
│
├── apps/web/                    # ── Next.js dashboard ──────────────────────
│   ├── app/                     # App Router: (auth) (dashboard) routes, API BFF
│   ├── components/ui/           # shadcn/ui primitives, vendored
│   ├── components/              # product components (waterfall, diff, gates)
│   ├── lib/                     # api client (generated), session, formatting
│   ├── styles/                  # tailwind.css + design tokens
│   ├── tailwind.config.ts
│   └── e2e/                     # Playwright specs
│
├── sdks/
│   ├── python/                  # `tracelab` on PyPI — instrumentation + client
│   │   ├── src/tracelab/        # trace/span/generation/score, exporters, redaction
│   │   └── tests/
│   └── ts/                      # `@tracelab/sdk` on npm
│
├── config/                      # evaluator presets, price books (dated JSON)
│   └── price-books/2026-12-01.json
│
├── examples/                    # one runnable example per application shape
├── docs/
│   ├── adr/                     # architecture decision records + index
│   ├── ARCHITECTURE_REVIEW.md    # consistency review, open decisions
│   ├── concepts.md · evaluators.md · api-reference.md · self-hosting.md
│   └── runbook.md               # operator procedures (v1.0 gate)
│
├── infra/
│   ├── vercel/                  # project settings, build expectations
│   └── ghcr/                    # image publishing notes
└── .github/workflows/           # ci · integration · release · codeql
```

**Placement rules.** Python that the product runs → `backend/`. Python that user
applications import → `sdks/python/`. TypeScript that user applications import →
`sdks/ts/`. TypeScript that renders UI → `apps/web/`. If code must be shared
across the language boundary, it is a **schema**, generated into both — never a
copy-paste.

Rationale for four new root-level documents (§4 table above): the mandated
deliverables are entry points for different readers (operator, integrator,
security reviewer). They are cross-linked, and this file is the index.

**Known inconsistency, resolved in review:** the repository currently ships a
TypeScript Fastify API in `apps/api/` plus `packages/core`, `packages/evaluators`
and `packages/sdk`. Those are superseded; see §4.1 and ADR-0001/ADR-0021.

### 4.1 Disposition of the existing v0.1.0 TypeScript implementation

| Existing artifact | Disposition | Rationale |
| --- | --- | --- |
| `apps/api/` (Fastify, `pg`, memory store) | **Retained as a reference prototype until the Python API reaches parity, then removed** | It is a working oracle: its 26 API tests and live-Postgres suite encode behaviour the Python port must match. Deleting it early loses that. |
| `packages/core/` | **Becomes the internal dependency of the TS SDK**, then trimmed to what the TS SDK needs | TS SDK still needs types, ids, redaction, cost. Shared Python/TS behaviour is defined by golden fixtures, not by shared code. |
| `packages/evaluators/` | **Becomes a Python module** (`tracelab.evaluation.evaluators`); TS version retained only while the TS SDK's local-eval path exists | Determinism must be provable in one canonical implementation. Two implementations of a metric is two bugs. |
| `packages/sdk/` | **Promoted to `sdks/ts/`**, kept as a first-class client | Provider-independent TS instrumentation is a product requirement, not a prototype. |
| `apps/web/` | **Rewritten onto Tailwind + shadcn/ui**, structure preserved where sane | Mandated styling stack. |
| `db/migrations/0001_init.sql` | **Superseded by Alembic**; kept as an acceptance test of the new schema's information content | The SQL was verified against a live database; the Alembic migration must produce an equivalent-or-better schema and that equivalence is testable. |
| `docker-compose.yml`, `docker/*.Dockerfile` | Rewritten for the Python API | Compose is the self-host contract. |

Timeline and exit criteria for that transition are in [ROADMAP.md](ROADMAP.md):
the Python service starts at v0.2.0, parity for tracing is a v0.4.0 criterion,
the dashboard moves to the Python API at v0.4.0, and the TypeScript API and
evaluators are retired once the v0.7.0 gate criteria pass.

---

## 5. Backend module boundaries

### 5.1 Layers

```
api/          FastAPI routers, Pydantic schemas, dependencies, middleware
  │  (may import services and read-models; may NOT contain business rules)
services/     Use cases, transaction boundaries, authorization checks
  │  (may import domain, repositories, other modules' public services)
domain/       Entities, value objects, pure rules (deterministic, no IO)
repositories/ SQLAlchemy queries; the only layer that speaks SQL
adapters/     IO edges: LLM providers, webhooks, OTel, clock, id generator
```

A "module" is a directory with `api.py` (public surface), `service.py`,
`repository.py`, `models.py` (SQLAlchemy), `schemas.py` (Pydantic) and `rules.py`
(pure logic). Cross-module imports go through `module/api.py` only.

### 5.2 Module map and dependency direction

| Module | Depends on | Publishes (public surface) | Future service? |
| --- | --- | --- | --- |
| `core` | — | ids, errors, clock, config, result types | stays a library |
| `db` | core | session factory, base, types, cursor pagination | stays a library |
| `tenancy` | core, db, audit | `authenticate_key()`, `resolve_principal()`, member CRUD | yes — later, as an auth boundary |
| `projects` | core, db, tenancy, audit | project/environment resolution, retention policy | no |
| `telemetry` | core, db, projects, registry | `ingest_batch()`, `list_traces()`, `get_trace()`, `add_scores()` | **yes — highest-volume seam** |
| `registry` | core, db | `resolve_model()`, `price_for()`, provider config | no |
| `metrics` | core, db, telemetry(read models) | `summary()`, `timeseries()`, `model_breakdown()` | yes — read-heavy |
| `prompts` | core, db, audit | version CRUD, alias resolution, config sets | no |
| `evaluation` | core, db, prompts, registry, providers, jobs | dataset/version CRUD, `start_run()`, result queries | **yes — compute seam** |
| `regression` | core, db, evaluation(read models) | `evaluate_gate()`, `store_baseline()` | yes |
| `diagnosis` | core, db, metrics, telemetry, evaluation | `diagnose()`, finding queries | yes |
| `alerting` | core, db, metrics, jobs | rule CRUD, `evaluate_rules()`, webhook delivery — **designed, unscheduled (post-1.0, ADR-0029)**; the boundary is kept so the module has a home when it lands | yes |
| `audit` | core, db | `record()`, `list()` | no |
| `jobs` | core, db | `enqueue()`, `claim()`, `complete()`, handler registry | yes — becomes the queue service |
| `providers` | core | `LLMProvider` port + adapters | yes |
| `observability` | core | OTel, logging, correlation | no |
| `api` | everything above | FastAPI app | splits first |

### 5.3 Enforcement

Boundaries are enforced, not documented (PP-1…PP-10 pattern applied to code):

1. **`import-linter`** contracts in CI: `api` must not be imported by lower
   layers; `core` and `db` must not import any feature module; feature modules
   must not import `api`; two feature modules may only import each other's
   public surface.
2. **`__all__` in every `api.py`** — the public surface is explicit and greppable.
3. **Schema ownership** — a table belongs to exactly one module; another module
   reads it through a read-model, not by importing its `models.py`.
4. **No cross-module transactions** — a use case owns its transaction. If two
   modules must commit together, that is one use case in one module.
5. **Import-direction test** — a pytest that imports each module in isolation
   catches accidental cycles early.

### 5.4 Extraction seams

A module is extractable when it has (a) a protocol-shaped public surface,
(b) no shared transaction with callers, (c) events published through the `jobs`
table, and (d) no direct ORM relationships into other modules' tables except by
id. `telemetry`, `evaluation`, `diagnosis`, `alerting` and `providers` all meet
this by design. Extraction steps for any of them are identical: replace the
in-process call with an HTTP/RPC client against the same public surface, move
the module's tables to their own database, and keep the same contract tests
pointed at the new endpoint.

---

## 6. Frontend architecture

### 6.1 Rendering model

| Concern | Choice | Why |
| --- | --- | --- |
| Reads (lists, trace detail, dashboards) | **Server Components** fetching the API server-side | No API keys in the browser; faster first paint; secrets stay on the server |
| Mutations (bookmark, annotate, trigger run) | **Route Handlers as a thin BFF** (`app/api/…/route.ts`) forwarding to the API with the server-held credential and the user's session | One place for CSRF and auth; the browser never holds an API key |
| Highly interactive surfaces (waterfall zoom, filters, diff scrub) | Client Components + TanStack Query | Streaming/server rendering is the wrong tool for 60 fps interactions |
| Auth | httpOnly session cookie set by the BFF; the browser holds no token in JS | XSS cannot exfiltrate a session |

The dashboard is a **pure client of the public API**. It has no privileged
endpoint and no direct database access. This is what makes a third-party UI
possible later, and it keeps the API honest.

### 6.2 Structure and conventions

- Route groups: `(auth)` for login/reset, `(dashboard)` for the app shell.
  Feature folders mirror backend modules: `traces/`, `evaluations/`, `datasets/`,
  `experiments/`, `alerts/`, `diagnoses/`, `settings/`.
- `shadcn/ui` primitives live in `components/ui/` — vendored source, not a
  dependency, so tokens and behaviour are ours to change. Product components
  compose them and never restyle them inline.
- Design tokens in `styles/tailwind.css` as CSS variables, consumed by
  `tailwind.config.ts`. Status colours (ok / error / unset / inconclusive) are
  tokens, not literals, so "unknown" is visually consistent everywhere (PP-10).
- API access is a **generated typed client** from the OpenAPI schema
  (`openapi-typescript` + a thin fetch wrapper). No hand-written interfaces.
- Every route has `loading.tsx` and `error.tsx`. A failed fetch degrades to an
  explicit error state, never an empty table that looks like "no data".
- Accessibility: WCAG 2.2 AA; tables have captions and scope headers; the
  waterfall is keyboard-navigable; focus states come from tokens.

### 6.3 Frontend performance budget

Server-rendered trace list < 1 s TTFB on a 1M-span project; client waterfall
mount < 100 ms for ≤ 500 spans; route JS ≤ 180 KB gzipped. Budgets are asserted
in CI by a Lighthouse check on three routes.

---

## 7. Python SDK architecture

The SDK is the product's most latency-sensitive code: it runs inside the user's
request path and must be boring.

```python
# sdks/python/src/tracelab/__init__.py  (public surface, illustrative)
from tracelab.client import Tracelab      # explicit client
from tracelab.decorators import trace, span, generation   # ergonomic path
from tracelab.exports import HttpExporter, ConsoleExporter, NoopExporter
from tracelab.testing import InMemoryExporter             # assert in user tests
```

### 7.1 Design rules

| Rule | Implementation | Why |
| --- | --- | --- |
| Never throw into user code | Every public entrypoint wraps its body; the last line of defence logs once and returns | Instrumentation must never break the app it observes |
| Never block request path | `queue.Queue` + background thread; `flush()` forces a drain; the async path uses an `asyncio.Queue` + task | Cost of observability must be measurable and small |
| Context propagation without globals | `contextvars.ContextVar` holding the active span, copied into threads/tasks like OTel does | Works under asyncio, threads and sync frameworks |
| Redaction before serialisation | `redact()` in `core`, applied at the exporter boundary | A secret must never exist in a buffer, a log or a retry queue |
| Bounded memory | Ring buffer with configurable cap; overflow drops oldest with an explicit `dropped_spans` counter reported to the API | Losing data is acceptable; OOM-ing the host is not |
| Backpressure is explicit | API 429 → exponential backoff with jitter, honour `Retry-After`; after N failures, degrade to sampling and emit one warning | Silent data loss is a lie by omission |
| Deterministic ids | `trc_`/`spn_` prefixed ULIDs generated client-side | Idempotent retries; the client can retry a batch safely |
| Fail-open configuration | A misconfigured endpoint disables export with a single warning; it never raises on import | Import-time crashes are the worst failure mode |

### 7.2 Span lifecycle

`trace()` / `span()` / `generation()` are context managers and decorators
returning the same object. On entry: generate id, capture start, push context,
start timer. On exit: set end, status (`ok`/`error`), duration, pop context,
attach to parent, hand to the exporter. On exception: status `error`, record
`error.type`, `error.message`, and an **opt-in** truncated stack, then re-raise
unchanged.

### 7.3 OTel relationship (ADR-0013)

The SDK can *emit* OTel spans (so users get their existing tracing backend for
free) and the API can *ingest* OTLP JSON. TraceLab's own semantic conventions
are a superset of the GenAI conventions; mapping is documented and tested with
fixtures, because attribute-name drift is the most likely integration break.

---

## 8. Ingestion and processing lifecycle

```
SDK buffer ──POST /v1/ingest/traces──▶  middleware
                                         │ 1. correlation id (accept or mint)
                                         │ 2. authn: bearer key → (org, project, scopes)
                                         │ 3. rate limit (Redis if configured, else in-proc)
                                         │ 4. body limit + content-type check
                                         ▼
                                    Pydantic validation (batch envelope, per-item)
                                         │ 5. per-item errors collected, never abort the batch
                                         ▼
                                    telemetry.ingest_batch()  ── one transaction ──
                                         │ 6. resolve project/environment, assert key scope
                                         │ 7. upsert trace; upsert spans by id; upsert model calls
                                         │ 8. derive: duration, status, tokens, cost via price book
                                         │    (unknown model → cost NULL, never 0)
                                         │ 9. insert events; write scores if present
                                         │10. enqueue `rollup_project` job (deduped by bucket)
                                         ▼
                                    202 Accepted {accepted, rejected[], dropped[]}
```

**Idempotency.** Trace and span ids are client-generated. Re-ingesting the same
id with identical content is a no-op (`ON CONFLICT DO NOTHING` on immutables).
Re-ingesting with conflicting content returns `409 identity_conflict` for that
item only — the batch still succeeds for the rest. Rationale: retries after a
timeout are normal; silent overwrites are data corruption.

**Partial success is the contract.** A batch of 500 spans with 3 invalid items
returns `202` with `accepted: 497, rejected: [...]`. The SDK logs the rejects
once. Refusing the whole batch would make one bad span poison a request.

**Backpressure.** 429 with `Retry-After`; the SDK backs off. Payload caps:
≤ 2 MB body, ≤ 500 traces or 2 000 spans per request, ≤ 64 span depth, ≤ 256 KB
per attribute blob, truncated with an explicit marker.

**Deferred processing.** Rollups, cost re-computation after a price-book update,
and anomaly detection are queued, never done inline. Ingestion latency budget
(p95 ≤ 150 ms) is protected.

---

## 9. Evaluation execution lifecycle

```
POST /v1/eval/runs ──▶ validate (dataset_version, target, evaluators all immutable)
                        │ snapshot config → config_hash
                        │ dedupe: same (dataset_version, config_hash) + completed ⇒ return existing
                        ▼
                   evaluation_runs row (status=queued)  + jobs row (`evaluation_run`)
                        ▼
   worker claim (SKIP LOCKED) ─▶ status=running, emit OTel span `eval.run`
                        │
                        ├─ load dataset items in pages (default 100)
                        ├─ for each item (bounded concurrency, default 8):
                        │    ├─ obtain output:
                        │    │    · replay recorded output, or
                        │    │    · call target prompt version via LLMProvider, or
                        │    │    · call a user-supplied callable (CLI/offline mode)
                        │    ├─ run deterministic evaluators (pure, no network)
                        │    ├─ run judge evaluators (bounded, retried, recorded model+params)
                        │    ├─ persist evaluation_results + scores incrementally
                        │    └─ checkpoint run progress (completed_cases)
                        ├─ aggregate: mean, pass-rate, per-evaluator mean, cost, latency
                        ├─ compare to baseline → gate verdict (regression.evaluate_gate)
                        ├─ status=completed, summary + gate stored
                        └─ enqueue notifications (webhook, email later)
```

**State machine:** `queued → running → completed | failed | cancelled`. Terminal
states are final. `failed` records `error.code` + `error.detail` and keeps
partial results; a `retry` creates a **new run** linked via `retried_from_id`
rather than mutating history (reproducibility, PP-4).

**Determinism.** Deterministic evaluators are pure functions with no clock, no
network and no randomness; a test asserts exactly that by running them with
network disabled. Judge calls record provider, model, temperature, seed (when
supported), prompt version and a hash of the rendered prompt, so a judge score
can be audited and replayed.

**Cost and failure isolation.** A judge provider outage fails *judge* evaluators
only; results already persisted remain valid, the run completes as
`completed_with_errors` (a status distinct from `failed`) and the summary states
coverage per evaluator. Inventing a score for a failed call is forbidden (PP-10).

**Cancellation.** Cooperative: the worker checks a cancellation flag between
items; already-persisted results are kept; status becomes `cancelled`.

---

## 10. Regression detection architecture

```
  evaluation_run ──▶ gate evaluator ──▶ verdict
        ▲                 │
        │                 ├─ 1. sample guard: n < min_samples ⇒ INCONCLUSIVE (never "pass")
        │                 ├─ 2. hard budgets: latency / cost ceilings (deterministic)
        │                 ├─ 3. drift per evaluator: |Δmean| > tolerance, direction-aware
        │                 ├─ 4. pass-rate delta with Wilson lower bound (planned, spec Q5)
        │                 └─ 5. flaky detection: variance across N recent runs of same config
        │
   baseline (immutable run or explicit snapshot)
```

**Verdict space is three-valued:** `pass`, `regression`, `inconclusive`. A gate
that cannot decide says so and names the missing evidence (minimum sample,
required evaluators). CI exit codes: `0` pass, `1` regression, `2` inconclusive
(configured in the workflow as warn or block). This is the single most
opinionated choice in the product: **false green is worse than a loud "I don't
know"** (ADR-0012).

**Baselines** are immutable references to a completed run, or an explicit
snapshot of (dataset_version, config_hash, means). A baseline never "floats" to
the latest run implicitly — that is how quality drifts silently.

**Report schema** is versioned (`report_version: 1`) and is the contract the
CLI, the dashboard and the PR comment all consume. One schema, three renderers.

---

## 11. Diagnosis engine architecture

The diagnosis engine is a **pipeline of deterministic analyzers** with an
optional, strictly-gated narration layer.

```
inputs: window (project, time range) | failing run | incident | single trace
   │
   ├─ Analyzer: latency_decomposition     (span tree + durations)
   ├─ Analyzer: cost_attribution          (model calls × price book)
   ├─ Analyzer: error_clustering          (error.type/message normalisation)
   ├─ Analyzer: retrieval_miss            (empty/low-score retrievals before answers)
   ├─ Analyzer: prompt_version_delta      (metric shift across prompt versions)
   ├─ Analyzer: model_version_delta       (provider/model change correlation)
   ├─ Analyzer: eval_score_delta          (per-evaluator change vs baseline)
   └─ Analyzer: span_shape_drift          (structure change: new fan-out, missing tool)
   │
   ▼  Finding{ analyzer, hypothesis, confidence, evidence: [EvidenceRef], sample_size }
   ▼  Ranking (confidence × impact × recency) ──▶ inconclusive when sample < floor
   ▼  Optional narration (LLMProvider) ──▶ VALIDATION GATE ──▶ narrative | discarded
```

Each analyzer is a pure function over fetched read-models, independently
testable, with a fixture proving it fires on a seeded cause and stays silent on
the control. `evidence` entries are typed references (`{kind:"span", id:"spn_…",
field:"duration_ms"}`) that **must resolve at API read time**; an unresolvable
reference invalidates the finding (ADR-0014).

The narration gate is the load-bearing safety feature: the model receives only
the ranked findings and their evidence, must cite evidence ids, and its output is
rejected wholesale if it cites anything unknown or states a number that differs
from the deterministic computation. `diagnoses.ai_narrative` is `NULL` in that
case; deterministic findings render alone. The AI can never be the only source of
a claim (PP-5).

---

## 12. Background job architecture

### 12.1 Why Postgres is the queue (ADR-0006)

`SELECT … FOR UPDATE SKIP LOCKED` gives transactional enqueue, at-least-once
delivery, and zero extra infrastructure — and it means a job and the row that
justified it commit atomically. Redis is *optional* and never holds the only
copy of anything.

### 12.2 Job table contract

`jobs(id, kind, payload jsonb, status, priority, run_at, attempts, max_attempts,
locked_by, locked_until, last_error, org_id, dedupe_key, created_at,
finished_at)`; index on `(status, run_at, priority)` partial where claimable, and
a unique index on `(kind, dedupe_key)` where `dedupe_key IS NOT NULL` for
coalescing.

### 12.3 Worker loop

claim → execute → complete/fail, with: visibility timeout (`locked_until`, 5 min
default, extended by heartbeat for long runs); exponential backoff with jitter;
`max_attempts` (default 5) then `dead_letter`; graceful shutdown (finish current,
release claim, no partial commits); per-kind concurrency limits so a 10 000-case
evaluation cannot starve retention.

### 12.4 Job kinds

| Kind | Trigger | Idempotent by |
| --- | --- | --- |
| `evaluation_run` | API call / CLI | run id + status guard |
| `rollup_project` | ingest (coalesced per project+bucket) | `(project_id, bucket_start)` unique upsert |
| `retention_sweep` | scheduler (daily) | date-scoped, batched delete |
| `alert_evaluate` | scheduler (per rule interval) | `(rule_id, window_start)` — **reserved, post-1.0 (ADR-0029)** |
| `webhook_deliver` | alert/diagnosis events | delivery id + attempt count — **reserved, post-1.0 (ADR-0029)** |
| `diagnosis_run` | API / incident open | `(project_id, window, engine_version)` |
| `price_book_recompute` | admin action | `(project_id, price_book_version)` |
| `calibration_run` | CI / admin | corpus version + evaluator version |
| `export_dump` | admin | request id |

### 12.5 Failure semantics

At-least-once means **handlers must be idempotent**; this is a review checklist
item, not a hope. Handlers declare `max_attempts` and whether they are
retry-safe. A `dead_letter` job is visible in the dashboard and auditable — a
silently dropped job is a silent metric hole.

### 12.6 Scheduler

A single-leader scheduler (advisory lock `pg_try_advisory_lock`) enqueues
time-based work. In multi-replica deployments only one instance holds the lock;
if it dies, another takes over within one interval. It never executes work
itself.

---

## 13. Database architecture

Full detail in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md). Principles:

1. **Normalised for writes, materialised for reads.** Raw events are normalised;
   dashboard numbers come from `metrics` rollups, never from ad-hoc scans of
   `spans`.
2. **`timestamptz` everywhere**, never `timestamp`. Storage in UTC, display in
   the viewer's zone with an explicit label (NFR-I18N-02).
3. **`text` + `CHECK` instead of native enums** — migrations stay simple and
   reversible (ADR-0005).
4. **`numeric` for money and scores**: `cost_usd numeric(16,10)`,
   score `numeric(6,5)` with `CHECK (value >= 0 AND value <= 1)`. Floating point
   never touches a billable number.
5. **`jsonb` only for genuinely open payloads** (attributes, metadata, request
   params) with size caps enforced in the API layer.
6. **Every tenant-scoped table carries `org_id`** (denormalised from project
   where needed) so isolation checks and retention are single-column operations.
7. **Alembic is the only schema authority** (ADR-0023); migrations are
   forward-only with tested downgrades for one release.
8. **A table exists only once a release queries it** (ADR-0028). The 43 tables in
   `DATABASE_SCHEMA.md` are the design target delivered across v0.2.0–v0.8.0, plus
   three (`alerts`, `alert_events`, `incidents`) after 1.0 (ADR-0029).

---

## 14. API architecture

Full contracts in [API_DESIGN.md](API_DESIGN.md). Principles:

- Path-versioned (`/v1/…`); breaking changes require a new major path.
- The OpenAPI document is generated from Pydantic models and is the source of
  truth for the TS client, the SDKs and the tests.
- Uniform error envelope `{error, code, message, request_id, issues[]}` with the
  stable code taxonomy from spec Appendix A.2.
- Cursor pagination (`?cursor=…&limit=…`), never offset for time-series.
- Idempotency: client-generated ids for telemetry; `Idempotency-Key` header for
  money-ish or expensive mutations (runs, exports).
- Every mutating endpoint writes exactly one audit record in the same
  transaction.

---

## 15. Authentication and authorization

Full model in [SECURITY_MODEL.md](SECURITY_MODEL.md). Summary:

| Principal | Credential | Used by | Lifetime |
| --- | --- | --- | --- |
| API client | Bearer API key `tl_<env>_<id>_<secret>`, stored as SHA-256 hash with a searchable prefix | SDKs, CLI, CI | long, revocable, `last_used_at` |
| User | httpOnly session cookie (opaque token, hashed at rest) | Dashboard | 12 h idle / 30 d absolute |
| CI gate | API key scoped to `gate:read`, `run:create` | GitHub Actions | short, per-repo |
| Service (worker) | No credential; in-process call or DB role | Internal | n/a |

Authorization is **role × scope × tenancy**, checked in the service layer (not in
routers) so every path — HTTP, job, CLI — is covered by the same rule. Five
roles: `owner`, `admin`, `member`, `viewer`, `service`. Cross-tenant access is
denied by construction: every repository method takes `org_id` from the resolved
principal, never from the request body.

---

## 16. Secrets management

Full detail in [SECURITY_MODEL.md](SECURITY_MODEL.md) §6. Principles:

1. **Nothing secret in the database.** Provider API keys, webhook signing
   secrets and SMTP credentials are read from the environment at boot.
   `provider_configs` stores a `secret_ref` name, never a value.
2. **Nothing secret in the repo.** `.env` is git-ignored; `.env.example` holds
   names and placeholders only. CI uses GitHub-hosted secrets; a `gitleaks` job
   fails the build on any credential-shaped string.
3. **TraceLab never stores raw secrets it observes.** `redact()` runs in the
   SDK before transmission, and the API re-applies the same policy on ingest
   (`TRACELAB_SERVER_REDACTION`, on by default), because the API is reachable
   without the SDK and a third-party exporter may not redact at all. The two
   passes share one implementation per language (`shared/tracelab_core`,
   `packages/core`) and one corpus. A raw `POST /v1/ingest` carrying a card
   number, a bearer token or a `password` attribute is stored as `[REDACTED]`;
   `backend/tests/integration/test_hardening.py` asserts it. Turning the second
   pass off is possible and documented in [SECURITY_MODEL.md](SECURITY_MODEL.md) §6.2.
4. **Rotation is a documented, tested procedure** (API keys: create → deploy →
   revoke; provider keys: restart with new env; session secret: dual-verify
   window).

---

## 17. Data retention and deletion

| Data | Default retention | Mechanism |
| --- | --- | --- |
| Traces, spans, events, model calls | 30 days (per project, configurable) | `retention_sweep` job: batched deletes (10k rows/statement) keyed by `timestamp`, `ON DELETE CASCADE` for children |
| Scores | follows its trace | cascade |
| Evaluation runs and results | 400 days | never deleted by default; explicit delete requires `admin` + audit |
| Datasets and versions | indefinite (immutable) | deletion blocked while referenced by a retained run (`dataset_version_referenced`) |
| Audit logs | 400 days (or permanent in self-host with a flag) | append-only; no UPDATE/DELETE grants to the app role |
| Metrics rollups | 400 days hourly, 3 years daily | partitioned-by-year child table, drop-partition cleanup |

Deletion is **real deletion** for telemetry (the promise is privacy, not
archive), except where a legal/audit hold exists. A deleted subject leaves an
`audit_logs` tombstone recording *that* something was deleted, never its content.
Erasure requests are executed by project or by `user_ref` and are audited.

---

## 18. Observability architecture

TraceLab observes itself with the same primitives it sells (ADR-0015).

| Concern | Implementation |
| --- | --- |
| Distributed traces | OTel SDK in API and worker; `traceparent` accepted from clients and propagated to jobs (job payload carries the parent context) |
| Span hierarchy | `http.request` → `service.call` → `db.query` / `provider.request`; child-of relationships explicit, never relying on timestamps |
| Correlation IDs | `X-Request-Id` accepted or minted (ULID); present in every log line, error envelope and audit row |
| Structured logs | JSON only: `ts, level, logger, msg, request_id, trace_id, span_id, org_id, project_id, route, status, duration_ms, error{type,message,stack?}`. No `print`, no f-string log bodies |
| Error records | `error.type`, `error.message`, `error.code`, `error.fingerprint`; unhandled exceptions produce one ERROR log + one OTel exception event + a 500 envelope — no stack traces to clients |
| Metrics | `http_requests_total`, `http_request_duration_seconds`, `ingest_batch_size`, `jobs_processed_total`, `job_duration_seconds`, `evaluation_cases_total`, `gate_verdict_total{verdict}`, `retention_rows_deleted_total`, `provider_request_cost_usd` |
| Build/test/deployment telemetry | `POST /v1/deployments` records `commit_sha`, `version`, `environment`, `status`, `ci_run_url`; CI publishes test counts and durations; the dashboard correlates regressions with deployments |
| Export | OTLP (gRPC/HTTP) when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; no-op otherwise. Console exporter in dev |

**Self-observation rule:** if TraceLab is instrumented with TraceLab, the API must
never ingest its own spans into the same project it serves without a clear
`self` project id, or metrics become self-referential. Default: send to OTel
only, not to TraceLab.

---

## 19. Testing architecture

| Level | Scope | Tooling | Gate |
| --- | --- | --- | --- |
| Unit | Pure functions: redaction, ids, cost, statistics, evaluators, analyzers | pytest + hypothesis | 100% branch on `core`/evaluators; no IO allowed |
| Contract | Repository behaviour identical across in-memory and Postgres | pytest parameterised over two stores | **store parity** — the exact class of bug the v0.1 live test found |
| Integration | API + real Postgres in a service container, real migrations | pytest + `alembic upgrade head` | every endpoint, authz matrix, error taxonomy |
| Migration | `upgrade head` from empty, `downgrade` one step, `alembic check` for drift | pytest, dedicated CI job | single head, no autogen drift |
| Golden/determinism | Fixtures: same input ⇒ byte-identical report/scores; redaction corpus | pytest golden files | any diff fails the build |
| Frontend | Component + route rendering, generated client types | vitest + Testing Library | build must typecheck against OpenAPI |
| E2E | Login → project → trace → run → gate | Playwright against compose stack | smoke set on every PR, full set nightly |
| Performance | Ingest p95, trace-detail p95, 1M-span queries | Locust/k6 scripts, budgets in CI | budget breach fails |
| Security | Authz matrix, tenant isolation, secret scan, dependency audit, `bandit` | pytest + gitleaks + pip-audit + CodeQL | zero high findings |

**Test-evidence rule** (spec §7) applies to the codebase: an acceptance criterion
that cannot be automated must be marked manual *in the test file*, not omitted.

---

## 20. CI/CD architecture

```
push / PR ──▶ path filter ──┬─ backend-ci:  ruff · mypy --strict · pytest (unit+contract)
                            │               · alembic check · coverage ≥ 85%
                            ├─ integration: postgres:16 service · migrate · full API tests
                            ├─ frontend-ci: tsc · eslint · vitest · next build · lighthouse
                            ├─ sdk-ci:      python matrix 3.11–3.13 · ts matrix node 20/22
                            ├─ security:    codeql · gitleaks · pip-audit · npm audit
                            └─ docker:      build api+worker image · compose smoke test
                                     │
main ──▶ release-please/tag ──▶ GHCR image · PyPI (tracelab, tracelab-sdk) · npm
                                     │
                             deploy ──▶ Vercel (web) · API per operator
```

Rules: every job path-filtered (a docs-only PR runs no Python); branch protection
requires backend, integration, frontend and security on `main`; no job needs a
secret to validate a PR from a fork; migrations are a **pre-deploy** step, never
run by two instances concurrently (advisory lock in the migration entrypoint).

---

## 21. Deployment topology

### 21.1 Self-host (the contract)

```
docker compose up -d
  postgres:16 ── volume
  api        ── :8787  (migrations run on boot behind an advisory lock)
  worker     ── same image, no port
  web        ── :3000  (optional; can be replaced by the Vercel deploy)
  redis      ── optional profile, off by default
```

Sizing guidance (documented in `docs/self-hosting.md`): 2 vCPU / 4 GB handles
~50 spans/s with 30-day retention; the first thing to scale is the worker, then
Postgres, then ingestion replicas behind a proxy.

### 21.2 Hosted split (recommended for teams)

| Component | Host | Notes |
| --- | --- | --- |
| Dashboard | Vercel | Preview per PR, production on `main`; `TRACELAB_API_URL` per environment |
| API + worker | Any container host (Fly/Render/ECS/VM) | Stateless; scale workers independently |
| Postgres | Managed | PITR backups, connection pooling via PgBouncer/Supavisor **in session mode for migrations, transaction mode for the API** |
| Object storage | none in v1 | revisit trigger in §22 |

### 21.3 Air-gapped

Images are the only artifact. `docker save`/`load` plus `.env` — no runtime
network requirement beyond the LAN; provider adapters point at a local Ollama.
This is a v1.0 exit criterion, tested.

---

## 22. Extension seams and revisit triggers

| Candidate extraction | Trigger | Seam already in place |
| --- | --- | --- |
| Telemetry ingest service | ingest p95 > 150 ms at target load, or > 20 k spans/s | `telemetry.ingest_batch()` public surface |
| Evaluation compute service | runs starve other jobs, or > 4 worker replicas needed | `evaluation.start_run()` + jobs |
| Diagnosis service | analyzer suite exceeds worker memory or CPU budget | `diagnosis.diagnose()` |
| Separate queue (Redis/SQS) | > 200 jobs/s sustained | `jobs.enqueue()` |
| Object storage for payloads | > 20% of span bytes are large blobs | `attributes` reference shape |
| Read replica | dashboard queries competing with ingest | `metrics` read models |
| Row-level security | a compliance requirement names it | all tables carry `org_id` |

---

## 23. Architectural invariants (mechanically checkable)

1. No feature module imports `tracelab.api`.
2. `core` imports nothing from the project.
3. No `float` for money or scores; no `timestamp` without timezone.
4. Every tenant-scoped table has `org_id NOT NULL` and an index starting with it.
5. Every mutating endpoint writes one audit row in the same transaction.
6. Every job handler is idempotent and declares `max_attempts`.
7. Unknown values are `NULL`, and every read model distinguishes `null` from `0`.
8. No secret in the database, the repo, a log line, or an error response.
9. The OpenAPI document is generated, never hand-edited; the TS client is
   generated from it.
10. Every acceptance criterion in the spec maps to an automated test or an
    explicitly marked manual test.

A `pytest` module (`tests/architecture/test_invariants.py`) asserts 1–4 and 7
statically; 5–6 are enforced by review checklists plus targeted tests; 8 by
`gitleaks`; 9 by CI regeneration diff; 10 by the traceability table.

---

## 24. Trade-offs accepted

| Decision | We gain | We pay |
| --- | --- | --- |
| Modular monolith over services | Atomic transactions, one deploy, fast iteration, trivial debugging | No independent scaling until extracted; discipline required |
| Sync SQLAlchemy sessions | Simple, predictable, debuggable; no async ORM footguns | Threadpool-bound concurrency; revisit if ingest p95 suffers |
| Postgres queue | No extra infra; transactional enqueue | Polling latency (configurable LISTEN/NOTIFY); not for > 200 jobs/s |
| `text` + CHECK over enums | Reversible migrations | Slightly weaker DB-level typing |
| Generated TS client | Contract drift impossible | Codegen step in the build |
| Python primary, TS SDK secondary | One canonical evaluation implementation | Two SDKs to keep honest via golden fixtures |
| Server Components + BFF | No keys in the browser, fast first paint | Vercel-specific hosting for the dashboard |
| Three-valued gate verdicts | Honest uncertainty | More states for users to learn |

Each of these has an ADR with the alternatives that were rejected and the signal
that would reverse it.
