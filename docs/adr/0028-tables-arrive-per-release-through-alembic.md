# ADR-0028 — Tables arrive per release through Alembic, not all forty at once

**Status:** Accepted · **Date:** 2026-12-27 · **Amends:** ARCHITECTURE.md §13, DATABASE_SCHEMA.md, old ROADMAP v0.2.0
**Relates to:** ADR-0023 (Alembic is the only schema authority)

## Context

`DATABASE_SCHEMA.md` designs the full v1 schema: **43 tables**. The previous
roadmap made v0.2.0 create all forty in a single Alembic baseline, on the theory
that a complete schema prevents migrations later.

That theory is wrong in practice. Tables with no code have no tests, no queries
shaping their indexes, and no evidence that their columns are the right ones. A
43-table first migration ships thirty-six tables of guesswork and then migrates them
anyway, with the extra cost that a change to an unused table looks like a
regression to reviewers who assume it was designed against a consumer. It also
contradicts how the schema documents itself: the DDL is the *design target*, not
an installed artifact.

## Decision

**Each release adds the tables it uses, in its own Alembic revision.** The
delivery schedule is normative and lives in
[DATABASE_SCHEMA.md §1.2](../DATABASE_SCHEMA.md):

| Release | Tables |
| --- | --- |
| v0.2.0 | `organizations`, `workspaces`, `projects`, `api_keys`, `users` (schema only), `audit_logs`, `jobs` |
| v0.3.0 | `targets`, `target_probes`, `datasets`, `dataset_versions`, `dataset_items`, `evaluation_runs`, `evaluation_results`, `evaluation_result_scores`, `evaluators`, `evaluator_versions` |
| v0.4.0 | `traces`, `spans`, `events`, `model_calls`, `provider_configs`, `environments` |
| v0.5.0 | `metrics`, `deployments` |
| v0.6.0 | `diagnoses`, `diagnosis_findings`, `diagnosis_evidence` |
| v0.7.0 | `baselines` |
| v0.8.0 | `org_members`, `user_sessions`, `retention_policies` |
| post-1.0 | `alerts`, `alert_events`, `incidents` (ADR-0029) |

Rules:

1. A table may not be created before the release that queries it, except a table
   whose absence blocks the migration of a table that is queried (`users` in
   v0.2.0 is the one current exception, created so tenancy FKs resolve).
2. Every revision is reversible: `downgrade -1` must drop exactly what the
   revision added, verified in CI.
3. The DDL in `DATABASE_SCHEMA.md` is the design of record; a shipped table that
   diverges from it updates the document in the same PR.
4. `alembic check` in CI fails if the models and the head disagree, so "I'll add
   the migration later" is not available.
5. Adding a column to an existing table follows the same rule: same release as
   the code that reads it.

## Consequences

**Good**

- Every table in production has a consumer, which is the only real test of a
  schema.
- Down-migrations stay simple because they are exercised from day one.
- Reviewers see a change to a live table, not to a speculative one.

**Bad, and accepted**

- The schema arrives in eight steps instead of one, so there is no single
  "complete" DDL to read as installed. The design document remains the map; the
  schedule above is the index.
- Cross-release joins are impossible until both tables exist, which occasionally
  forces a two-step feature (targets at v0.3.0, their metric rollups at v0.5.0).
- A late-discovered missing column costs a migration instead of a copy-paste. That
  is the correct cost.

**Revisit trigger**

If a self-hoster needs to pre-create the full schema for compliance (for example
a DBA who will not allow incremental DDL), provide a generated "full schema"
script that applies all revisions — never a hand-maintained second source.

## Alternatives considered

- **All 43 tables in v0.2.0 (previous plan).** Rejected: 36 unused tables, no
  consumers, and the first real change to any of them reads as a regression.
- **No migrations — recreate the database per release.** Rejected: self-hosters
  have data.
