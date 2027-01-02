# Security gaps — known, accepted, tracked

Deferred controls and known limitations found in the v0.9.0 security review
(2026-12-27). `SECURITY_MODEL.md` describes shipped behaviour; this file is
where behaviour that does **not** yet meet the model is recorded, so the gap
is a decision on the record rather than a surprise later. Items are ordered
roughly by risk. None of these is a known exploitable hole reachable today
without a second failure (an XSS sink, a multi-instance deployment, a stolen
database) — which is precisely why they were deferred rather than fixed in
the release candidate, and the "trigger" column says what changes that.

_Last reviewed: 2026-12-27 (v0.9.0 RC)._

## Authentication and sessions

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G1 | Session token in `localStorage` | The dashboard stores the `tls_…` bearer token in `localStorage` and sends it as `Authorization`. Any script executing in the page can read it. Compensations: no raw-HTML/`dangerouslySetInnerHTML` sink exists in the web app (verified by grep in the v0.9.0 review), React escapes by default, `frame-ancestors 'none'`. Target: `HttpOnly; Secure; SameSite=Lax` cookie. | Any future raw-HTML rendering feature; or immediately if an XSS is ever found in the dashboard. |
| G2 | No global sign-out; no session revocation on role/password change | `POST /v1/auth/logout` revokes the current session only. Role changes do not revoke sessions (mitigated: role is re-read per request, so authority drops immediately). There is no self-service password-change endpoint at all. Deleting a member cascades to their sessions. | First "compromised account" incident handling; or when password change ships. |
| G3 | Passwords: PBKDF2, min 8, no breached-list | PBKDF2-HMAC-SHA256 at 600k iterations (OWASP), parameters stored in the hash, transparent upgrade on login. Not Argon2id; minimum length 8; no breached-password check. The parameter-carrying format makes both upgrades a rehash-on-login. | Next auth-touching release: move to Argon2id ≥12 chars + breached-list (offline list, no network call). |
| G4 | No idle timeout | Sessions live 7 days absolute. | G1's cookie migration is the natural moment to add idle expiry. |

## Web and transport hardening

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G5 | No `script-src` CSP / nonces on the dashboard | Web sends `nosniff`, `Referrer-Policy: no-referrer`, CSP `frame-ancestors 'none'`, `poweredByHeader: false`. No `default-src`/`script-src`: Next.js inline bootstrap makes a nonce policy a framework plumbing change. | Before any raw-HTML feature (see G1); re-evaluate when the Next.js version supports nonce CSP without custom server work. |
| G6 | HSTS not emitted by the application | TLS terminates at the operator's proxy; HSTS must be set there. A deployment that terminates TLS in the app container (compose shape with a TLS proxy) inherits whatever the proxy does. | Document per deployment shape in `docs/self-hosting.md` (done for the documented shapes); app-level emission is wrong behind a terminator, so this stays a deployment duty. |

## Abuse resistance at scale

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G7 | Rate limits are per-instance | Token buckets and login failure windows live in process memory. N replicas ⇒ up to N× the stated limits. Correct for the single-instance self-hosted shape; wrong as a hosted guarantee. | First multi-instance deployment: move limiter state to Redis/Postgres. |
| G8 | No per-span size/depth caps | Bounded by the 8 MiB body cap and 200-trace/500-score batch caps, but one span's attributes can still be megabytes. No `statement_timeout` on the app role (`lock_timeout='5s'` exists on migration connections only). | Ingest abuse report, or the first very-wide-span trace that hurts query paths. |

## Data protection design targets (documented, not shipped)

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G9 | Capture levels (§7.1) not implemented | One fixed granularity: payloads stored after redaction. The `metadata`/`summary`/`full` table in SECURITY_MODEL §7.1 is a labelled target. | A deployment that legally cannot store payloads; that is the forcing function. |
| G10 | No `userRef`, no erasure endpoint | Identifiers are stored as sent (after redaction). Erasure is an operator SQL procedure, not a product endpoint. | First GDPR erasure request against a hosted/self-hosted deployment beyond toy size. |

## Audit and logging integrity

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G11 | Audit rows are mutable by the app role | No `REVOKE`; immutability is convention (no code path updates `audit_events`). A compromised API process could rewrite history. | Hosted offering, or a second threat-model review: dedicated append-only DB role. |
| G12 | No log-scrubbing filter | Secret hygiene in logs rests on `scrub()` at connector/error boundaries and never-log discipline. One future `logger.info(payload)` breaks it silently. | Any new logging of request/response shapes; cheap to add a `logging.Filter` that applies the redaction patterns — schedule with the next observability pass. |
| G13 | Alert delivery failures are not logged (issue #50) | Failed webhook deliveries retry 3× then vanish; operators cannot see them. | Fix is small (log line + counter); do not let it age into a surprise. |

## Supply chain

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G14 | No Python lockfile | Ranges in `pyproject.toml`; CI audits the *resolved newest-permitted* set with blocking `pip-audit` (v0.9.0), which catches "the range permits a vulnerable release" but builds are not reproducible byte-for-byte. | Adopt `uv.lock` (or pip-tools) when the team accepts the workflow change; pip-audit stays either way. |
| G15 | No secret-scanning / bandit / licence CI | CodeQL + `ruff` + `pip-audit` + `npm audit` run. `gitleaks`, `bandit`, licence checks do not exist despite earlier doc claims (corrected in v0.9.0). | Add `gitleaks` first — cheapest, highest value. |
| G16 | Release integrity is GitHub-Releases-only | No SBOM, no provenance/signing, no container publishing. Tags + GitHub Release notes are the whole story. | First release to PyPI/GHCR; sign from that day. |

## Prompt-injection resistance (honest limits)

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G17 | Judge fencing is a defence, not a proof | Fenced `<untrusted>` markers + instruction hierarchy (v0.9.0) stop casual breakouts; a sufficiently capable target model can still try to persuade the judge. Judge scores are provenance-stamped and advisory beside deterministic metrics. | If judge scores ever gate a release decision automatically, re-review with adversarial evals against the judge itself. |

## SSRF residuals

| # | Gap | Today | Trigger to revisit |
| --- | --- | --- | --- |
| G18 | Own-hostname not special-cased | Address classification blocks private/loopback/link-local by range; the deployment's *public* hostname resolves public and is allowed like any public target. §14.6 recommends an egress proxy as the second belt. | Hosted offering (multi-tenant SSRF blast radius changes the calculus). |
