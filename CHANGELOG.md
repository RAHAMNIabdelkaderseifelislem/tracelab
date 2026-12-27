# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Technical architecture for the mandated stack: `ARCHITECTURE.md`,
  `DATABASE_SCHEMA.md` (40 tables with constraints, indexes and retention),
  `API_DESIGN.md`, `SECURITY_MODEL.md`, a rewritten `ROADMAP.md`, 24 ADRs in
  `docs/adr/`, and `docs/ARCHITECTURE_REVIEW.md` recording six conflicts found
  against the approved specification and eighteen open decisions.
  Documentation only — no application code.
- Opt-in live PostgreSQL suite (`npm run test:live`, 8 tests) that verifies
  `PostgresStore` against a real database: nested spans, project scoping,
  search/tag filters, cursor pagination, score range handling, eval-run
  persistence and aggregates. Skipped automatically when
  `TRACELAB_TEST_DATABASE_URL` is unset, so CI stays database-free.
- `PostgresStore.raw()` for schema checks, maintenance jobs and test cleanup.
  Deliberately outside the `Store` contract.

### Fixed
- `stats().spanCount` counted only spans carrying a `model`, so tool,
  retrieval and agent spans were dropped from the total and the PostgreSQL
  figure disagreed with the in-memory store. It now counts every span.
- `addScores` passed an explicit `NULL` for `created_at`, defeating the column
  default and violating `NOT NULL` when a score arrived without a timestamp.
  It now falls back to the current time.

### Planned
- Python SDK
- Server-side dataset and baseline storage
- Alerting webhooks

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

[Unreleased]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/releases/tag/v0.1.0
