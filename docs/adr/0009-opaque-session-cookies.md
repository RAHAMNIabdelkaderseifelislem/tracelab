# ADR-0009: Opaque session cookies over JWTs

**Status:** Accepted - **Date:** 2026-12-27

## Context

The dashboard needs authenticated access for humans. The fashionable answer is a
JWT in an httpOnly cookie or in memory. JWTs are stateless, which is exactly the
property that makes revocation hard: "sign out everywhere", "revoke on password
change" and "disable a compromised account now" all require a denylist that costs
the same lookup a session table would.

## Decision

Sessions are **opaque 256-bit random tokens**, stored as `SHA-256(token)` in
`user_sessions`, delivered in an httpOnly, Secure, SameSite=Lax cookie with a 12 h
idle and 30 d absolute lifetime. Every authenticated request performs one indexed
lookup.

Service-to-service and SDK traffic does **not** use sessions; it uses API keys
(ADR-0010).

## Consequences

**Positive**
- Revocation is immediate and complete: delete or set `revoked_at`.
- Session state (IP, user agent, last used) is inspectable for the security view.
- No signing-key rotation problem and no alg=none class of bug.
- Cookie theft is bounded by the idle timeout and detectable via `last_used_at`.

**Negative**
- One database round trip per authenticated request (~0.2 ms measured, inside the
  performance budget). Scaling the dashboard reads means scaling the database.
- Sessions do not work across independent API deployments without shared storage,
  which is fine for a single-database product and a known cost if that changes.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| JWT access token + refresh token | Better for many independent services; adds key management and a denylist for revocation, so the "stateless" benefit is not actually obtained |
| Signed cookie with user claims | Same revocation problem, plus tamper surface |
| Basic auth | No logout, no rotation, no audit granularity |

## Revisit trigger

If the API is ever split into services sharing no database, revisit to a
short-lived JWT (5–15 min) paired with a central session-introspection endpoint.
