# Operator runbook

How to back up, restore, upgrade and recover a TraceLab deployment.
Written for the current Python backend (`tracelab_server`, Alembic
migrations, PostgreSQL in production, SQLite for local development).
[Self-hosting](self-hosting.md) gets you installed; this page keeps you
running.

The one-sentence version: **back up the database *and* the secret key,
rehearse the restore quarterly, and never edit the schema by hand —
Alembic owns it.**

Key environment variables (all read by `backend/src/tracelab_server/config.py`
and `backend/migrations/env.py`):

| Variable | Purpose |
| --- | --- |
| `TRACELAB_DATABASE_URL` | SQLAlchemy URL, e.g. `postgresql+psycopg://…` (default: local SQLite file) |
| `TRACELAB_SECRET_KEY` | base64 of 32 random bytes; AES-256-GCM key for credentials/alert secrets at rest |
| `TRACELAB_FINGERPRINT_KEY` | optional separate HMAC key for credential fingerprints |
| `TRACELAB_SECRET_KEY_ID` | label stored beside each ciphertext (`k1` by default) |

Generate a key: `python3 -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`.
A non-32-byte or non-base64 value is refused at first use — deliberately,
rather than stretched by a KDF (see `core/crypto.py`).

## 1. Backup

PostgreSQL (custom format, parallel-friendly, compressible):

```bash
pg_dump "$TRACELAB_DATABASE_URL" -Fc -f tracelab-$(date +%Y%m%d).dump
sha256sum tracelab-$(date +%Y%m%d).dump > tracelab-$(date +%Y%m%d).dump.sha256
```

`TRACELAB_DATABASE_URL` must be a `postgresql://` URL for `pg_dump` — if
yours carries the `+psycopg` SQLAlchemy driver suffix, strip it for the
dump command. Verify the archive is readable before trusting it:

```bash
pg_restore --list tracelab-$(date +%Y%m%d).dump | head
```

SQLite (development installs): use the online backup, not a file copy of
a live WAL database:

```bash
sqlite3 tracelab.db ".backup tracelab-$(date +%Y%m%d).db"
```

**The dump is not the whole backup.** Credentials and alert webhook
secrets are sealed ciphertext in the database — useless without
`TRACELAB_SECRET_KEY`. Store the key in your secrets manager alongside
(never inside) the backup set. Losing the database is recoverable;
losing the key is not (see §5.2).

Suggested cadence: nightly dumps, retained ≥ 14 days, with one copy off
the host. Retention of the *data* is separate (§4) — backups are for
disaster, the retention policy is for hygiene.

## 2. Restore drill (rehearse this)

A backup that has never been restored is a hope, not a backup. Run this
drill against a scratch database quarterly; it takes minutes.

```bash
# 1. Fresh scratch database
createdb tracelab_drill

# 2. Restore the dump into it
pg_restore -d "postgresql:///tracelab_drill" --no-owner --clean --if-exists tracelab-YYYYMMDD.dump

# 3. Bring the schema from the dump's revision to the running code's head.
#    The dump carries its alembic_version row, so this is a no-op when the
#    dump is current — and exactly the upgrade path when it is not.
TRACELAB_DATABASE_URL="postgresql+psycopg:///tracelab_drill" \
  tracelab-db upgrade

# 4. Boot the API against the scratch database and probe it
TRACELAB_DATABASE_URL="postgresql+psycopg:///tracelab_drill" \
TRACELAB_SECRET_KEY="$TRACELAB_SECRET_KEY" \
  tracelab-api &   # port 8000 unless TRACELAB_PORT says otherwise
curl -fs http://127.0.0.1:8000/healthz

# 5. Sanity-check the data survived
psql "postgresql:///tracelab_drill" -c \
  "select (select count(*) from traces) as traces,
          (select count(*) from runs)   as runs,
          (select count(*) from alert_deliveries) as alert_deliveries;"

# 6. Tear the drill down
dropdb tracelab_drill
```

Pass criteria: `/healthz` answers, row counts are in the expected range,
and a credential-backed target still connects (that last check proves
the restored database and `TRACELAB_SECRET_KEY` belong together).

To restore for real, run steps 1–3 against the production database name
(or swap the restored host into service), then start the API.

## 3. Upgrading between minors

Schema changes ship as Alembic migrations in `backend/migrations/versions/`
(current head at v0.8.1: `20270101_0017_alerts`, 33 tables). Migrations
are **linear and ordered** — `alembic upgrade head` applies every
revision between the database's current one and `head`, in chain order.
Never stamp, edit, or skip revisions by hand; if the chain looks wrong,
stop and look (CI runs `backend/scripts/check_migrations.py`, which
verifies migrations match the models and upgrade+downgrade cleanly).

Procedure:

1. **Back up first** (§1) — database and secret key. An upgrade without a
   pre-upgrade dump is how a bad migration becomes data loss.
2. Stop or drain writers (the API and any ingest clients). PostgreSQL DDL
   is transactional, but in-flight requests are not.
3. Deploy the new release (check out the new tag / pull the new image).
4. Apply migrations with the shipped wrapper (plain
   `alembic upgrade head` from `backend/` is equivalent):
   ```bash
   tracelab-db upgrade
   tracelab-db current   # confirm it reports the new head
   ```
   `tracelab-db check` additionally rehearses upgrade → verify →
   downgrade → upgrade, which is the drill CI runs per migration.
5. Start the API; confirm `/healthz` and `/readyz`, then smoke-test:
   log in, open a trace, run one case of a small target.
6. Watch alert deliveries and run failures for one window — a schema
   surprise usually shows up there first.

Downgrade: `alembic downgrade <revision>` walks the chain back one
revision at a time. It is safe immediately after upgrading; once the new
code has written data the old code does not understand, prefer
**restore the pre-upgrade backup** (§2) over downgrading under live data.

## 4. Sizing: ingest and retention

Storage is dominated by **spans** (one JSON-heavy row per LLM/tool call)
and secondarily by run cases and their scores. Requests are capped at
8 MiB (`max_request_bytes`) and dataset imports at 32 MiB, so a single
payload cannot sink you — volume over time can.

Rough arithmetic:

- Estimate bytes/day ≈ spans/day × ~1–3 KB (attributes dominate; enable
  SDK redaction/truncation defaults keep the worst cases bounded).
- Add ~50% for indexes (Postgres) or page overhead (SQLite).
- Multiply by your retention window.

Retention is **off by default** (`NULL` days = kept forever) — an
explicit choice so nothing is deleted before an operator asks. Set it
in Settings → Retention, or via the API, and always dry-run first:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  -X POST "$API/v1/retention/dry-run" -d '{"tracesDays":30,"runsDays":90}'
curl -H "Authorization: Bearer $TOKEN" \
  -X POST "$API/v1/retention/apply"  -d '{"tracesDays":30,"runsDays":90}'
```

The dry run reports exactly what would be deleted; the apply deletes
children-first (spans before traces, scores before runs) and never
touches audit events. On PostgreSQL the space returns only after
autovacuum reclaims it — monitor `pg_stat_user_tables` after a big purge.

## 5. Failure modes

### 5.1 Store unavailable

Symptoms: `/healthz` and `/readyz` fail, ingest returns 5xx, logs show
connection errors. No data is written while the store is down, and
nothing already stored is harmed by the outage itself.

1. Check the database host/process first (`pg_isready`, provider status,
   disk space — a full disk presents exactly like this, §5.3).
2. If the database is gone or corrupt, restore (§2). If it is merely
   unreachable, fix connectivity and restart the API; clients retry
   ingest at the SDK/HTTP layer.

### 5.2 Key rotation (and key loss)

`TRACELAB_SECRET_KEY` seals connector credentials, alert webhook
secrets, and (as fallback) derives credential fingerprints. Sealed
values fail **closed**: with the wrong key they raise a generic
decryption error and the credential simply stops working — no plaintext
leaks, no silent wrong-secret use.

- **Loss of the key is permanent.** Sealed credentials and alert secrets
  cannot be recovered from the database alone. The recovery path is
  re-entering credentials from their source systems (vaults, provider
  consoles) and rotating alert secrets via the API
  (`PUT /v1/alerts/rules/{id}` with a new `signingSecret`).
- **Planned rotation:** there is one active key (the `key_id` on each
  ciphertext is a label, not a dual-key window). Rotation therefore is:
  snapshot the values from their source systems → set the new
  `TRACELAB_SECRET_KEY` (+ new `TRACELAB_SECRET_KEY_ID`) → restart →
  re-enter credentials and rotate alert secrets. Expect a short window
  where sealed credentials do not resolve; schedule it.
- Keep fingerprints stable across a signing-key rotation by setting a
  separate `TRACELAB_FINGERPRINT_KEY` and leaving it unchanged — then
  operators can still tell "same credential" from "new credential"
  while everything is re-sealed/re-entered.

### 5.3 Disk pressure

Symptoms: writes start failing (SQLite `database is full`, Postgres
connection drops), WAL/disk growth alarms. Spans are almost always the
cause (§4).

1. Confirm with `df -h` and table sizes
   (`select relname, pg_size_pretty(pg_total_relation_size(relid)) …`).
2. Reclaim deliberately: retention dry-run → apply (§4), starting with
   traces. Take a backup first if the data might matter.
3. Prevent recurrence: set a retention policy, alert on disk usage at
   the host level (there is no built-in disk metric rule), and check
   that SDK export tails (max string/depth truncation) are on.

### 5.4 Migration failure mid-upgrade

PostgreSQL DDL runs in a transaction: a failed `alembic upgrade head`
leaves the database at the previous revision, and the old code keeps
working against it. Read the error, fix forward (usually a code/config
mistake, not a data problem), re-run. If the failure is data-dependent,
restore the pre-upgrade backup (§2) and investigate on the copy.
SQLite takes DDL less gracefully — another reason production is Postgres.
