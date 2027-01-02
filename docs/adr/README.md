# Architecture decision records

One file per decision. Accepted records are binding: code that contradicts one is
a bug, or the record must be superseded by a new ADR (never by editing history).

| Format | Rule |
| --- | --- |
| Title | `ADR-NNNN: <decision in the imperative>` |
| Status | `Proposed` -> `Accepted` -> (`Superseded by ADR-NNNN` / `Deprecated`) |
| Required sections | Context - Decision - Consequences - Alternatives - Revisit trigger |
| Numbering | Never reused, never renumbered. Gaps are acceptable; rewrites are not. |

## Index

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-python-backend-supersedes-typescript.md) | Python/FastAPI backend supersedes the TypeScript prototype | Superseded by ADR-0033 |
| [0002](0002-modular-monolith.md) | Modular monolith with enforced module boundaries | Accepted |
| [0003](0003-monorepo-layout.md) | One repository, four workspaces, contract at the language boundary | Accepted |
| [0004](0004-sync-sqlalchemy.md) | Synchronous SQLAlchemy 2.0 sessions with psycopg 3 | Accepted |
| [0005](0005-text-check-over-enums.md) | `text` + `CHECK` instead of native PostgreSQL enums | Accepted |
| [0006](0006-postgres-job-queue.md) | PostgreSQL as the durable job queue; Redis optional | Accepted |
| [0007](0007-prefixed-ulid-ids.md) | Prefixed ULID text ids, client-generated for ingest | Accepted |
| [0008](0008-pydantic-openapi-contract.md) | Pydantic v2 is the contract; OpenAPI is generated | Accepted |
| [0009](0009-opaque-session-cookies.md) | Opaque session cookies over JWTs | Accepted |
| [0010](0010-api-key-hashing.md) | SHA-256 API key hashing with a searchable prefix | Accepted |
| [0011](0011-composite-tenancy-fks.md) | Composite tenancy foreign keys for isolation | Accepted |
| [0012](0012-three-valued-gate-verdict.md) | Three-valued gate verdicts | Accepted |
| [0013](0013-opentelemetry-compatibility.md) | OTel-compatible instrumentation; ingest first, export later | Accepted |
| [0014](0014-evidence-first-diagnosis.md) | Evidence references are schema-first; AI narration is gated | Accepted |
| [0015](0015-self-observability.md) | TraceLab observes itself with OTel, not its own ingest | Accepted |
| [0016](0016-rls-deferred.md) | Row-level security deferred with a named trigger | Accepted |
| [0017](0017-provider-adapter-port.md) | One `LLMProvider` port; a fake provider is mandatory | Accepted |
| [0018](0018-no-v01-api-shim.md) | No compatibility shim for the v0.1 API | Accepted |
| [0019](0019-rsc-and-bff.md) | Server Components + BFF; no API keys in the browser | Accepted |
| [0020](0020-tailwind-shadcn.md) | Tailwind + shadcn/ui with vendored primitives | Accepted |
| [0021](0021-no-ml-pii-detection.md) | No ML-based PII detection in v1 | Accepted |
| [0022](0022-retention-batched-deletes.md) | Batched deletes; no partitioning initially | Accepted |
| [0023](0023-alembic-only-schema.md) | Alembic is the only schema authority | Accepted |
| [0024](0024-deterministic-evaluation-first.md) | Deterministic evaluation works with zero external AI | Accepted |
| [0025](0025-organisation-is-the-tenancy-root.md) | Organisation is the tenancy root | Accepted |
| [0026](0026-mvp-is-v0-3-0.md) | The MVP is v0.3.0, not v0.2.0 | Accepted |
| [0027](0027-python-is-the-canonical-sdk.md) | Python is the canonical SDK; TypeScript mirrors it | Accepted |
| [0028](0028-tables-arrive-per-release-through-alembic.md) | Tables arrive per release through Alembic | Accepted |
| [0029](0029-alerts-and-incidents-after-1-0.md) | Alerts and incidents move after 1.0 | Accepted |
| [0030](0030-python-core-behind-a-parity-gate.md) | The Python core replaces the prototype behind a parity gate | Accepted |
| [0031](0031-role-guard-matrix-and-sessions.md) | A central role matrix guard and hashed sessions extend the single-key model | Accepted |
| [0032](0032-adversarial-authorisation-gate.md) | Adversarial cases run only against admin-authorised targets | Accepted |
| [0033](0033-retire-the-typescript-api.md) | Retire the TypeScript API now that parity is proven | Accepted |

## Open decisions

Decisions known to be missing are tracked in
[../ARCHITECTURE_REVIEW.md](../ARCHITECTURE_REVIEW.md) section 4 rather than as
half-written ADRs. Each has a proposed resolution and a deadline expressed as a
milestone.
