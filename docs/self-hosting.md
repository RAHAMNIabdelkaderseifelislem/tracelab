# Self-hosting

Three supported shapes, in increasing order of effort. The Python backend is
the product; the v0.1.0 TypeScript API was retired in v0.9.0 (ADR-0033) after
parity was proven, so every path below runs `tracelab-api` / `tracelab-worker`
against Alembic migrations.

Day-2 operations (backup/restore drill, upgrades, sizing, failure playbooks)
live in the [operator runbook](runbook.md) and are not repeated here.

## 1. Local development (no infrastructure)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ./shared -e ./backend -e ./sdk/python

TRACELAB_DATABASE_URL=sqlite:///./tracelab.db .venv/bin/tracelab-db upgrade
TRACELAB_DATABASE_URL=sqlite:///./tracelab.db .venv/bin/tracelab-db bootstrap --project demo
# ^ prints a one-time API key for the demo project; save it.

TRACELAB_DATABASE_URL=sqlite:///./tracelab.db .venv/bin/tracelab-api   # port 8000
npm install && npm run dev:web   # dashboard; point it at the API:
#   TRACELAB_API_URL=http://localhost:8000 TRACELAB_API_KEY=<printed key> npm run dev:web
```

SQLite is the default database and is fine for local evaluation and CI-shaped
workloads. Use PostgreSQL for anything concurrent or long-lived: it is the
database the migrations, locking and `statement_timeout` settings are tuned
for, and the one CI exercises on every change.

## 2. Docker Compose (Postgres, API, worker, dashboard)

```bash
cp .env.example .env
# edit .env: set TRACELAB_BOOTSTRAP_API_KEY to a long random string
#            and POSTGRES_PASSWORD to your own value
docker compose up --build
```

- API → <http://localhost:8787/health>
- Dashboard → <http://localhost:3000>
- Postgres → `localhost:5432` (volume-backed)

The API image applies Alembic migrations on start, so a fresh volume needs no
manual step, and `TRACELAB_BOOTSTRAP_API_KEY` provisions the first project and
key. Rotate that bootstrap key (or mint per-project keys via the API) before
exposing the stack to anything but your machine.

## 3. Managed Postgres + dashboard host

1. Create a PostgreSQL database (Supabase, Neon, RDS, …) and apply the schema:

   ```bash
   TRACELAB_DATABASE_URL=postgresql+psycopg://… tracelab-db upgrade
   TRACELAB_DATABASE_URL=postgresql+psycopg://… tracelab-db bootstrap --project <yours>
   ```

2. Run the API anywhere Python 3.13 runs — the `docker/api.Dockerfile` image
   or a pip install — with `TRACELAB_DATABASE_URL` set, plus a
   `tracelab-worker` process for evaluation runs and alert delivery:

   ```bash
   tracelab-api &      # port 8000 unless TRACELAB_PORT says otherwise
   tracelab-worker
   ```

   Terminate TLS in front of it (reverse proxy or platform); the API itself
   speaks plain HTTP. See `SECURITY_MODEL.md` §3.4 for the expected headers.

3. Deploy the dashboard (Vercel or any Node host) setting:

   - `TRACELAB_API_URL` — public URL of your API
   - `TRACELAB_API_KEY` — same key (server-side only; never `NEXT_PUBLIC_`)
   - `TRACELAB_PROJECT_ID` — the project to display

Without `TRACELAB_API_URL` the dashboard renders a clearly-labelled demo
dataset, which is useful for evaluation but obviously not live.

## Environment variables

Server (`tracelab-api` / `tracelab-worker` / `tracelab-db`), all prefixed
`TRACELAB_`:

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | no (default SQLite file) | `postgresql+psycopg://…` for production |
| `SECRET_KEY` | for sealed credentials | Base64 of 32 random bytes; seals target credentials and alert signing secrets at rest. Unset ⇒ encrypted credentials are refused, never stored in clear |
| `BOOTSTRAP_API_KEY` | first boot | Provisions the initial org/project/key when no tenancy exists yet |
| `CORS_ALLOW_ORIGINS` | no | Comma-separated cross-origin allowlist; default is the local dashboard origins. Set `*` only for deployments that deliberately accept calls from any origin |
| `ALLOW_PRIVATE_TARGETS` | no | `1` admits loopback/RFC1918 targets (local development only; link-local is refused regardless) |
| `TARGET_ALLOWLIST` | no | `host:port,…` pairs always permitted by the SSRF guard |
| `SERVER_REDACTION` | no | `false` disables server-side re-redaction on ingest; explicit, logged, and reopens the raw-client secret-storage gap (`SECURITY_MODEL.md` §6.2) |
| `MAX_REQUEST_BYTES` | no | Hard request-body cap (default 8 MiB, `413` beyond) |
| `RUN_COST_CAP_USD` | no | Per-run spend cap for evaluation runs |

Dashboard (`apps/web`):

| Variable | Required | Purpose |
| --- | --- | --- |
| `TRACELAB_API_URL` | no | API base URL; absent ⇒ demo mode |
| `TRACELAB_API_KEY` | no | Server-side key for the dashboard |
| `TRACELAB_PROJECT_ID` | no | Project to display, default `demo` |

## Secret handling

- Only `.env.example` is committed. `.env*` is git-ignored.
- API keys are shown once at creation (or rotation) and stored hashed; mint and
  revoke them via `POST /v1/api-keys` / `POST /v1/api-keys/{id}/rotate`.
- `TRACELAB_SECRET_KEY` seals credentials at rest with AES-256-GCM. Rotating it
  requires re-sealing rows (`SECURITY_MODEL.md` §14.6); until then they report
  `undecryptable` rather than failing silently.
- The dashboard reads `TRACELAB_API_KEY` server-side only. Never prefix it with
  `NEXT_PUBLIC_`, which would ship it to browsers.
- Provider keys for the model judge are read from the environment at call time
  (`TRACELAB_JUDGE_API_KEY` by default) and never stored.

## Operating notes

- **Retention.** Built-in and policy-driven (`/v1/retention/policy`,
  `/v1/retention/apply`); the runbook documents the sweep and how to verify it
  by row counts. Do not hand-`DELETE` telemetry — the audit trail and FK
  cascades expect the application to do it.
- **Backups.** `pg_dump -Fc` (custom format) or the runbook's rehearsal.
  Restore re-applies `alembic upgrade head`; a restored backup can contain
  rows deleted after it was taken — see the runbook before restoring.
- **Scaling the API.** The API is stateless; run replicas behind a load
  balancer. Workers share one job table: data isolation between tenants is
  enforced, latency isolation is not (`SECURITY_MODEL.md` §6.2 rule 8).
- **Ingest volume.** The SDK batches telemetry before sending; raise batch
  size / flush interval for high-throughput services (SDK configuration).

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

The default Python suite runs on SQLite. The PostgreSQL paths (dialect-specific
queries, migrations against a real catalog) run under
`TRACELAB_TEST_DATABASE_URL` — CI sets it on every PR (`python-postgres` job),
and locally:

```bash
cd backend
TRACELAB_TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/tracelab_test \
  .venv/bin/python -m pytest tests -q
```

The migration gate (upgrade → verify against models → downgrade → upgrade) is
`backend/scripts/check_migrations.py` with `TRACELAB_DATABASE_URL` set; it is
part of CI for both dialects.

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

Port `5432` is session mode — use it for migrations and the API's pooled
connections. Port `6543` is transaction mode (better for serverless, but not
for migrations or stateful sessions).
