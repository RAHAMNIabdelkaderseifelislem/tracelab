# ADR-0016: Row-level security deferred with a named trigger

**Status:** Accepted - **Date:** 2026-12-27

## Context

PostgreSQL RLS could enforce tenancy in the database, making application bugs
non-exploitable. It also requires a policy per table, a reliable session-variable
per request (`SET LOCAL app.org_id`), careful handling of connection pooling and
of background jobs, and a testing strategy for policies themselves.

## Decision

Do **not** enable RLS in v0.x. Enforce isolation via composite tenancy FKs
(ADR-0011), service-layer authorization, and a generated authz/tenancy test matrix
covering every route. Keep the schema RLS-ready: `org_id NOT NULL` everywhere,
composite keys in place.

## Consequences

**Positive**
- No session-variable plumbing, no policy drift, no surprises when the connection
  pooler switches modes.
- Team keeps one mental model: authorization lives in the service layer and is
  tested there.

**Negative**
- A forgotten `WHERE org_id` in a repository is still exploitable. Accepted risk,
  mitigated by repository-method signatures that require `org_id` and by the test
  matrix.
- A hosted multi-tenant deployment without RLS is weaker than one with it; if the
  project ever runs a hosted offering, this becomes urgent.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| RLS from day one | Correct for a mature multi-tenant SaaS; heavy for a self-hosted-first product with one tenant per install |
| Grants-based isolation with a role per tenant | Unmanageable beyond a handful of tenants |
| No structural control at all | ADR-0011 already gives the important structural guarantee for free |

## Revisit trigger

Enable RLS when either happens: (a) a hosted multi-tenant offering is approved, or
(b) a compliance requirement names database-level isolation. Implementation is
additive: policies per table plus a `SET LOCAL` hook in the request and job
session factories, with the existing tenancy tests reused as policy tests.
