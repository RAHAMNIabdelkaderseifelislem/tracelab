# Tracing: from black-box replies to observed spans (v0.4.0)

A run can be scored on what a target *replies*. Instrumented tracing adds what
the target *did*: the spans it emitted while answering, joined to the test case
that caused them. This document is the contract for that join — the levels, the
ingestion doors, the identity a span needs, and what happens to its attributes
and secrets on the way in.

## Evidence levels

Every case — and therefore every run — carries a level. The run's level is its
weakest case, so a run never claims more than its least observable case shows.

| Level | Meaning | Evidence |
| --- | --- | --- |
| **L0** | Black box | The reply text (and whatever transport facts exist). No tool calls, usage or spans were revealed. |
| **L1** | The reply is informative | The response envelope revealed tool calls, usage, context and/or steps (`docs/CONNECTORS.md` §1). |
| **L2** | Observed | Spans exist for the case's trace. The target's own account of its internals was recorded. |

Two subtleties worth knowing:

- **Reply level and level are reported separately** (`replyLevel` vs `level` on
  a case). An instrumented target that answers in prose is `L2`/`L0`: the spans
  are the strongest evidence there is, so they lift the level; the reply's own
  poverty is still visible.
- **Levels are recomputed on read.** Spans delivered after a run finished still
  count — an exporter that flushes late is describing the same run, and freezing
  `L0` at finish time would punish exactly the instrumentation the release
  exists to encourage.

## The join: one trace per case

For every test request TraceLab sends three headers:

| Header | Value |
| --- | --- |
| `traceparent` | W3C trace-context naming the case's trace (one trace id per case, **reused across attempts** so a retry's spans land in the same trace) |
| `tracelab-run-id` | the run |
| `tracelab-case-id` | the case within the run |

These three are **reserved**: a target configuration that tries to set them is
refused at registration, because a target that rewrote `traceparent` would
silently stop its own spans from joining the case.

To be observed, a target continues the `traceparent` it was given. Minting a
fresh trace id produces a perfectly good span tree attached to nothing — the
case stays L0 however instrumented the agent is. Both examples
(`examples/demo-agent`, `examples/langgraph-agent`) show the continuation:

```python
ctx = propagator.extract({"traceparent": headers.get("traceparent")})
with tracer.start_as_current_span("writer", context=ctx, ...):
    ...
```

## Ingestion: two doors, one storage model

| Door | Path | Who speaks it |
| --- | --- | --- |
| SDK | `POST /v1/ingest` | TraceLab's own SDKs (`examples/python-agent`) |
| OTLP | `POST /v1/ingest/otlp/v1/traces` | any OpenTelemetry exporter — JSON or protobuf, gzip tolerated |

Both require a project API key (`Authorization: Bearer …`) and write the same
trace/span rows; OTLP is *translated* into the canonical shape rather than
stored in a second vocabulary, so query, scoring and the architecture report
do not care which door a span arrived through.

The OTLP door answers in OTLP's vocabulary because its client is an exporter:
`200 {}` for full success, `200` with `partialSuccess` when part of a batch was
refused, `400` for a body that is not OTLP, `415` for an unsupported media type.

## Naming the component: declared architecture vs observed graph

A span says which component produced it with `tracelab.component.id`. (For
OpenTelemetry's own conventions, `gen_ai.agent.id` / `gen_ai.agent.name` are
accepted as that identity.) A span that declares neither is grouped under its
span name and flagged `inferred: true` — the graph includes it rather than
quietly dropping what it cannot attribute, but never presents a guess as a
declaration.

A target may declare its architecture at registration — components with kinds,
edges with relations. `GET /v1/runs/{id}/architecture` compares that
declaration with the graph built from observed spans (an edge is a
parent/child span relation between different components, attributed to the
nearest differently-named ancestor) and reports four distinct findings:

- **missing** — declared, never observed in this run or any earlier one;
- **never exercised** — observed in an earlier run of the same target, absent
  here (a coverage hole, not a lie);
- **unexpected** — observed here, not declared;
- **unobserved edges** — declared edges that never fired.

The report is `complete` only when all four are empty **and** the target
declares at least one component. A target that declares nothing cannot be
complete, however tidy its observed graph: there is nothing to check it
against. (Endpoint shape: `API_DESIGN.md` §16.)

One instrumentation subtlety, demonstrated by both examples: in a graph
framework, nodes execute as *siblings* under the run, so call-stack parentage
alone draws `router → writer` and hides who supplied the writer's input. The
producing lane parents the consumer's span to itself (the demo agent by
nesting, the LangGraph example by passing the span through state), so the tree
says who fed whom — which is what the declared `supplies` edges claim.

## Attribute mapping: versioned, and nothing dropped

OTLP spans are read by a versioned mapping (currently `1.0.0`). In order:

1. an explicit `tracelab.kind` wins;
2. else `gen_ai.operation.name` decides the kind (`chat` → `llm`,
   `execute_tool` → `tool`, `retrieval` → `retriever`, `invoke_agent` →
   `agent`, `embeddings` → `embedding`, `memory`/`guardrail`/`handoff` →
   themselves), with `model`/`retrieval`/`tool_call`/`guard`/`transfer`
   accepted as aliases;
3. else OpenInference's `openinference.span.kind`;
4. else inferred from the presence of a model or tool name; else `chain`.

Recognised GenAI attributes map onto TraceLab's fields (model, provider,
input/output messages, usage, cost via `tracelab.cost.usd`, tool calls,
retrieval documents, session/user ids). **Every attribute the mapping does not
understand is kept** in the span's stored attributes and listed in
`attributesMeta.unknown`; the mapping records its version, the recognised keys
and the kind source (`attributesMeta.kindSource`) on each span, so a stored
span always says how it was read. Nothing is paraphrased or dropped silently.

## Redaction

When server redaction is enabled (`settings.server_redaction`), secret-looking
values in trace/span input, output, metadata and attributes are replaced at
ingest — identically for both doors, so a payload posted through the SDK and
the same payload posted raw are stored the same way. The dashboard shows
stored values: it never has access to originals, and the span inspector says
so. Error messages are left alone, as they are in the SDK.

## Seeing it

- **Run page** (`/runs/{id}`): the architecture graph with gap states drawn
  distinctly, the report's reasons beside it, and per-case evidence levels
  linking to traces.
- **Trace page** (`/traces/{id}`): the waterfall; selecting a span opens its
  inspector — stored input/output, attributes, mapping metadata, usage,
  timing, error, and the component the span declared (`componentId`, absent
  when the span declared none).

## Examples

| Example | What it proves |
| --- | --- |
| `examples/demo-agent` | The loop with no dependencies: a stdlib-only OTLP/JSON sender; the full declared graph asserted end to end in `test_demo_agent_example.py`. |
| `examples/langgraph-agent` | The same loop from real tooling: a LangGraph `StateGraph` traced by the OpenTelemetry SDK exporter (protobuf), asserted in `test_langgraph_example.py`. |
| `examples/python-agent` | The SDK door (`/v1/ingest`) with scores. |

Tracing is optional in all three: without `TRACELAB_OTLP_URL` (or the SDK's
endpoint) the answers are identical and the run reports its reply level. That
is the first acceptance criterion of the release — instrumentation is an
enhancement to a working target, never a precondition.
