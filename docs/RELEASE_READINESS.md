# v0.9.0 release readiness

Evidence record for the v0.9.0 release candidate ("no new features"): security
review against `SECURITY_MODEL.md` and the OWASP LLM/agentic guidance, load
test, TypeScript API retirement, accessibility pass, backup/restore drill,
upgrade test from 0.8, clean-machine install, and compatibility tests against
two external open-source agent systems. Every claim below names how it was
measured. Anything not measured is marked as such.

- **Date:** 2026-12-27
- **Base:** `main@52d0750` (post-v0.8.1 hardening, PR #51)
- **Branch:** `release/v0.9.0-rc`

## Test environment (applies to every section)

Measured on the sandbox this record was produced in. Numbers from other
hardware are not comparable and are not quoted.

| | |
| --- | --- |
| CPU | 2 vCPU (`nproc`) |
| RAM | 1.9 GiB total |
| OS | Linux x86_64 (`6.1.190+`, e2b sandbox) |
| Python | 3.13.18 |
| Node | v20.20.2 |
| Database tools | `sqlite3`, `psql`, `pg_dump` (clients) present; **no local PostgreSQL server binaries** — PostgreSQL-server exercises either run against SQLite with the limitation stated, or in CI's `python-postgres` job |
| Docker | not available in the sandbox; image builds are verified in CI (`docker images` job) |

## Status legend

- **PASS** — measured, criteria met.
- **PASS WITH FINDINGS** — measured; findings recorded and fixed or filed.
- **NOT MEASURED** — not exercised in this pass; reason stated. (A single
  NOT MEASURED on a numbered exit criterion blocks the RC.)

## 1. Security review — `SECURITY_MODEL.md` + OWASP LLM/agentic

Status: **PASS WITH FINDINGS** — review complete 2026-12-27; every critical
and high finding fixed on this branch; deferred items recorded in
`docs/security/gaps.md` (G1–G18) and `SECURITY_MODEL.md` corrected to shipped
behaviour (v1.2.0).

Method: every normative claim in `SECURITY_MODEL.md` (§§3–10, §12, §14) was
checked against the code that is supposed to implement it; each gap is recorded
as DOC (document overclaims code), CODE (code missing a promised control), or OK.
OWASP mapping uses the Top 10 for LLM Applications (2025) and the Agentic
Applications threat list, applied to TraceLab's actual surface: it scores and
traces other people's agents; it executes outbound calls only as minimal HTTP
connectors and signed webhooks.

Findings fixed on this branch (one commit each, tests included):

| # | Finding | Severity | Fix |
| --- | --- | --- | --- |
| F1 | No login throttling; unknown-email timing oracle (user enumeration) | High (OWASP A07 / LLM09) | `fd0ac89` — per-account 5/min + per-IP 10/min failure windows → 429 + `Retry-After`; PBKDF2 210k → 600k (OWASP) with rehash-on-login; dummy-hash verify + 250 ms floor |
| F2 | No rate limiting on ingest/read/diagnosis classes | High (A04 / resource exhaustion) | `ab6e9c3` — per-credential token buckets (1000/min ingest, 600/min reads, 30/hr diagnosis); API security headers on every response; web CSP `frame-ancestors 'none'` |
| F3 | Connector/webhook responses buffered unbounded (`client.send`) — OOM by hostile target | High (§9.6 mirror) | `fd28458` — streamed 8 MiB cap, classified `transport_error` |
| F4 | Judge prompt injection: graded output interpolated unfenced (LLM01) | **High** (eval integrity) | `2123f78` — `<untrusted>` fencing + marker neutralisation in both rubrics; prompt versions `@2` |
| F5 | Audit CSV formula injection | Medium | `05c8dfe` — `= + - @` cell-prefix escaping (JSONL untouched) |
| F6 | `cryptography` 45.0.7 (and 48.0.1) advisories permitted by `<46` range; pytest 8.4.2 advisory; Python deps never audited in CI | High (supply chain) | `93aba7e` + `1ee5be2` — floors raised (`cryptography>=50.0.0`, `pytest>=9`); blocking range-context `pip-audit` in CI; local verification: "No known vulnerabilities found" over all 19 declared requirements; `npm audit`: 0 vulnerabilities |

Verified sound (no change needed): API-key hygiene (`tl_`+32 base32, prefix
index, SHA-256 at rest, constant-time compare); append-only-by-convention
audit middleware (one row per successful mutation, no bodies); SSRF guard +
address pinning with SNI/Host (the PR #51 fix); credential sealing
(AES-256-GCM, AAD-bound, `kind_shape` CHECK, env-ref denylist); diagnosis
evidence gate (claims validated against deterministic computations);
server-side redaction on ingest; job tenant re-authorisation; RBAC matrix
enforced by an exhaustive generated-coverage test.

DOC findings (document overclaimed code) corrected in `SECURITY_MODEL.md`
v1.2.0: cookie sessions that never existed (token is in `localStorage`),
Argon2id/min-12/breached-list password claims, `TRACELAB_SESSION_SECRET` /
`TRACELAB_BOOTSTRAP_TOKEN` / SMTP inventory rows, log-scrub filter, capture
levels, `userRef` erasure endpoint, audit `before`/`after` + `REVOKE`,
`statement_timeout`, `uv.lock`, `bandit`/`gitleaks`/`schemathesis`/licence
CI, PyPI/GHCR/SBOM release integrity, wrong test path in §4.3, ADR-0029 vs
shipped alerts (amended). Deferred controls that are real gaps rather than
doc errors are registered in `docs/security/gaps.md` (G1–G18), each with the
trigger that should reopen it.

Gates at time of writing: full pytest **838 passed / 318 skipped** locally
(skips are PostgreSQL-only; CI's postgres job passes them), vitest
**159/0**, biome/tsc/ruff/mypy/`check_versions` clean, benchmark corpus
freeze intact, PR #52 CI fully green (verify ×2, python sqlite+postgres,
docker, dependency audit, CodeQL).

## 2. Load test

Status: **pending**.

## 3. TypeScript API retirement (parity holds → removed)

Status: **PASS WITH FINDINGS** (findings are documentation-ahead-of-code items
fixed in the same change; see below).

`apps/api/` was the v0.1.0 Fastify prototype (ADR-0001 kept it "only until
Python parity is proven"). Evidence gathered before removal on `main@52d0750`:

- **Parity harness:** `tools/parity/run.py --start-typescript --start-python`
  (25-step shared fixture, both servers managed by the harness) →
  `ok typescript vs golden`, `ok python vs golden`, exit 0. (First attempt
  timed out on TS boot under cold-start CPU contention; immediate rerun
  passed in ~6 s. Recorded because the 30 s readiness wait is marginal on
  2 vCPU.)
- **Route inventory:** TypeScript exposed 10 routes; Python exposes all of
  them plus ~88 more. The only structural delta is the v0.3+ rename
  `/v1/eval-runs*` → `/v1/runs*` (Python surface is a superset; the fixture
  never exercised eval-runs, so this rests on the Python suite, not the
  fixture).

Removed in the same commit: `apps/api/`, `tools/parity/`, `PARITY.md`,
`db/migrations/0001_init.sql` (prototype schema; ADR-0023 made Alembic the sole
authority and no live config mounted it), CI `parity` job + TS smoke step,
`test:live`/`dev:api` root scripts, root tsconfig reference, the `apps/api`
key in `tools/check_versions.py`, and the `fastify`/`pg` dependency instances
(lockfile regenerated; `npm ci --dry-run` clean). Living docs that instructed
deploying the TS server (`docs/self-hosting.md`, README layout) rewritten to
the Python stack; decision recorded as ADR-0033.

Post-removal verification (same machine): `tsc -b --force` clean, biome clean,
`check_versions.py` clean, ruff clean on touched Python files, vitest
**159 passed / 0 skipped** (baseline 190/8; the retired implementation took
its 31 passing + 8 live-PG-skipped cases with it — PostgreSQL coverage for the
product lives in CI's `python-postgres` job). Full Python suite re-run is part
of the final gate (§9).

## 4. Accessibility pass

Status: **pending**.

## 5. Backup and restore drill

Status: **pending**.

## 6. Upgrade test from 0.8

Status: **pending**.

## 7. Clean-machine install

Status: **pending**.

## 8. External agent-system compatibility

Status: **pending**.

## 9. Exit criteria

| # | Criterion | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Security review vs `SECURITY_MODEL.md` + OWASP LLM/agentic recorded | **PASS WITH FINDINGS** | §1, `docs/security/gaps.md`, SECURITY_MODEL v1.2.0 |
| 2 | Critical/high security findings fixed | **PASS** | §1 F1–F6 (`fd0ac89`, `ab6e9c3`, `fd28458`, `2123f78`, `05c8dfe`, `93aba7e`) |
| 3 | Load test published with hardware stated | pending | §2 |
| 4 | Old TypeScript API removed if parity holds | **PASS** | §3, ADR-0033 |
| 5 | Accessibility pass recorded; findings fixed or filed | pending | §4 |
| 6 | Backup/restore drill executed and recorded | pending | §5 |
| 7 | Upgrade from 0.8 tested (data preserved) | pending | §6 |
| 8 | Clean-machine install from a fresh tree | pending | §7 |
| 9 | Two external open-source agent systems tested; breakage written down | pending | §8 |
| 10 | All results recorded in this file | in progress | this file |
