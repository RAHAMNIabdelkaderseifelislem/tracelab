# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Retrieval context precision and recall helpers, plus a citation-aware groundedness judge preset.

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
