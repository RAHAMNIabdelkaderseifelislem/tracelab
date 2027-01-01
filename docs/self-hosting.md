# Self-hosting

Three supported shapes, in increasing order of effort.

> **Scope of this page.** It documents the **v0.1.0 TypeScript** stack, which is
> what actually runs today (see [BASELINE.md](BASELINE.md)). The Python service
> arrives at v0.2.0 and the Compose stack is rewritten for it at v0.4.0
> ([ROADMAP.md](../ROADMAP.md)); alerting is post-1.0, so there are no alert
> webhooks to configure yet.
>
> **Operating a current (Python backend) deployment?** Use the
> [operator runbook](runbook.md) — backup/restore drill, upgrade path and
> failure modes against the shipped `tracelab-api`/`tracelab-db` entry
> points. It supersedes the operational parts of this page.

## 1. Local development (no infrastructure)

```bash
npm install && npm run build
export TRACELAB_API_KEY="$(openssl rand -hex 32)"
npm run dev:api      # in-memory store, port 8787
npm run dev:web      # dashboard, port 3000
```

The memory store loses everything on restart. That is intentional: it keeps the
first-run experience honest and fast.

### Connecting to PostgreSQL without TLS

`PostgresStore` reads `sslmode` from the connection string, the way `psql` does.
A managed provider (Supabase, RDS, Neon) needs TLS, which is the default; a
local or self-hosted server usually has none, and forcing it produces
`The server does not support SSL connections`. Opt out explicitly:

```bash
DATABASE_URL="postgresql://user:pass@127.0.0.1:5432/tracelab?sslmode=disable"
```

Accepted values: `disable`/`allow`/`prefer` (no TLS), `require`/`no-verify` (TLS
without CA verification, the managed default), `verify-ca`/`verify-full` (TLS with
verification).

## 2. Docker Compose (Postgres, API, dashboard)

```bash
cp .env.example .env
# edit .env: set TRACELAB_API_KEY to a long random string
docker compose up --build
```

- API → <http://localhost:8787>
- Dashboard → <http://localhost:3000>
- Postgres → `localhost:5432` (volume-backed)

The schema is applied automatically on first boot from
`db/migrations/0001_init.sql` (mounted into Postgres'
`/docker-entrypoint-initdb.d`). To re-apply manually:

```bash
psql "$DATABASE_URL" -f db/migrations/0001_init.sql
```

## 3. Managed Postgres + Vercel (or any Node host)

1. Create a Postgres database (Supabase, Neon, RDS, …) and run
   `db/migrations/0001_init.sql`.
2. Deploy the API anywhere that runs Node 20:
   ```bash
   npm run build --workspace @tracelab/api
   TRACELAB_STORE=postgres \
   DATABASE_URL=postgres://… \
   TRACELAB_API_KEY=… \
   node apps/api/dist/serve.js
   ```
3. Deploy the dashboard to Vercel with the repository as the project root,
   setting:
   - `TRACELAB_API_URL` — public URL of your API
   - `TRACELAB_API_KEY` — same key (server-side only; never `NEXT_PUBLIC_`)
   - `TRACELAB_PROJECT_ID` — the project to display

Without `TRACELAB_API_URL` the dashboard renders a clearly-labelled demo
dataset, which is useful for evaluation but obviously not live.

## Environment variables

| Variable | Where | Required | Purpose |
| --- | --- | --- | --- |
| `PORT` | API | no | Default `8787` |
| `TRACELAB_API_KEY` | API | yes in production | Bearer token for write endpoints |
| `TRACELAB_STORE` | API | no | `memory` (default) or `postgres` |
| `DATABASE_URL` | API | when store=postgres | Postgres connection string |
| `TRACELAB_CORS_ALLOW_ORIGINS` | API | no | Comma-separated cross-origin allowlist; default `http://localhost:3000,http://127.0.0.1:3000`. Set `*` only for deployments that deliberately accept calls from any origin |
| `TRACELAB_API_URL` | web | no | API base URL; absent ⇒ demo mode |
| `TRACELAB_API_KEY` | web | no | Server-side key for the dashboard |
| `TRACELAB_PROJECT_ID` | web | no | Project to display, default `demo` |

## Secret handling

- Only `.env.example` is committed. `.env*` is git-ignored.
- Generate keys with `openssl rand -hex 32`; rotate by restarting the API with a
  new value (clients must be updated in the same window).
- The dashboard reads `TRACELAB_API_KEY` server-side only. Never prefix it with
  `NEXT_PUBLIC_`, which would ship it to browsers.
- TraceLab never stores provider API keys: the SDK runs in your process and
  ships already-redacted telemetry.
- In CI, pass the key as a repository secret; no workflow in this repository
  prints it.

## Operating notes

- **Retention.** Rows grow with traffic. Nothing is deleted automatically in
  `0.1.x`; prune with SQL (`DELETE FROM traces WHERE timestamp < now() -
  interval '30 days'`) or wait for the retention job in the roadmap.
- **Backups.** Standard Postgres tooling. `pg_dump -Fc` is sufficient; spans
  cascade with their trace.
- **Scaling the API.** It is stateless — run several replicas behind a load
  balancer. The store is the only shared dependency.
- **Ingest volume.** The SDK batches (default 50 traces per request, 2s flush).
  Raise `maxBatchSize` for high-throughput services, or raise `flushIntervalMs`
  to trade latency for fewer requests.

## Vercel monorepo notes

The dashboard lives in `apps/web` but its toolchain (`typescript`, `@types/node`)
is declared in that package so it builds when Vercel installs dependencies with
`apps/web` as the project **root directory**.

If your install step runs inside `apps/web` only, either keep the local
devDependencies above, or set the project install command to reach the workspace
root:

```
Install Command:  cd ../.. && npm install --no-audit --no-fund
Root Directory:   apps/web
Framework Preset: Next.js
```

Deployment environment variables for the project:

| Variable | Value |
| --- | --- |
| `TRACELAB_API_URL` | public URL of your API (omit for demo mode) |
| `TRACELAB_API_KEY` | server-side API key, never `NEXT_PUBLIC_` |
| `TRACELAB_PROJECT_ID` | project to display |

## Verifying a real database

The default test suite is hermetic: it runs against the in-memory store and
needs no database. The PostgreSQL store is verified by a separate, opt-in suite
that exercises real SQL — nesting, cursors, score constraints, eval-run
persistence and aggregates.

```bash
export TRACELAB_TEST_DATABASE_URL="postgresql://user:password@host:5432/postgres"
npm run test:live
```

The suite writes only under a unique throwaway project id and deletes its own
rows afterwards. Unset the variable and those 8 tests report as skipped, so CI
stays database-free.

**Supabase note (learned the hard way).** Two connection facts matter:

1. The direct host `db.<ref>.supabase.co` is **IPv6-only**. On an IPv4-only
   machine or CI runner it fails with `ENETUNREACH`.
2. The pooler host is regional *and versioned*. For an `eu-west-1` project the
   working host was `aws-1-eu-west-1.pooler.supabase.com`. Using
   `aws-0-…` returns `tenant/user postgres.<ref> not found` — a misleading
   error that looks like a credential problem but is a wrong-region problem.

Use the pooler for IPv4 reachability, with the user `postgres.<project-ref>`
and TLS enabled:

```
postgresql://postgres.<ref>:<password>@aws-1-<region>.pooler.supabase.com:5432/postgres
```

Port `5432` is session mode; `6543` is transaction mode (better for serverless,
but do not use it for migrations or anything relying on session state).
