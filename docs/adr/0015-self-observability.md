# ADR-0015: TraceLab observes itself with OTel, not with its own ingest

**Status:** Accepted - **Date:** 2026-12-27

## Context

It is tempting (and good marketing) to have TraceLab instrument itself into
TraceLab. It is also a feedback loop: a slow ingest produces self-traces, which
add ingest load, which slows ingest. Metrics also become self-referential, making
capacity numbers meaningless.

## Decision

The API and worker are instrumented with the **OpenTelemetry SDK** and export over
OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. They do **not** send their own
telemetry into TraceLab's own ingestion by default. Operators who want to see
TraceLab in TraceLab can configure a dedicated `self` project explicitly, and the
docs state the feedback-loop caveat.

Logs are structured JSON with `request_id`, `trace_id`, `span_id`, `org_id`,
`project_id`, and an error record shape shared with the API's error envelope.

## Consequences

**Positive**
- No feedback loop; capacity measurements stay honest.
- The same instrumentation path users take (`tracelab` SDK, OTLP) is dogfooded via
  OTel, so mapping bugs surface early without the loop.
- Correlation ids tie HTTP, logs, audit rows and traces together, which is the
  single biggest on-call quality-of-life win.

**Negative**
- Self-observation requires an OTel backend, which self-hosters may not run;
  `/metrics` and the health endpoints must therefore carry the minimum viable set.
- Two telemetry paths (OTel export, `/metrics`) risk divergence in what they report.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Self-ingest by default | Marketing-friendly, measurement-hostile |
| Only Prometheus metrics, no traces | Cheaper, but debugging the debugger without traces is painful |
| No self-observation until 1.0 | The product would not meet its own observability standard |

## Revisit trigger

If a self-hosted bundle ships with a bundled OTel collector, self-ingest into a
separate `self` project becomes safe to enable by default; revisit then.
