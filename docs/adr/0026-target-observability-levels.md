# ADR-0026 — A run's level is the weakest level any case observed

**Status:** Accepted · **Date:** 2026-12-27
**Relates to:** ADR-0013 (OTel compatibility), ADR-0014 (evidence-first diagnosis), ADR-0027 (unavailable metrics)

## Context

TraceLab evaluates systems it does not control. What can be measured about a
target depends entirely on what that target returns:

- **L0** — the target answers over HTTP: input, output, status code, latency.
- **L1** — the response also carries metadata: tool calls, token usage, steps.
- **L2** — OpenTelemetry spans arrive from inside the target.

A target can be L0 on one case and L1 on another (a fast path skipping the tool,
a cached response without usage). A declaration from the user is a claim; only a
response is evidence.

## Decision

1. **Levels are observed, never declared.** `POST /v1/targets/{id}/probe` records
   what a real call returned. `declaredLevel` is stored but never trusted for
   metric gating.
2. **Detection is by content, not by header.** A response is L1 only if its
   envelope contains `usage`, `toolCalls` or `steps`. Presence of a
   `traceparent` header alone proves nothing about what is inside the response.
3. **A run's level is the minimum over its cases.** If any case reached only L0,
   the run is L0 — even if most cases returned metadata. The aggregate may not
   claim more than its weakest observation.
4. **Each case records its own level**, so a mixed run is explainable rather than
   averaged.
5. **Level gating is per metric.** A metric declares `requiresLevel`. At a lower
   level it is *unavailable with a reason* (ADR-0027), never zero and never pass.
6. **Attribution is bounded by the level.** At L0 the only components that exist
   are the endpoint, its credentials, its contract and its visible behaviour.
   Naming an internal step ("the retriever") at L0 would be invention.

## Consequences

**Good**

- A user with a plain HTTP endpoint gets a useful evaluation instead of an error
  demanding instrumentation.
- The UI and API always show the level next to the numbers, so "no tool calls
  observed" cannot be misread as "no tool calls made".
- Adding L1 metadata to a target is an upgrade the product can show immediately:
  the same dataset unlocks more metrics.

**Bad, and accepted**

- Users may be surprised to see a run downgraded to L0 because one case was
  served from a cache without metadata. The run detail says exactly which case
  caused it.
- Content sniffing is a heuristic. An L1 target whose response shape changes
  silently becomes L0; the caveat text is the only warning.

**Revisit trigger**

When L2 span ingestion lands, the level must also be derived from received spans,
and the same "weakest observation wins" rule must apply to them.

## Alternatives considered

- **Trust `declaredLevel` for gating.** Rejected: it lets a user (or a bug) claim
  L1 and receive a confident report built on nothing.
- **Force one level per target, decided at probe time.** Rejected: targets are not
  consistent per request, and the run would lie about cases that differed.
- **Average partial metadata support into a score.** Rejected: there is no
  meaningful mean between "I saw the tool calls" and "I did not".
