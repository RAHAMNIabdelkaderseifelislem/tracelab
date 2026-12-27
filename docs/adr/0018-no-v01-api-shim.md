# ADR-0018: No compatibility shim for the v0.1 API

**Status:** Accepted - **Date:** 2026-12-27

## Context

The v0.1.0 TypeScript API has a different shape (`POST /v1/ingest`,
`GET /v1/stats`, arrays instead of paginated envelopes). The Python rewrite is a
breaking change across nearly every endpoint.

## Decision

Do **not** build a compatibility layer. The Python API is the `/v1` contract from
this point forward. The v0.1 API remains published as the reference prototype
until the port reaches parity, then it is removed. The TypeScript SDK and the
dashboard are updated in the same release. The breaking changes are listed
explicitly in `API_DESIGN.md` section 17 and in `CHANGELOG.md`.

## Consequences

**Positive**
- No double maintenance of two wire formats, two sets of error codes or two auth
  implementations during the rewrite.
- The contract can be designed for the product that exists, not the prototype that
  happened.

**Negative**
- Anyone who integrated the v0.1 API breaks. Mitigation: it is pre-1.0, was never
  documented as stable, and the migration table exists.
- The release notes carry an uncomfortably large breaking-change section.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Dual-serve both shapes behind a flag | Doubles the test surface for a product with no external consumers yet |
| Alias routes plus response-shape negotiation | Hides real semantic changes (`evaluatorId` to `evaluatorVersionId`) behind a lie |
| Freeze v0.1 forever | The schema and the model changed fundamentally; the shim would outlive its usefulness and rot |

## Revisit trigger

If, by the time the Python API ships, an external integration on the v0.1 contract
is discovered, add a thin, dated alias layer for the three or four endpoints in use
and document its removal date.
