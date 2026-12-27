# Roadmap

**Status:** Accepted · **Version:** 2.0.0 · **Date:** 2026-12-27
**Authoritative requirements:** [docs/PRODUCT_SPECIFICATION.md](docs/PRODUCT_SPECIFICATION.md) — this file is the delivery plan for it.
**Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md) · **Decisions:** [docs/adr/](docs/adr/README.md)

TraceLab ships when its exit criteria are met, not on a date. Slipping a date is
disappointing; shipping a regression gate that lies is fatal.

---

## v0.1.0 — Foundation alpha ✅ *shipped 2026-12-27*

**What exists:** a complete TypeScript implementation of the observe → evaluate →
gate loop: domain model and zod schemas, redaction, price book, deterministic
evaluators and LLM judge, eval runner, per-evaluator regression gate, Fastify
ingestion/query API with bearer auth, memory and PostgreSQL stores, a Next.js
dashboard on Vercel, CI + CodeQL + release workflow, Docker Compose, 137 tests
and 8 live-database tests.

**Why it matters now:** it is a working **oracle**. Its behaviour, fixtures and
bugs discovered (the `COUNT(model)` span-count divergence, the `created_at` NULL
default) are the specification the Python port must match.

**Status against the target stack:** ⚠️ **does not satisfy the mandated
architecture** (Python/FastAPI/SQLAlchemy/Alembic is required; the dashboard has
no Tailwind or shadcn/ui). ADR-0001 supersedes this implementation as the
production backend. It remains runnable and published as the reference prototype.

---

## v0.2.0 — Python core, schema, and a dashboard that matches the stack

**Theme:** the mandated architecture exists end to end, with parity proven rather
than asserted.

| Area | Delivered |
| --- | --- |
| Backend | FastAPI app skeleton, Pydantic contracts, OpenAPI generation, error envelope, correlation ids, structured JSON logs, `/healthz` `/readyz` `/version` |
| Database | SQLAlchemy 2.0 models + Alembic baseline for the full v1 schema (40 tables), naming conventions, composite tenancy FKs, immutability triggers |
| Ingestion | `POST /v1/ingest/traces`, `/events`, `/scores`; idempotent upsert; price-book costing; partial-success contract |
| SDK | Python SDK (`tracelab`): `trace/span/generation/score`, contextvars propagation, batching, redaction, never-throw, `InMemoryExporter` for testing |
| Read path | `GET /v1/traces`, `/{id}`, `/v1/metrics/summary` with `coverage` |
| Frontend | Tailwind + shadcn/ui foundation, generated TS client, server-component trace list and waterfall, explicit unknown/`degraded` states |
| Ops | Compose runs api + worker + postgres; migrations on boot behind an advisory lock; Vercel dashboard against the new API |
| Quality | Store-parity contract tests (memory vs Postgres), migration up/down tests, authz matrix, redaction corpus, `make test` green |

**Exit criteria**
1. UJ-01 (install → first trace visible in the dashboard) in ≤ 5 minutes on a clean machine, recorded.
2. Python ↔ TypeScript SDK parity fixture passes on a shared golden corpus.
3. Response shapes match `API_DESIGN.md`; `openapi.json` regenerates with no diff in CI.
4. Unknown cost/model renders as *unknown* everywhere — asserted in a UI test, not just an API test.
5. Alembic `upgrade head` from empty and `downgrade -1` both pass in CI; single head enforced.
6. Coverage ≥ 85% on `core`, `telemetry`, `evaluation`.

**Not in this release:** datasets, runs, gates, alerts, diagnosis, multi-user.

---

## v0.3.0 — Evaluation depth: datasets, runs, gates

**Theme:** the product's actual promise — reproducible evaluation and a CI gate.

| Area | Delivered |
| --- | --- |
| Datasets | Immutable versions with content hashes, item CRUD, diff between versions, trace→dataset promotion |
| Evaluators | Deterministic suite in Python, judge via `LLMProvider` (openai-compatible, Ollama), evaluator versions, calibration endpoint |
| Runs | `evaluation_runs` lifecycle in the worker, incremental result persistence, cancellation, retry-as-new-run, per-evaluator coverage |
| Gate | Three-valued verdict (pass / regression / inconclusive), baselines with frozen snapshots, versioned report schema, exit codes 0/1/2 |
| CLI | `tracelab gate run --report` for CI; offline baseline cache |
| Frontend | Run detail, per-case results, run-to-run diff, gate verdict panel |
| Docs | GitHub Actions example, `docs/evaluators.md` |

**Exit criteria**
1. A seeded regression (correctness drop on 20% of cases) is caught; the control run passes (`I`).
2. An undersized dataset returns `inconclusive` with the minimum sample named — never `pass` (`U`).
3. Re-running an identical config reproduces byte-identical scores for deterministic evaluators (`F`).
4. Judge calibration κ ≥ 0.60 on the reference corpus, published in the run output (`Q`).
5. CI gate blocks a PR in the example repo, then unblocks after the fix.

---

## v0.4.0 — Production operations: alerts, incidents, diagnosis v1, RBAC

**Theme:** a team can rely on it while they sleep.

| Area | Delivered |
| --- | --- |
| Alerting | Rules with `min_samples` and cooldown, evaluation job, fired/resolved/suppressed events, signed webhooks with retries |
| Incidents | Lifecycle + alert grouping |
| Diagnosis v1 | Deterministic analyzers (latency, cost, error clustering, retrieval miss, version delta), evidence refs, ranking, inconclusive paths |
| Multi-user | Org members, roles, project-scoped hashed API keys, audit log with append-only privileges |
| Ops | Retention policies + sweep job with dry-run, `/metrics`, self-observation |
| Frontend | Alert/incident views, diagnosis panel with clickable evidence, settings (members, keys, retention) |

**Exit criteria**
1. Alert fires once per window with ≥ 1 resolvable evidence ref; no egress without rules (`I`).
2. Every diagnosis finding resolves to a stored artifact; an unresolvable ref degrades the finding visibly (`U`).
3. Route × role matrix fully asserted; cross-project access denied on 100% of routes (`I`,`R`).
4. Every mutating endpoint writes exactly one audit row atomically (`I`).
5. Retention dry-run deletes exactly the expected rows and audits it (`I`).
6. Re-running a diagnosis over a fixed window yields identical findings and ordering (`F`).

---

## v0.5.0 — Diagnosis depth and optional AI narration

**Theme:** explain *why*, with the evidence standard intact.

- Analyzer suite extended (span-shape drift, dataset drift, deployment correlation).
- Optional narration via `LLMProvider` behind the validation gate; `aiNarrative`
  stored only if validated; discarded output leaves deterministic findings alone.
- Prompt/config versioning UI and trace attribution; experiment matrix.
- Flaky detection across repeated runs of the same config.

**Exit criteria:** each analyzer finds the injected cause and stays silent on the
control fixture; fabricated evidence is rejected (`I`); narration disabled yields
byte-identical numeric output to narration enabled (`F`).

---

## v0.9.0 — Release candidate: stability freeze

No new features. Performance work, accessibility remediation, documentation,
upgrade paths, and the security review.

**Exit criteria:** all `M`/`D` verification items executed with recorded results;
trace detail p95 ≤ 2 s on a seeded 1M-span database; axe clean on core flows;
air-gapped install completes the full loop; zero open critical/high findings;
upgrade from v0.4/v0.5 exercised against a real backup.

---

## v1.0.0 — Stable

No new functionality. The release is a promise.

**Exit criteria:** API, wire format, report schema and CLI verbs frozen
(path-versioned, ≥ 90-day deprecation policy); `tracelab` on PyPI and
`@tracelab/sdk` on npm with provenance; security review complete; operator
runbook (`docs/runbook.md`); sustained 10M spans/day for 24 h with retention
running and no data loss; migration guide from every 0.x.

**After 1.0 (not commitments):** statistical significance module, hosted offering,
SAML/SCIM, live tail, mobile glance view, plugin sandbox for third-party evaluators.

---

## The stack transition (explicit, dated, reversible)

| Step | Gate | Reversible? |
| --- | --- | --- |
| 1. Build Python API alongside the TS API in the same repo | — | yes |
| 2. Prove parity: same fixtures through both, identical read models | v0.2.0 exit criteria 2–3 | yes |
| 3. Point the dashboard at the Python API | v0.2.0 exit criterion 1 | yes (env var) |
| 4. Delete `apps/api/` and `packages/evaluators/` | v0.3.0 exit criteria met | via git history |
| 5. Keep the TS SDK, rebuilt on `sdks/ts/` | parity fixture | n/a |

The TS implementation is not thrown away: it is the acceptance test for the port,
and its published release stays available for anyone who pinned it.

---

## How work is scheduled

1. Requirement IDs from the spec (`PR-M<module>-<n>`) are the unit of scope; a
   milestone is "these IDs at these verification codes".
2. An ADR is required before any code that contradicts an accepted decision.
3. No milestone starts before the previous one's exit criteria are recorded in
   `CHANGELOG.md` — the criteria, not a date, are the gate.
