# ADR-0031 — A central role matrix guard and hashed sessions extend the single-key model

**Status:** Accepted · **Date:** 2027-01-01 · **Relates to:** ADR-0025 (organisation is the tenancy root), ADR-0032 (adversarial authorisation)

## Context

Up to v0.7.0 the API had exactly one credential model: project API keys,
plus an environment bootstrap key for first boot. One shared key means one
shared identity — every mutation is attributable to "the key", roles do not
exist, and a leaked key is a leaked project. v0.8.0 needs people: login
sessions, three roles (viewer/annotator/admin), project-scoped keys with
least-privilege defaults, and an audit log attributable to a member.

The tenancy root was fixed in ADR-0025 precisely so this would be additive:
organisations own projects; membership is org-level; keys were already
project-scoped and hashed.

## Decision

**1. Identity arrives as two credential kinds behind one `AuthContext`.**
Org members (email + PBKDF2-HMAC-SHA256 password, 210k iterations — stdlib
only, no new dependency) get server-side sessions (`tls_…` tokens, hashed at
rest like API keys, 7-day TTL). API keys remain the machine path. Both
resolve to the same context: org, project, role, actor kind/id.

**2. Sessions resolve to the organisation's first project.** Membership is
org-scoped (ADR-0025), projects are many. The project-scoped *key* remains
the precise machine credential; a human session is a person in an org who
lands in its first project, with `project_slug` at login to override. This
trade is deliberate: one project per deployment is the overwhelmingly
common self-hosted shape, and per-project membership tables would tax
every route for a rare case.

**3. One explicit matrix, enforced before the handler.** `api/rbac.py`
holds `(method, path template, minimum role)` rows; a pure-ASGI guard
refuses under-role requests *before* body validation (a viewer gets 403,
never a 400 that leaks schema). Defaults: reads need any authenticated
role, mutations need annotator; listing a route explicitly is how it earns
a different minimum (admin-only surfaces, the few admin-only reads).
The environment bootstrap key is an admin for compatibility but still
cannot create projects over HTTP — tenancy creation stays a service-level
act, so a stolen boot key cannot mint tenants.

**4. The matrix is a test, not a hope.** A test enumerates the OpenAPI
surface and asserts every mutating route is classified, the matrix equals
the expected table, and each role is refused below its minimum. A new
route that forgets classification fails CI instead of silently inheriting
the default.

**5. Audit rows are written in the handler's own transaction.** The audit
middleware appends each successful mutation's event inside the request
session under a savepoint, so the event commits atomically with the
mutation it describes. (A separate session deadlocks on SQLite's write
lock and silently drops events — found in staging, fixed by construction.)

## Consequences

- Least privilege by default: keys minted over HTTP default to viewer;
  the service-level default stays admin for bootstrapping compatibility.
- Rotation exists because revocation is cheap: rotate mints a successor
  and revokes the predecessor in one act.
- The remaining seam is deliberate: members are provisioned by an admin
  (API or service); there is no public signup and no password-reset flow.
  That is a v0.9+ hardening question, not an oversight.
