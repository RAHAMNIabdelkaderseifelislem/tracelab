# Release 0.4.0 — instrumented tracing (L1 and L2)

This is the release tracker, in the same form as `RELEASE-0.3.0.md`: every promise
appears with the specification requirement it satisfies and its status, so "done"
means the code, the test and the doc agree.

Status vocabulary: **done** (implemented, tested on SQLite *and* PostgreSQL,
documented), **staged** (in progress on `feat/v0.4.0-instrumented-tracing`),
**open** (not started).

Branch base: `feat/v0.4.0-instrumented-tracing` is cut from `feat/v0.3.0-targets`
(`593f053`), not from `main`. Instrumented tracing joins spans to *test cases*, and
test cases only exist once the evaluation spine of v0.3.0 is in the tree. If PR #24
merges first, the branch is rebased rather than re-derived.

## What the release promises

| # | Promise | Spec requirements | Status |
| --- | --- | --- | --- |
| 1 | OTLP/HTTP trace ingestion at `/v1/ingest/otlp/v1/traces`, JSON and protobuf, gzip tolerated | PR-M19-10, §4.4 | **done** |
| 2 | A **versioned** mapping of OpenTelemetry GenAI attributes onto TraceLab's fields, which keeps every attribute it does not understand | PR-M19-10 | **done** |
| 3 | W3C `traceparent` on every test request, so a target's spans join the case that caused them | PR-M19-10, PR-M19-13 | **done** |
| 4 | Instrumentation examples for plain Python and for LangGraph | PR-M19-21 | **done** — `examples/demo-agent` (stdlib sender, JSON) and `examples/langgraph-agent` (real SDK exporter, protobuf), each with its full graph asserted end to end |
| 5 | Span kinds: agent, model, tool, retrieval, memory, guardrail, handoff | PR-M19-15 | **done** |
| 6 | An architecture graph built from **observed** spans, compared with the declared components: missing, unexpected, never exercised | PR-M19-14, PR-M19-16 | **done** |
| 7 | Dashboard: graph view, waterfall, span inspector with redacted input and output | PR-M15, §9.5 | **done** — `/runs/[id]` renders the declared-vs-observed graph with gap states; the trace page's waterfall selects a span into an inspector showing stored (redaction-applied-at-ingest) input/output and attributes |

## Release acceptance criteria

The release is not done until all three are demonstrated end to end on the demo
agent, in tests that fail if the behaviour regresses:

1. **The demo agent shows its full graph from spans** — router, retriever, tool
   agent and writer, with the edges the spans actually exhibit.
2. **A target without instrumentation still works and is labelled `L0`** — no
   spans, no context, no crash, and the run's level says `L0` rather than
   pretending otherwise.
3. **A missing span is reported as a coverage gap** — a declared component that
   produced no span in the run is named in the report, not silently omitted.
   **Met for a synthetic target** (`test_architecture_api.py`): declared-but-unseen
   components are named, and an earlier run that *did* see a component changes the
   finding from "missing" to "never exercised".

Status: **1, 2 and 3 are met.** 1 and 2 were first demonstrated on a synthetic target
(`test_span_join.py`), and now also on the demo agent itself:

- `tests/integration/test_demo_agent_example.py::test_the_demo_agent_reports_its_full_graph_from_spans`
  starts the real demo as a subprocess pointed at a local OTLP sink, runs the golden
  dataset through a registered target whose declared components are the demo's four,
  replays the batches the agent actually posted into the real ingestion path, and
  asserts the report is `complete` with observed `router`, `retriever`,
  `order-agent`, `writer` and the four edges, every case `L2`, and no gaps of any
  kind — missing, unexpected, never exercised or unobserved edge.
- The same file, `…::test_the_demo_answers_and_stays_l0_without_an_endpoint`, is the
  other half: the identical demo with no OTLP endpoint answers the same six cases
  and reports `L0`, so instrumentation stays optional.
- `scripts/timed_quickstart.sh` now registers the declaration, starts the demo with
  `TRACELAB_OTLP_URL`, and *fails the quickstart* if the finished run's graph is not
  complete — the promise is checked by the same script that times the ten minutes.
- The LangGraph example proves criterion 1 from the other direction:
  `tests/integration/test_langgraph_example.py` runs `examples/langgraph-agent`
  (a `StateGraph` traced by a real SDK exporter, protobuf on the wire) and asserts
  the same completeness over five components — including `lookup-order` as its own
  component and the writer parented to whichever lane supplied its input. Its
  sibling test proves the same agent without an endpoint stays `L0`. Skipped where
  `langgraph` is not installed: it is the example's dependency, not the server's.

Evidence (this branch): SQLite suite green including the new
`test_langgraph_example.py` (2 passed); PostgreSQL per file —
`test_otlp_ingest.py` 26, `test_targets_api.py` 44, `test_demo_agent_example.py` 11,
`test_langgraph_example.py` 4, `test_architecture_api.py` 10, `test_span_join.py` 9,
`test_runs_api.py` 30, `test_ingest_and_query.py` 22; quickstart 5/5 consecutive
passes at concurrency 3 (44–53 s), each printing `4 observed of 4 declared, 18 spans`.

Stage 5 (the dashboard) is also done: `apps/web/app/runs/[id]` draws the
architecture graph (missing / never-exercised / unexpected nodes and unobserved
edges are visually distinct, with the API's reasons listed beside it), and
`app/traces/[id]` gained an interactive waterfall whose span inspector shows the
span's stored input/output, attributes and mapping metadata. Verified by
typecheck plus server-rendering both components against a real quickstart run's
API payloads (complete graph, and a synthetic all-gaps report); `next build`
completion in the sandbox remains unverified for the known environment reason.

## Decisions taken at the start of the release

Recorded as decisions rather than omissions, in the style of `RELEASE-0.3.0.md`.

- **Ingestion speaks OTLP, not only the SDK's own wire format.** `/v1/ingest` stays
  exactly as it is — it is the SDK's contract and v0.1 parity is measured against
  it — and OTLP arrives beside it at the path OTel exporters expect. Two shapes,
  one storage model: OTLP is *translated* into the canonical trace/span rows, so
  the query and scoring paths do not learn a second vocabulary.
- **The attribute mapping is versioned and additive.** A stored span keeps the
  attributes it arrived with; the mapping records which version produced the
  derived fields. A GenAI attribute that v0.4.0 does not know is preserved under
  its own name, listed as unknown, and never dropped — an attribute we do not
  understand today is data someone will want tomorrow.
- **`traceparent` is generated by the run engine, per case, per attempt.** The
  parent is the target call itself, so the target's own spans hang off a parent
  that identifies the case. A retry gets a new trace id and the case records
  which one produced the result it kept.
- **Evidence levels are computed from what was observed, never asserted.** `L2`
  requires spans that TraceLab actually received for the case's trace id. A
  target whose README claims full tracing but sends nothing is `L0`, and that is
  the honest answer.
- **The architecture graph is derived, then compared.** Observed spans produce the
  graph; `targets.declared_components`/`declared_edges` provide the claim. The
  three interesting answers are *missing* (declared, never observed),
  *unexpected* (observed, not declared) and *never exercised* (declared, observed
  in another run but not this one).

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 1 | branch cut, tracker written | this document |
| 3 | `runs/architecture.py` (graph from spans, nearest-foreign-ancestor edges, three-way gap report), `spans.component_id` + migration `0007`, `GET /v1/runs/{id}/architecture`, API_DESIGN §16 | SQLite **433 passed / 153 skipped**; PostgreSQL: the new files green (10 integration, 9 unit, 26 OTLP); `tracelab-db check` 18 tables on both engines |
| 2 | `core/traceparent.py`, `runs/evidence.py`, correlation headers on both transports, `run_cases.trace_id` written per case, levels derived from observed spans, migration `0006` (index on `trace_id`) | SQLite **419 passed / 148 skipped**; PostgreSQL: every file green (`tests/unit` 245, plus 308 integration items across 13 files — the single-process run still cannot complete here, see the note in `RELEASE-0.3.0.md`); `tracelab-db check` 18 tables on both engines |
| 1 | `telemetry/otlp.py` (OTLP/JSON + OTLP/protobuf + gzip), `telemetry/semconv.py` (mapping 1.0.0), `POST /v1/ingest/otlp/v1/traces`, span kinds `memory`/`guardrail`/`handoff` plus product aliases, migration `0005` (`spans.attributes_meta`, widened `type_valid`) | SQLite **396 passed / 144 skipped**; the new files on PostgreSQL **51 passed**; `tracelab-db check` 18 tables upgrade/downgrade on both engines; 25 unit tests including a field-by-field comparison of the two encodings |
