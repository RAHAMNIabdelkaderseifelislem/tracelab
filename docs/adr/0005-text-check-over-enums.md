# ADR-0005: text plus CHECK instead of native PostgreSQL enums

**Status:** Accepted - **Date:** 2026-12-27

## Context

Status and type columns (`spans.type`, `evaluation_runs.status`, `org_members.role`)
are closed sets. Native PostgreSQL enums give database-level type safety but are
painful to evolve: values cannot be removed, reordering rewrites the type, and
`ALTER TYPE ... ADD VALUE` has historically been disallowed inside a transaction
block, which breaks transactional Alembic migrations.

## Decision

`text` columns with named `CHECK (col IN (...))` constraints, mirrored by Python
`StrEnum` types in the domain layer. Constraint names are stable via the naming
convention, so migration diffs stay readable when a value is added.

## Consequences

**Positive**
- Adding a value is a normal, reversible migration: drop constraint, add
  `NOT VALID`, then `VALIDATE`.
- Removing a value becomes possible, which matters when a status turns out to be
  wrong (for example `completed_with_errors`).
- No dependency on `ALTER TYPE` transaction semantics.

**Negative**
- Typos are caught by tests and Pydantic validators rather than by the database.
- Slightly wider storage than a 4-byte enum, which is irrelevant at these sizes.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Native enums | Rigid evolution; migration pain outweighs the type aesthetics |
| Lookup tables with FKs | Correct for large or user-extensible sets (providers, models) but adds joins on the hot path for six statuses |
| Bare `text` with no constraint | Loses the database-level guarantee entirely |

## Revisit trigger

If a set becomes user-extensible (for example providers defined per tenant),
promote it to a lookup table rather than widening the CHECK.
