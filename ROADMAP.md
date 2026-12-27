# Roadmap

**Status:** Accepted · **Version:** 2.1.0 · **Date:** 2026-12-27
**Amended:** v0.2.0 was delivered evaluation-first; see [ADR-0025](docs/adr/0025-evaluation-first-release-order.md) and the v0.2.0 section below.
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

## v0.2.0 — Evaluation-first Python backend ✅ *shipped*

**Theme:** the Python backend exists, and it does the part of the product the
v1.0.0 goal is actually judged on — evaluate a dataset against a real endpoint
and explain the failures with evidence.

> **Scope change, recorded honestly.** ROADMAP 2.0.0 planned this release as
> ingress + Python SDK + trace read path + Tailwind. During implementation the
> order was reversed: evaluation ships first, instrumentation moves to v0.3.0.
> The reasoning is in [ADR-0025](docs/adr/0025-evaluation-first-release-order.md);
> the consequences are the three unmet exit criteria below, marked unmet rather
> than redefined.

| Area | Delivered |
| --- | --- |
| Backend | FastAPI app, Pydantic contracts, generated `openapi.json` with a declared bearer scheme, unified error envelope, `x-request-id` correlation, structured JSON logs, `/healthz` `/readyz` `/version` `/v1/meta/capabilities` |
| Database | SQLAlchemy 2.0 models + Alembic baseline for **16 of the 40 tables**: tenancy, targets, datasets, runs, audit. Composite tenancy FKs, immutability triggers, `(value IS NULL) = (unavailable_reason IS NOT NULL)` |
| Targets | Registration, probe, credential-by-env-var-name only, error classification (timeout, transport, auth, rate limit, 4xx, 5xx, invalid JSON, empty, target error) and observability-level detection (L0/L1) |
| Datasets | Immutable versions, content-addressed `sha256:` hashes, dedupe on reorder, per-item split and metadata |
| Evaluation | 10 metrics with declared level requirements, per-case `pass`/`fail`/`error`/**`unknown`**, coverage, caveats, mean over measured cases only |
| Diagnosis | Ranked, evidence-linked findings from a pure function: deterministic, level-bounded, `inconclusive` with a reason when no rule fires |
| CLI | `python -m tracelab.cli bootstrap` (one key, shown once), `doctor` |
| Quality | 94 tests against a throwaway PostgreSQL and a real HTTP target; ruff, `ruff format`, `mypy --strict`; 91% coverage with an 85% CI gate; `scripts/check_migrations.py` proves up → down -1 → up |

**Exit criteria — met / not met**

| # | Criterion | Verdict |
| --- | --- | --- |
| 1 | UJ-01: install → first trace in the dashboard in ≤ 5 min | ❌ **Not met.** There is no trace ingest in this release and the dashboard still runs on the v0.1 TypeScript API. The evaluation analogue is met: `bootstrap` → target → dataset → run → ranked faults in five commands (see README). |
| 2 | Python ↔ TypeScript SDK parity fixture | ❌ **Not met.** There is no Python SDK yet; parity is meaningless before the SDK exists. Moved to v0.3.0. |
| 3 | Response shapes match `API_DESIGN.md`; `openapi.json` regenerates with no diff in CI | ⚠️ **Partly met.** The contract is generated, and a test asserts every route's auth requirement, but `/v1` deviates from `API_DESIGN.md` (evaluation resources precede ingest) and there is no committed-snapshot diff gate in CI yet. |
| 4 | Unknown cost/model renders as *unknown*; asserted in a UI test | ⚠️ **Partly met.** Unknown is never a zero or a pass — enforced in `MetricOutcome`, a DB CHECK, a test and the run caveats — but there is no UI change in this release, so the *UI* half is unmet. |
| 5 | Alembic `upgrade head` from empty and `downgrade -1` in CI; single head | ✅ **Met.** `scripts/check_migrations.py`, run in the `backend` CI job. |
| 6 | Coverage ≥ 85% on `core`, `telemetry`, `evaluation` | ✅ **Met for the equivalent modules.** `telemetry` and `evaluation` do not exist as packages yet; the new package (`core`, `catalog`, `runs`) is at 91% with `--cov-fail-under=85` in CI. |

**Not in this release:** trace ingestion, Python SDK, trace read path, dashboard
on the new API, worker, gates/alerts, multi-user auth, the remaining 24 tables.

---

## v0.3.0 — Instrumentation, then evaluation depth

**Theme:** the deferred half of v0.2.0 (ingestion + Python SDK + read path +
dashboard) lands, then evaluation grows the pieces that make it a gate.

**Absorbed from v0.2.0 (ADR-0025):** `POST /v1/ingest/{traces,events,scores}`,
the Python SDK with contextvars propagation and redaction, `GET /v1/traces` and
the metrics summary, Tailwind + shadcn/ui with generated TS client, and the
remaining 24 tables. The SDK's span payload must satisfy the metric catalog and
the level rules written in v0.2.0 (ADR-0026, ADR-0027) — that is the order of
authority.

**Already shipped in v0.2.0, no longer planned here:** immutable dataset
versions with content hashes, the deterministic evaluator suite, run lifecycle
rows and per-case results, per-evaluator coverage, evidence-linked diagnosis.

| Area | Delivered |
| --- | --- |
| Ingest | `POST /v1/ingest/{traces,events,scores}`, idempotent upsert, price-book costing, partial-success contract |
| SDK | Python SDK: `trace/span/generation/score`, contextvars propagation, batching, redaction, never-throw, `InMemoryExporter` |
| Read path | `GET /v1/traces`, `/{id}`, `/v1/metrics/summary` with coverage; dashboard on the new API |
| Datasets | Item diff between versions, trace→dataset promotion (versions and hashes shipped in v0.2.0) |
| Evaluators | LLM judge via `LLMProvider` (openai-compatible, Ollama), evaluator versions, calibration endpoint |
| Runs | Job queue + worker (ADR-0006, ADR-0028 exit route), incremental persistence, cancellation, retry-as-new-run |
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

| Step | Gate | State at v0.2.0 |
| --- | --- | --- |
| 1. Build Python API alongside the TS API in the same repo | — | ✅ done |
| 2. Prove parity: same fixtures through both, identical read models | v0.2.0 exit criteria 2–3 | ❌ not started (no Python SDK, no ingest) |
| 3. Point the dashboard at the Python API | v0.2.0 exit criterion 1 | ❌ blocked on step 2 |
| 4. Delete `apps/api/` and `packages/evaluators/` | v0.3.0 exit criteria met | not started |
| 5. Keep the TS SDK, rebuilt on `sdks/ts/` | parity fixture | n/a |

The ordering is not incidental: step 3 cannot happen before the Python API can
serve traces, which is the work v0.3.0 opens with. The dashboard therefore still
runs on the v0.1 API and is labelled as such.

The TS implementation is not thrown away: it is the acceptance test for the port,
and its published release stays available for anyone who pinned it.

---

## How work is scheduled

1. Requirement IDs from the spec (`PR-M<module>-<n>`) are the unit of scope; a
   milestone is "these IDs at these verification codes".
2. An ADR is required before any code that contradicts an accepted decision.
3. No milestone starts before the previous one's exit criteria are recorded in
   `CHANGELOG.md` — the criteria, not a date, are the gate.
