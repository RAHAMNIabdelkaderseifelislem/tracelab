# Security model

**Status:** Accepted for implementation planning · **Version:** 1.1.0 · **Date:** 2026-12-27
**Companions:** [ARCHITECTURE.md](ARCHITECTURE.md) §15–§16 · [API_DESIGN.md](API_DESIGN.md) §2–§3 · [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) · [SECURITY.md](SECURITY.md)

TraceLab ingests the most sensitive artifact a modern application produces: the
full text of what its users asked and what a model answered. The security model
is therefore written from the assumption that **telemetry is production data**,
not debug output.

---

## 1. Assets and adversaries

| Asset | Why it matters | Primary controls |
| --- | --- | --- |
| Ingested payloads (prompts, outputs, tool arguments) | Contain PII, secrets, business logic | Client-side redaction, capture levels, project-scoped keys, retention (§7, §10) |
| API keys | Full read/write to a project's telemetry | Hash-at-rest, prefix lookup, scopes, revocation, `last_used_at` |
| Session cookies | Act as a user in the dashboard | httpOnly, SameSite=Lax, hashed, revocable (§3.2) |
| Provider API keys (OpenAI, Anthropic, …) | Billable, often high-privilege | Environment-only, `secret_ref`, never in DB or API responses (§6) |
| **Target credentials** (the token TraceLab uses to call a system under test) | Grants TraceLab access to a customer's running system | Environment-only `secretRef` (`UPPER_SNAKE`), resolved at call time, never stored, never returned; an unset variable fails the call by name (ADR-0025, M19) |
| Evaluation/dataset content | Encodes the company's quality bar | Tenancy isolation, audit on export |
| Audit logs | Only evidence of who changed what | Append-only by privilege (§8) |

| Adversary | Capability | Mitigation focus |
| --- | --- | --- |
| Curious tenant | Valid account, guesses ids | Tenancy isolation (§5), 404-not-403 |
| Malicious tenant | Valid account, tries to reach other orgs | Composite FKs, service-level scoping, authz matrix tests |
| Stolen API key | Replays ingestion/reads | Scopes, expiry, `last_used_at` anomaly review, revocation |
| Compromised dependency | Code execution in API/worker | Lockfiles, `pip-audit`, CodeQL, minimal base image, no runtime `pip install` |
| Network attacker | Intercepts traffic | TLS-only, HSTS, secure cookies (§3.4) |
| Insider operator | DB access | Secrets absent from DB; audit trail; redaction before storage |
| Prompt-injection payload in telemetry | Tricks the diagnosis narration model | Evidence-validation gate; narration cannot alter numbers (§9.4) |

---

## 2. Trust boundaries

```
 untrusted ─────────────────────────────────────────────────────────────────
   user app + SDK        browser            CI job            webhook target
        │                   │                  │                    │
        │ bearer API key    │ session cookie   │ scoped API key      │ signed HMAC
        ▼                   ▼                  ▼                    ▲
 ── boundary 1: TLS + authentication ──────────────────────────────────────
   tracelab-api  ── boundary 2: authorization (role × scope × tenant) ──
        │
        │ boundary 3: SQLAlchemy, parameterised only
        ▼
   PostgreSQL  ── boundary 4: secrets never stored; audit append-only ──
        │
        ▼
   tracelab-worker ── boundary 5: provider egress, SSRF-checked webhooks ──
 untrusted ──────────────────────────────────────────────────────────────────
```

---

## 3. Authentication

### 3.1 API keys (machine clients)

Format: `tl_<env>_<20-char id>.<43-char secret>` where `env ∈ {live, test}`.

| Property | Implementation |
| --- | --- |
| Entropy | 256-bit secret from `secrets.token_urlsafe(32)` |
| Storage | `key_hash = SHA-256(full_key)` in `bytea`; unique index; **no** plaintext, no reversible encryption |
| Lookup | Extract prefix → indexed lookup → constant-time compare of the hash |
| Why not bcrypt/argon2 | The input is 256 bits of uniform randomness, not a human password; a slow KDF would add ~100 ms of latency per ingest request for no security gain. Recorded in ADR-0010. |
| Display | Prefix + name only; the secret is shown **once** at creation |
| Scoping | `scopes text[]` ∪ optional `project_id`; validated on every request |
| Lifetime | Optional `expires_at`; `last_used_at` updated at most once per minute (write amplification guard) |
| Revocation | `revoked_at` set; effective on the next request (no cache to invalidate) |
| Rotation | `POST /v1/keys/{id}/rotate` → new key issued, old key optionally auto-revoked after N hours |

### 3.2 User sessions (dashboard)

- Opaque 256-bit token; only `SHA-256(token)` stored in `user_sessions.token_hash`.
- Cookie: `HttpOnly; Secure; SameSite=Lax; Path=/`, 12 h idle / 30 d absolute.
- Rotation on privilege change (password change, role change) and on login.
- Revocable individually (`logout`) and globally ("sign out everywhere").
- **No JWT** for sessions: revocation must be immediate, and a stateless token
  cannot deliver that without a denylist that costs the same lookup anyway.

### 3.3 Password handling

Argon2id (`argon2-cffi`), per-password salt, `memory_cost=64 MiB, time_cost=3,
parallelism=4`; parameters stored in the hash so they can be raised later.
Minimum 12 characters, checked against a small breached-password list shipped in
the repo (no network call). Login is rate-limited per IP **and** per account, with
a fixed 250 ms floor on failure to blunt user enumeration by timing.

### 3.4 Transport and headers

TLS 1.2+ terminated at the proxy; HSTS `max-age=31536000; includeSubDomains` in
production. API responses carry `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `Cache-Control: no-store` on authenticated reads.
The dashboard sets a strict CSP: `default-src 'self'`, no `unsafe-inline` for
scripts (nonce-based), `frame-ancestors 'none'`.

---

## 4. Authorization

### 4.1 Model

Authorization is **role (org membership) × scope (credential) × tenancy
(ownership)**. It is enforced in the **service layer**, not the router, so HTTP,
jobs, CLI and future services share one rule (ARCHITECTURE §15).

### 4.2 Role permission matrix

| Action | owner | admin | member | viewer | service |
| --- | --- | --- | --- | --- | --- |
| Read traces/metrics/runs | ✔ | ✔ | ✔ | ✔ | ✔ (scope) |
| Ingest telemetry | ✔ | ✔ | ✔ | ✖ | ✔ (`ingest:write`) |
| Write scores | ✔ | ✔ | ✔ | ✖ | ✔ (`scores:write`) |
| Start evaluation runs | ✔ | ✔ | ✔ | ✖ | ✔ (`run:create`) |
| Create/edit datasets, prompts, evaluators | ✔ | ✔ | ✔ | ✖ | ✖ |
| Create/edit alerts, incidents — **post-1.0 (ADR-0029)** | ✔ | ✔ | ✔ | ✖ | ✖ |
| Read audit log | ✔ | ✔ | ✖ | ✖ | ✖ |
| Manage API keys | ✔ | ✔ | ✖ | ✖ | ✖ |
| Manage members & roles | ✔ | ✔ | ✖ | ✖ | ✖ |
| Change retention policy | ✔ | ✔ | ✖ | ✖ | ✖ |
| Delete project | ✔ | ✖ | ✖ | ✖ | ✖ |
| Transfer ownership / delete org | ✔ | ✖ | ✖ | ✖ | ✖ |

`service` is not a human role: it is the union of scopes held by a credential.

### 4.3 Enforcement invariants

1. `org_id` **always** comes from the resolved principal, never from the request
   body. A body field named `orgId` is ignored, and a mismatch is `403
   project_mismatch` — not silently accepted.
2. Every repository method signature requires `org_id` as its first argument, so
   forgetting the filter is a `TypeError`, not a data leak.
3. Cross-tenant reads return `404 not_found`, never `403` — existence itself is
   information.
4. The authz matrix is a **generated test**: for every (route, role, scope) triple
   a test asserts the expected status. A new route without a matrix entry fails
   CI (`tests/security/test_authz_matrix.py`).

---

## 5. Tenant isolation

| Layer | Control |
| --- | --- |
| Request | Principal resolution binds `(org_id, project_id?, scopes)`; all queries scoped |
| Service | Authorization check before any read/write |
| Database | `org_id NOT NULL` on every tenant-scoped table; composite FKs (`(id, org_id)`, `(id, project_id)`) make cross-tenant attachment impossible |
| Jobs | `org_id` in the job payload; the handler re-resolves it and re-checks membership |
| Uploads/exports | Paths and object keys are org-prefixed, never user-controlled |
| Errors and logs | Never include another tenant's identifiers; error messages are written so they are safe to paste in a public issue |

Row-level security is deliberately deferred (ADR-0016) with a documented revisit
trigger; the composite-FK strategy covers the "wrong tenant" class at the schema
level without the operational cost of policy management in v1.

---

## 6. Secrets management

### 6.1 Inventory

| Secret | Where it lives | Rotation |
| --- | --- | --- |
| `TRACELAB_SESSION_SECRET` | env | Dual-verify window (old+new) for 24 h |
| `DATABASE_URL` (password) | env | Provider-managed; restart consumers |
| Provider API keys | env, referenced by `provider_configs.secret_ref` | Restart with new env; no restart needed if read at call time |
| Webhook signing secrets | env or per-endpoint `secret_ref` | `POST /v1/endpoints/{id}/rotate-secret` |
| SMTP credentials | env | Restart |
| `TRACELAB_BOOTSTRAP_TOKEN` | env, one-shot | Deleted after bootstrap |

### 6.2 Rules

1. **Never in the database.** `provider_configs` has a CHECK constraint
   forbidding inline `api_key`/`authorization` keys (DATABASE_SCHEMA §7.1).
2. **Never in the repo.** `.gitignore` covers `.env*`; `.env.example` holds names
   only; `gitleaks` runs on every PR and on `main`.
3. **Never in logs or errors.** A logging filter scrubs values matching
   credential patterns (`sk-…`, `ghp_…`, `Bearer …`, 32+ char hex/base64 blobs)
   before serialisation; the redaction corpus test covers this path.
4. **Never in API responses.** Serialisers expose `secret_ref` and a boolean
   `configured: true`, never a value; there is no endpoint that reads a secret back.
5. **Redacted before export, by the SDK, and again on ingest by the API.**
   `redact()` runs in the Python and TypeScript SDKs before a payload is
   buffered or sent, and the API applies the same policy to the same fields on
   ingest (trace input/output/metadata, span input/output/attributes). It used
   to be a client-only guarantee, which meant a raw `POST /v1/ingest` stored a
   card number verbatim — reproduced in review on 2026-12-27 and fixed on this
   branch. `TRACELAB_SERVER_REDACTION=false` disables the second pass for a
   deployment that must keep payloads byte-for-byte; that reopens the gap, so it
   is an explicit, logged choice rather than a default.
   The corpus is shared with the SDKs and covers provider keys (`sk-`, `ghp_`,
   `xox[baprs]-`, `AKIA…`), JWTs, `Bearer`/`Basic` credentials, secret-named
   attributes, and payment-card numbers (15–16 digits, Luhn-checked). A PAN
   written with 13–14 or 17–19 digits is not caught; that boundary is pinned by
   tests on both sides rather than left to hope.

6. **Job targets are authorised against the caller's organisation.** `POST
   /v1/jobs` resolves the named `traceId`/`projectId` inside the caller's org and
   answers 404 when it is not there; the worker re-checks the job's `org_id`
   against the target's organisation before writing, and fails the job
   permanently (no retry) when they disagree. This closes a cross-tenant write
   found in review: an org could reprice another org's trace (999 → 0.0075) by
   naming a trace id it could not read.
7. **A request body larger than 8 MiB is refused with 413** before it is parsed
   (`TRACELAB_MAX_REQUEST_BYTES`). The per-batch limits (200 traces, 500
   scores) bound the parsed side; this bounds the bytes.

8. **A shared job queue is not partitioned by tenant.** Jobs are authorised
   against the caller's organisation before they run (rule 6), but they share one
   table and one worker pool: a large tenant can delay another's work. Isolation
   of *data* is enforced; isolation of *latency* is not, and will need per-tenant
   fair dequeue or dedicated workers before multi-tenant scale.

### 6.3 What TraceLab does *not* do

No secret escrow, no key-management service, no BYOK envelope encryption in v1.
Self-hosters manage secrets with their own tooling (env files, Docker secrets, a
cloud secret manager mounted as env). Recorded as an explicit non-goal so nobody
assumes otherwise.

---

## 7. Data protection

### 7.1 Capture levels (privacy by default)

| Level | Stored | Use case |
| --- | --- | --- |
| `metadata` | names, timing, tokens, cost, model, status — **no payloads** | Highest privacy; still answers "what happened and what did it cost" |
| `summary` (**default**) | inputs/outputs after redaction | The normal balance |
| `full` | everything after redaction, including attributes | Debugging |

A project's level is enforced **server-side on ingest**: a client asking for
`full` on a `metadata` project has payload fields stripped and receives
`dropped.payloads > 0`, so the omission is visible rather than silent.

### 7.2 Redaction

Applied in the SDK before buffering, re-applied server-side. Coverage: bearer
tokens, `sk-`/`ghp_`/`xoxb-` style keys, JWTs, emails, credit-card-shaped digit
runs (Luhn-checked to avoid mangling order ids), IBANs, private key blocks,
`password=`-style assignments, and any key named `authorization`, `api_key`,
`secret`, `token`, `password` regardless of value shape.

Replacement is shape-preserving (`sk-…A1b2` keeps its tail indicators) so
debugging stays possible without exposing the value. False positives are
acceptable, false negatives are not — the corpus test asserts zero misses on the
committed fixture set (`tests/redaction/corpus.jsonl`).

### 7.3 PII

Two layers: (a) `userRef` is an SDK-hashed identifier, not an email; (b) an
optional stricter mode applies entity-shaped masking (emails, phone numbers,
national ids) to payloads. No ML-based PII classification in v1 — it is
non-deterministic and cannot be tested to a zero-miss bar, which is the standard
the rest of the product holds (ADR-0021).

### 7.4 Deletion and erasure

- Retention sweep deletes telemetry in batches; verified by row counts.
- Erasure by `userRef` or project is a first-class endpoint, audited with a
  tombstone (count + selector, never content).
- Backups inherit the retention window; the runbook documents that a restored
  backup may contain data deleted after the backup was taken, and how to re-apply
  deletions (`docs/runbook.md`).

---

## 8. Audit logging

Recorded for every mutation: actor (user/api_key/system), action, resource,
`before`/`after` (redacted, diff-sized), request id, IP, user agent, timestamp.

| Property | Implementation |
| --- | --- |
| Completeness | One row per mutation, written in the **same transaction** — a rolled-back change leaves no audit row, a committed one always has one |
| Immutability | `REVOKE UPDATE, DELETE, TRUNCATE` from the application role; a dedicated operator role can purge per retention |
| Read access | `owner`/`admin` only |
| Content safety | `before`/`after` pass through the same redaction filter; tested with the corpus |
| Queryability | Indexed by `(org_id, created_at)` and `(org_id, resource_type, resource_id)` |

---

## 9. Application-level threats

### 9.1 Input validation

Pydantic models with `extra="forbid"` on control-plane writes (so typos fail
loudly), `max_length` on every string, explicit numeric bounds, and a 2 MB body
cap enforced before parsing. Telemetry ingest uses `extra="allow"` deliberately
(unknown attributes are stored under `attributes.unmapped`) — the one place where
forward compatibility beats strictness.

### 9.2 Injection

Parameterised SQL only; no string-built SQL anywhere, including migrations.
`jsonb` paths in filters are validated against an allowlist of columns. Template
rendering for prompts uses `string.Template`-style substitution, never `eval`/
`format` with user data. Rendered HTML in the dashboard is React-escaped; raw HTML
rendering of model output is disabled (a model can emit `<script>`).

### 9.3 SSRF (webhooks, provider base URLs)

Target URLs must be `http(s)`, resolve to public addresses, and are re-checked at
delivery time (DNS rebinding). Blocked: loopback, link-local, private ranges,
`169.254.169.254` metadata, and the deployment's own host. Redirects are not
followed. Timeouts are 5 s with a 64 KB response cap.

### 9.4 Prompt injection into the diagnosis engine

Diagnosis narration receives **only** structured findings and evidence, never raw
user payloads, so injected text has nothing to attach to. Output is validated: it
must cite known evidence ids and must not state a number that differs from the
deterministic computation. Failure ⇒ narrative discarded entirely
(ARCHITECTURE §11, `diagnoses_ai_consistency` CHECK).

### 9.5 Rate limiting and abuse

Per key and per IP token buckets (Redis if configured, in-process otherwise):
ingest 1 000 req/min/key, reads 600/min, auth 10/min/IP + 5/min/account,
diagnosis 30/hour/project (it can call a model). Limits return `429` with
`Retry-After` and never leak remaining quota across tenants.

### 9.6 Resource exhaustion

Bounded everywhere: batch caps, per-span attribute cap (256 KB), max span depth
(64), JSON parse limits, worker concurrency per job kind, bounded LLM response
size, and query `statement_timeout` (30 s) plus `lock_timeout` (3 s) on the app
role. A single malicious tenant cannot take the process down.

---

## 10. Supply chain and dependencies

| Control | Implementation |
| --- | --- |
| Pinned installs | `uv.lock` (backend), `package-lock.json` (web/sdk) committed |
| Vulnerability scanning | `pip-audit`, `npm audit --audit-level=high`, Dependabot alerts (no auto-merge) |
| Static analysis | CodeQL (Python + TypeScript), `bandit` for the backend, `ruff` security rules |
| Container | Distroless/slim base, non-root user, no shell in the final image, read-only root where possible, no `pip install` at runtime |
| Release integrity | PyPI Trusted Publishing (OIDC, no long-lived token), npm provenance, GHCR images with digests and SBOM |
| Review | Every dependency addition needs a one-line justification in the PR (what it replaces, why not stdlib) |
| Licence | MIT-compatible only; a CI check on the dependency tree |

---

## 11. Incident response

| Phase | Action |
| --- | --- |
| Detection | Error-rate alert, unusual key usage (`last_used_at` from a new ASN), audit anomaly |
| Containment | Revoke key/session (`POST /v1/keys/{id}` DELETE, global sign-out), disable a project's ingest |
| Eradication | Rotate affected secrets per §6.1; deploy fix |
| Recovery | Restore from PITR if data was corrupted; re-apply deletions per §7.4 |
| Disclosure | Private report via `SECURITY.md`; fix, then advisory. No fixed SLA before 1.0; best effort stated honestly |

The runbook (`docs/runbook.md`, a v1.0 exit criterion) contains the literal
commands for each step, because at 03:00 nobody wants to derive them.

---

## 12. Security testing

| Test | What it proves |
| --- | --- |
| Authz matrix (generated) | Every route × role × scope behaves as specified |
| Tenancy isolation | Cross-org read/write attempts return 404/403 across all endpoints |
| Redaction corpus | Zero missed secrets across the fixture set |
| Secret scanning | `gitleaks` on every PR and on `main` |
| Dependency audit | No high/critical advisories without a documented exception |
| Auth flow tests | Session fixation, cookie flags, revocation immediacy, lockout |
| SSRF tests | Private ranges and redirects rejected |
| Schema constraints | Inline-secret CHECK, score range, cross-tenant FK rejection |
| Property-based API tests | `schemathesis` finds 5xx and schema violations |

---

## 13. Compliance posture (honest)

| Framework | Status |
| --- | --- |
| OWASP ASVS L2 | Targeted for v1.0; gaps recorded in `docs/security/` |
| GDPR | Self-hosters are controllers. TraceLab provides erasure, retention and audit primitives; it makes no DPA claims |
| SOC 2 / ISO 27001 | **Not** claimed. No hosted offering exists |
| HIPAA | Not claimed; `metadata` capture level is the honest recommendation |

Any claim beyond this table would violate the project's own rule about not
claiming unverified things — applied to security marketing as strictly as to
integrations.

---

## 14. Target credentials and outbound requests (v0.3.0)

Calling a target means calling a URL that a user typed and presenting a secret
that a user supplied. Both are new attack surface, and both are handled here
rather than in the routes.

### 14.1 Credentials at rest

A credential row holds **either** an AES-256-GCM ciphertext **or** the name of an
environment variable, never both (a CHECK constraint enforces the shape).

- The key comes from `TRACELAB_SECRET_KEY` (base64, 32 bytes) and from nowhere
  else. A short key or a passphrase is refused at use, not stretched: a KDF from a
  human-chosen string would make every stored credential only as strong as that
  string, and the warning would be seen once, in a log nobody reads.
- The ciphertext is bound to its row by associated data (`credential:<id>`), so a
  value copied from one row — or from another deployment — fails to open instead
  of authenticating as somebody else.
- Every decryption failure is the same error with the same message. Distinguishing
  "wrong key" from "tampered ciphertext" tells an attacker which guess was closer.

### 14.2 Write-only by construction

The API has no route that returns a secret, and `CredentialRead` has no field that
could carry one. Reads expose `kind`, `envVar` and a fingerprint:
`HMAC-SHA256(server_key, secret)[:12]`, so two credentials can be told apart and a
rotation confirmed — without the fingerprint becoming an offline oracle for a
stolen database (a plain digest would be).

### 14.3 Secrets never reach storage

A secret is placed in a request header at call time and nowhere else. It is not in
the stored target config, not in the case record, not in an error message: every
string the connector produces has been through `scrub()`, which replaces the live
value if a target echoes it back (real targets do, in error pages).
`tests/integration/test_credentials_api.py` scans stored rows and every response
body for the plaintext, and `test_connector_contract.py` does the same for a
target that echoes the `Authorization` header in a 400.

### 14.4 The env-ref denylist

`env_ref` means "send the value of this variable to my endpoint". Left
unrestricted, a tenant with an API key could name `TRACELAB_SECRET_KEY` and
receive this deployment's master key at a server they control. Platform,
cloud-provider, database and package-registry prefixes are therefore refused, and
the refusal names the rule rather than the value.

### 14.5 Outbound request safety (SSRF)

Four techniques, four defences:

| Technique | Defence |
| --- | --- |
| address literals, including `2130706433`, `0x7f000001`, `017700000001`, `127.1` | parsed explicitly; `ipaddress` alone accepts none of them |
| DNS pointing at a private address | every address in the record set is classified; **one** bad answer refuses the host |
| DNS rebinding (a second answer after the check) | the connection is pinned to the validated address; the name goes in `Host` and TLS SNI, so the certificate is still checked against the name |
| open redirect to `169.254.169.254` | redirects are not followed by the HTTP client; each `Location` is re-validated, maximum three hops |

Blocked ranges include loopback, RFC1918, link-local (instance metadata), CGNAT,
multicast, unspecified, reserved, benchmarking, documentation, and the IPv6 forms
that embed a v4 address (IPv4-mapped, NAT64, 6to4) — unwrapped and classified as
what they stand for.

Local development is explicit: `TRACELAB_ALLOW_PRIVATE_TARGETS=1` admits loopback
and RFC1918, and `TRACELAB_TARGET_ALLOWLIST=host:port,...` admits named hosts.
Neither relaxes the scheme rule, and **link-local is refused even with the switch
on**: "allow private targets" must never mean "allow the metadata API".

### 14.6 What this does not do (honest limits)

- The guard runs in the API process. A deployment that puts an egress proxy in
  front of TraceLab should enforce the same rules there; belt and braces, not
  either/or.
- `env_ref` resolution reads the API process's environment, which is why the
  denylist exists. A deployment that sets unrelated secrets in that environment is
  still exposed to a *guessed* variable name not on the list; the list is a
  mitigation, not a proof.
- Credential rotation re-seals with the current key. Two keys are not supported
  simultaneously in v0.3.0: rotating `TRACELAB_SECRET_KEY` requires re-sealing,
  and until that is done the old rows report `undecryptable` rather than failing
  silently.
