# ADR-0010: SHA-256 API key hashing with a searchable prefix

**Status:** Accepted - **Date:** 2026-12-27

## Context

API keys authenticate every ingest request (potentially thousands per second) and
must be verifiable in microseconds, while never being recoverable from a database
dump. User passwords need a slow KDF because they are low-entropy; API keys are
not.

## Decision

Key format `tl_<env>_<id>.<secret>` where `secret` is 256 bits from
`secrets.token_urlsafe(32)`. Store `SHA-256(full_key)` in `bytea` with a unique
index, plus a plaintext `prefix` for identification and indexed lookup. Compare
with `hmac.compare_digest`. Never store or return the secret after creation.

## Consequences

**Positive**
- Constant-time verification with a single index probe; no per-request KDF cost.
- A stolen database yields no usable keys (SHA-256 preimage over 256 bits of
  uniform randomness).
- The prefix lets support identify a key (`tl_live_01JGF3...`) without exposing it.

**Negative**
- A leaked key must be rotated rather than "looked up" — an operational reality
  that the UI must make easy (rotate endpoint, `last_used_at` visibility).
- No per-key salt (unnecessary at this entropy) will look wrong to a reviewer who
  applies password-hashing intuition to tokens; this ADR is the answer.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| bcrypt/argon2 | ~50-100 ms per ingest request for zero added security at 256-bit entropy |
| HMAC with a server pepper | Adds a secret that must be rotated atomically with every key; a plain hash is sufficient here |
| Store the key encrypted (reversible) | Enables key disclosure from a dump, which is the exact risk being avoided |
| JWT API keys | Larger, and revocation still requires state |

## Revisit trigger

If keys are ever user-chosen or short, switch to a slow KDF immediately.
