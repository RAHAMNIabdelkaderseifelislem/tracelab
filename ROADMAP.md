# Roadmap to v1.0.0

TraceLab follows semantic versioning. `1.0.0` means: the observation →
evaluation → regression loop is complete, the public API is stable, and a team
can run it in production without reading the source.

This file is the short public summary. The authoritative requirements baseline —
module specifications, acceptance criteria, verification methods and milestone
exit criteria — is [docs/PRODUCT_SPECIFICATION.md](./docs/PRODUCT_SPECIFICATION.md).

## v0.1.0 — foundation (current)

- [x] Domain model, zod wire schemas, redaction, pricing, statistics
- [x] TypeScript SDK: traces, nested spans, generations, scores, exporters
- [x] Deterministic evaluators + LLM-as-judge + eval runner
- [x] Regression gate with per-evaluator drift detection
- [x] Ingestion/query API with bearer auth and pagination
- [x] PostgreSQL schema and store
- [x] Dashboard: overview, trace waterfall, eval history
- [x] CI (lint, typecheck, test on Node 20/22), CodeQL, release workflow
- [x] Docker Compose self-hosting

## v0.2.0 — evaluation depth

- [ ] Python SDK (`tracelab` on PyPI) with the same wire format
- [ ] Datasets API: versioned datasets, not just in-code arrays
- [ ] Run-to-run diff view in the dashboard
- [ ] Baselines stored server-side, so CI can gate without local files
- [ ] Retrieval evaluators: context precision/recall, answer groundedness

## v0.3.0 — production operations

- [ ] Session and user views (cost and quality per end user)
- [ ] Alert rules: error-rate, cost and quality-threshold webhooks
- [ ] Sampling controls to cap ingest volume and spend
- [ ] OpenTelemetry bridge (export GenAI semantic conventions)
- [ ] Retention policy job and `tracelab prune` CLI

## v0.4.0 — collaboration

- [ ] Human annotation queues for scores
- [ ] Prompt/version comparison matrix
- [ ] Multi-tenant projects with API keys per project and basic RBAC
- [ ] Playground: replay a trace against a different model

## v1.0.0 — stable

- [ ] Frozen public API with deprecation policy and migration guides
- [ ] Published packages on npm (and PyPI for the Python SDK)
- [ ] Performance budget documented and enforced (ingest p99, query p95)
- [ ] Security review: authz model, redaction corpus, dependency policy
- [ ] Operator documentation: backup/restore, upgrade path, scaling notes
- [ ] Adapters: Vercel AI SDK, LangChain, OpenAI/Anthropic clients

## Explicitly out of scope

- Being a prompt IDE
- Training or fine-tuning models
- Acting as a gateway/proxy that holds your provider keys
