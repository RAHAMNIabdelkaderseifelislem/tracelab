# ADR-0023: Alembic is the only schema authority

**Status:** Accepted - **Date:** 2026-12-27

## Context

v0.1.0 shipped a hand-written `db/migrations/0001_init.sql`. It worked, was verified
against a live Supabase database, and had no upgrade path: every future change
would need hand-numbered scripts with no drift detection and no downgrade.

## Decision

Alembic owns the schema. Rules:

1. One head; `alembic check` runs in CI and fails on drift between models and
   migrations.
2. Autogenerate output is always reviewed by hand; blind autogen drops columns and
   misreads type changes.
3. Migrations are expand-migrate-contract: add nullable, backfill in batches, then
   tighten in a later release.
4. `CREATE INDEX CONCURRENTLY` for tables above roughly one million rows, run
   outside a transaction block (`op.execute` with autocommit semantics).
5. `lock_timeout` is set in `env.py` so a waiting DDL statement cannot block ingest.
6. Data migrations are separate revisions from schema migrations.
7. Every revision has a tested downgrade for one release.
8. A single advisory lock guards migrations at deploy time so two replicas cannot
   race.

The old SQL file is retained as a schema-content acceptance test for the baseline.

## Consequences

**Positive**
- Schema changes are reviewable as diffs generated from typed models.
- Drift is impossible in CI: a model change without a migration fails the build.
- Deploys are safe: migrations run once, behind a lock, before traffic.

**Negative**
- Alembic's autogenerate is imperfect: it misses some constraints and triggers, so
  hand-written `op.execute` is normal and must be reviewed with care.
- Expand-migrate-contract requires multiple releases for some changes, which slows
  the model layer down.
- Downgrade testing doubles migration test time.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Hand-written SQL migrations | No drift detection, no reversible path, no model coupling |
| `create_all()` at boot | Cannot evolve data safely and hides destructive changes |
| A different migration tool (Django-style, sqitch) | Adds a second tool for no benefit inside SQLAlchemy |

## Revisit trigger

If a change cannot be expressed safely in Alembic (for example a large table
rewrite), use a documented manual runbook step inside the same revision rather than
switching tools.
