# ADR-0008: Pydantic v2 is the contract; OpenAPI is generated

**Status:** Accepted - **Date:** 2026-12-27

## Context

Three consumers need the same understanding of the wire format: the dashboard, two
SDKs and the contract tests. Hand-written TypeScript interfaces drift silently;
hand-written OpenAPI drifts loudly but late.

## Decision

Pydantic v2 models are the single definition. FastAPI generates `openapi.json`,
which is **committed**; the TypeScript client is generated from it with
`openapi-typescript`; contract tests run against it with `schemathesis`. CI fails
if regeneration produces a diff.

Model families are separated by direction: `*Create`, `*Update`, `*Read`, so a
read model can never be reused as an input by accident, which is the classic mass
assignment bug.

## Consequences

**Positive**
- Drift becomes a build failure rather than a production surprise.
- Validation, serialisation and documentation are one artifact; a new field is
  one edit.
- `extra="forbid"` on control-plane writes catches client typos immediately.

**Negative**
- Codegen is a build step someone must remember (mitigated by the CI diff and a
  `make gen` target).
- Pydantic models can drift from SQLAlchemy models; a test asserts field coverage.
- Response models are mapped explicitly rather than returned from ORM objects,
  which is deliberate so internal columns never leak.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Serialise ORM models directly | Leaks columns such as `org_id` and `key_hash` and couples the API to the schema |
| Hand-written OpenAPI plus generators | Two sources of truth; the tedious one rots |
| tRPC or GraphQL | Excellent for one TS client, poor fit for two SDKs in two languages plus a CLI |

## Revisit trigger

If a field must be renamed without a version bump, add an alias layer in the read
model rather than abandoning generation.
