# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Documentation and live-database hardening merged after the `0.1.0` tag:
  `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `API_DESIGN.md`,
  `SECURITY_MODEL.md`, a rewritten `ROADMAP.md`, the first 24 ADRs and
  `docs/ARCHITECTURE_REVIEW.md`; an opt-in live PostgreSQL suite for the
  v0.1 TypeScript store; `PostgresStore.raw()`.

## [0.2.0] - 2026-12-27

Evaluation-first Python backend. A user can register an HTTP target, upload a
golden dataset, run it, and read ranked evidence-linked findings — while the API
states, everywhere, how much its evidence actually supports.

**Scope note:** this release inverts the order ROADMAP 2.0.0 planned (ingest and
the Python SDK first). Trace ingestion, the Python SDK, the trace read path and
the Tailwind dashboard port move to v0.3.0. Reasoning: ADR-0025. Three of the six
planned exit criteria are therefore **not met**, and ROADMAP.md says which.

### Added
- Python backend (`backend/`): FastAPI + SQLAlchemy 2.0 + Alembic, pinned in
  `pyproject.toml`, with `tracelab-api` and `python -m tracelab.cli`.
- Schema for 16 tables — organizations, workspaces, projects, api_keys,
  bootstrap_state, targets, target_probes, datasets, dataset_versions,
  dataset_items, runs, run_cases, run_scores, case_findings, audit_logs — with
  composite `(id, org_id)` tenancy foreign keys, append-only triggers on
  `audit_logs` and `dataset_items`, and the CHECK
  `(value IS NULL) = (unavailable_reason IS NOT NULL)` on `run_scores`.
- Metric catalog (version `1`): `status_ok`, `no_target_error`, `exact_match`,
  `contains`, `regex_match`, `json_valid`, `numeric_range`, `latency_budget`,
  `tool_call_present` (L1), `token_budget` (L1). Each declares the observability
  level it needs; a metric that cannot run returns `value: null` plus a reason.
- Target registry with `POST /v1/targets/{id}/probe`: level is **observed**, not
  declared, and a run's level is the minimum any case observed (ADR-0026).
- Credentials by environment-variable name only (`secretRef` must be
  `UPPER_SNAKE`); a named-but-unset secret fails loudly by name instead of
  sending an unauthenticated request.
- Immutable dataset versions with content-addressed `sha256:` hashes; reordering
  items does not create a new version.
- Inline run execution (ADR-0028): bounded concurrency, two phases so no database
  connection is held while calling a user's endpoint, cap of 500 cases per run.
- Run diagnosis: a pure, deterministic ranker producing up to three
  evidence-linked hypotheses per case; `inconclusive` with a reason when no rule
  fires; a passing case never produces a fault.
- `GET /v1/meta/capabilities` lists the features this release does **not**
  finish, so a client cannot claim TraceLab promised them.
- `python -m tracelab.cli bootstrap` prints one API key exactly once;
  `tracelab doctor` reports what is missing before first use.
- CI `backend` job: ruff, `ruff format --check`, `mypy --strict`, an Alembic
  up → down -1 → up round-trip against a real PostgreSQL 18 service, and pytest
  with an 85% coverage gate.
- ADR-0025 (evaluation before instrumentation), ADR-0026 (level = weakest
  observation), ADR-0027 (unavailable metrics carry reasons), ADR-0028 (inline
  runs before a worker).

### Fixed
- A graded score below 1.0 was treated as a failure, so a case that passed a
  threshold metric (for example 0.97 against a 2 s latency budget) was reported
  as failed.
- Error envelopes used the raw `x-request-id` header (or `-`) instead of the id
  the middleware generated, so a support ticket could not be joined to a log line.
- Unavailable metrics on a *passing* case were turned into a "likely fault",
  inventing a problem for a case that had none.
- The case read omitted the input and expectation it was judging, so a failure
  could not be evaluated without a second request.

### Security
- API keys are stored as SHA-256 digests with a searchable prefix; the plaintext
  is shown once and never logged, including by the bootstrap path.
- The API starts **closed** when `TRACELAB_BOOTSTRAP_API_KEY` is unset: it is
  ready, and it admits nobody, rather than accepting anonymous writes.

## [0.1.0] - 2026-12-27

First public alpha. The observe → evaluate → improve loop works end to end.

### Added
- `@tracelab/core`: domain types, zod wire schemas, prefix-stable ids, deep
  secret redaction, model price book with cache-token support, percentile and
  regression statistics.
- `@tracelab/sdk`: `trace()` / `span()` / `generation()` / `score()` with
  automatic nesting via `AsyncLocalStorage`; HTTP, console and in-memory
  exporters; bounded retry, re-queue on failure, and a never-throw contract.
- `@tracelab/evaluators`: `exact-match`, `contains`, `regex-match`,
  `json-schema`, `numeric-range`, `latency-budget`, `cost-budget`, plus a
  provider-agnostic LLM-as-judge and a concurrent eval runner.
- Regression gate (`assertNoRegression`, `formatRegressionReport`) that fails
  CI on pass-rate, mean-score or per-evaluator drift while ignoring improvements.
- `@tracelab/api`: ingest and score endpoints with bearer auth and constant-time
  key comparison, trace list/detail with cursor pagination, project statistics,
  eval-run storage. `MemoryStore` and `PostgresStore` implementations.
- `@tracelab/web`: dashboard with project overview, searchable trace list,
  span waterfall, score tables and eval-run history; falls back to a demo
  dataset when no API is reachable.
- PostgreSQL schema (`db/migrations/0001_init.sql`) with indices for
  project/time, session and score lookups.
- Tooling: npm workspaces, strict TypeScript project references, Biome, Vitest
  (136 tests), GitHub Actions CI on Node 20/22, CodeQL, tag-driven release
  workflow, Docker images and a Compose stack.

### Security
- Payloads are redacted in-process before export: secret-shaped keys are
  replaced wholesale, and credential-shaped substrings (provider keys, bearer
  tokens, JWTs, AWS key ids) are scrubbed from free-form text.
- Write endpoints require `TRACELAB_API_KEY`; the server logs a warning when it
  is unset and runs in open development mode.
- No credentials are stored in source; configuration is environment-only.

[Unreleased]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/releases/tag/v0.1.0
