# ADR-0025 — Organisation is the tenancy root

**Status:** Accepted · **Date:** 2026-12-27 · **Extends:** ADR-0011 (composite tenancy FKs)
**Resolves:** ARCHITECTURE_REVIEW D-01 (and the spec/architecture conflict recorded as C1)

## Context

The product specification made the **workspace** the tenancy boundary: "every
other row is reachable from exactly one workspace" (§6.1 v1.0.0). The database
design and the architecture put an **organisation** above the workspace:
`organizations → workspaces → projects → resources`, with `api_keys` and
`audit_logs` scoped to the org.

Both cannot be true. If the workspace is the root, then cross-workspace audit,
org-level membership and any future billing attach to nothing. If the org is the
root, every scoped query needs `org_id` first and the spec's wording is wrong.

Retrofitting a tenancy root after the first migration is the single most
expensive mistake available to this schema, because it rewrites the scoping
predicate of every query and every access-control check.

## Decision

**The organisation is the tenancy root.** Hierarchy:

```
organisations ──► workspaces ──► projects ──► (traces, datasets, runs, …)
      │                │
      ├── org_members  └── workspace membership (future)
      ├── api_keys
      └── audit_logs
```

Rules that follow from it, and are normative:

1. Every resource table carries `org_id NOT NULL`, even when it is already
   reachable through a project. Denormalised, deliberate: it makes the scoping
   predicate a single indexed column instead of a three-table join.
2. Cross-tenant foreign keys are composite `(id, org_id)` (ADR-0011), so a row
   cannot point at a parent in another organisation even if application code
   tries.
3. `workspaces` is a **grouping inside** an org, not a boundary. A workspace may
   not span orgs; a project belongs to exactly one workspace.
4. Authentication resolves a principal to an `org_id`. **`org_id` is never read
   from a request body or query string** — it comes from the credential.
5. Cross-tenant access returns `404`, never `403`: existence itself is scoped
   information.
6. The spec's §6.1 wording ("workspace owns the tenancy boundary") is amended to
   the above in PRODUCT_SPECIFICATION v1.1.0.

## Consequences

**Good**

- One predicate — `org_id = :principal.org_id` — enforces tenancy everywhere,
  and the composite FKs make a mistake a database error rather than a leak.
- Audit, API keys and membership hang off the same root, so an org-scoped report
  is a single-column filter.
- Multi-workspace organisation (a later feature) needs no migration of identity.

**Bad, and accepted**

- A redundant `org_id` on deep tables costs 26 bytes per row plus an index.
- Every insert must set `org_id` from the principal; a "helpful" default would
  defeat the point, so it is explicitly not defaulted.
- The spec had to be amended, and the amendment changes a normative statement,
  not just wording.

**Revisit trigger**

Only if TraceLab ever supports a resource owned by two organisations (for
example a shared dataset). That is out of scope and would need a join table, not
a weaker root.

## Alternatives considered

- **Workspace as root (spec as written).** Rejected: no home for org-wide audit,
  membership or keys; retrofitting later rewrites every query.
- **Both, as equals (polymorphic owner).** Rejected: two ownership paths mean two
  authorisation paths, and every query needs a union.
- **Project as root.** Rejected: too fine — keys and audit are naturally
  org-scoped, and a key per project multiplies credential handling.
