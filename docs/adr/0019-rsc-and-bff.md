# ADR-0019: Server Components plus a BFF; no API keys in the browser

**Status:** Accepted - **Date:** 2026-12-27

## Context

A dashboard needs to read a lot of data and write a little. Rendering client-side
means shipping an API key (or a token) to the browser and accepting slower first
paint on large trace lists. Server-side rendering means the UI is coupled to a
runtime that must be able to reach the API.

## Decision

Use Next.js App Router with:

- **Server Components** for reads: fetch on the server, render HTML, ship no key.
- **Route Handlers as a thin BFF** for mutations: the browser calls `/api/...` on
  the same origin, which forwards to the API with the server-held credential and
  the user's session cookie.
- **Client Components** only for genuinely interactive surfaces (waterfall zoom,
  live filters), with TanStack Query for local cache and optimistic updates.
- The dashboard is a **pure client of the public API**: no privileged endpoint, no
  direct database access.

## Consequences

**Positive**
- No long-lived credential is ever exposed to JavaScript, so XSS cannot steal an
  API key.
- First paint is fast on large lists and the API stays the only source of truth.
- Because the BFF is thin, a third-party UI can reuse the same API; the dashboard
  gets no special powers that would rot the public contract.

**Negative**
- The dashboard must be deployed where it can reach the API (Vercel can, but the
  API must be publicly reachable or tunnelled).
- Two request hops for mutations; CSRF protection must be handled at the BFF.
- Server Components reduce the number of places to use client state, which
  occasionally fights with rich interactions.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| SPA calling the API directly with a key | Key exposure in the browser; unacceptable for a multi-tenant product |
| SPA with the user's own API key | Users would manage keys per browser; hostile UX and worse security |
| Server-side rendering without a BFF (server actions calling the API with a service account) | Loses per-user authorization unless the session is forwarded anyway, at which point the BFF is simpler |

## Revisit trigger

If the dashboard needs offline or real-time collaboration features, add a
WebSocket/SSE channel from the API and keep the BFF for mutations.
