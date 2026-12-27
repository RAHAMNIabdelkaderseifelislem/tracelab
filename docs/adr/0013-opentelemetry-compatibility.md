# ADR-0013: OTel-compatible instrumentation; ingest first, export later

**Status:** Accepted - **Date:** 2026-12-27

## Context

Users already run OpenTelemetry, and the GenAI semantic conventions are converging.
Meanwhile TraceLab's own model (spans with model calls, scores, datasets) is
richer than OTel's. Two failure modes exist: invent a proprietary format nobody
adopts, or let OTel's evolving conventions dictate the product's data model.

## Decision

1. TraceLab's wire format is its own, **aligned** with OTel GenAI attribute names
   (`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, ...).
2. The API **ingests** OTLP/HTTP JSON at `/v1/ingest/otlp/v1/traces`, mapping to
   spans with a published, fixture-tested table.
3. The Python SDK **can emit** OTel spans so users get their existing backend too.
4. TraceLab does **not export** to OTel in v1; that is a post-1.0 decision.
5. TraceLab instruments itself with OTel (ADR-0015), proving the mapping on real
   traffic.

## Consequences

**Positive**
- Adoption path: point an existing OTel exporter at TraceLab and get traces
  without touching application code.
- Attribute drift is caught by fixtures rather than by user bug reports.
- The product's richer model (scores, datasets) is not constrained by a standard
  that does not model it yet.

**Negative**
- Two mappings to maintain (OTLP ingest, optional SDK OTel emit), each a source of
  subtle bugs (units, token field names, span-kind mapping).
- OTel conventions are still moving; a convention change may require a mapping
  version bump and a compatibility window.
- OTLP ingest loses TraceLab-specific richness, so users get an incomplete model
  unless they adopt the native SDK.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Use OTLP as the native wire format | Elegant, but scores, dataset versions and evidence refs have no home in it; the product would be permanently constrained |
| Proprietary only, ignore OTel | Cuts off the largest realistic adoption path |
| Export to OTel in v1 | Not needed to validate the mapping, and doubles the surface before the model is stable |

## Revisit trigger

Revisit export once OTel's GenAI conventions cover evaluation signals, or when a
user asks to funnel TraceLab data into an existing observability backend.
