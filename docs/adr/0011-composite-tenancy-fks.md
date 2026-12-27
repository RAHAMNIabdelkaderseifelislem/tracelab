# ADR-0011: Composite tenancy foreign keys for isolation

**Status:** Accepted - **Date:** 2026-12-27

## Context

Multi-tenant isolation bugs (a span attached to another org's trace, a score
pointing across projects) are the most damaging class of defect in a telemetry
product. Application-level checks are necessary but are one forgotten `WHERE`
away from a leak. Row-level security (ADR-0016) is deferred, so the database needs
another structural guarantee.

## Decision

Every child table references its parent by **composite key including the tenancy
column**: `spans(trace_id, project_id) -> traces(id, project_id)`,
`environments(project_id, org_id) -> projects(id, org_id)`, and so on. Parent
tables carry the supporting `UNIQUE (id, project_id)` / `UNIQUE (id, org_id)`
constraints. Every tenant-scoped table also carries `org_id NOT NULL`.

## Consequences

**Positive**
- Cross-tenant attachment is unrepresentable, not merely unlikely. A buggy insert
  fails the foreign key instead of leaking data.
- `ON DELETE CASCADE` becomes provably correct when a project is purged.
- Paves the way for RLS later: the tenancy column is already on every row.

**Negative**
- One extra unique index per parent table (cheap; parents are much smaller than
  children).
- Insert statements carry a redundant column, and a mis-set `project_id` produces a
  foreign-key error that is less friendly than an authorization error. Mitigated by
  translating FK violations on the hot path into `project_mismatch`.
- Renaming or moving a project across workspaces requires care because the
  composite key changes.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Single-column FKs plus application checks | The standard approach, and the standard way leaks happen |
| RLS only | Strong, but adds a policy-per-table maintenance burden and session-variable plumbing before it is required (ADR-0016) |
| Separate schema or database per tenant | Operational explosion for self-hosters with one project |

## Revisit trigger

Add RLS on top (not instead) when a compliance requirement or a hosted multi-tenant
offering demands defence in depth; the schema is already prepared.
