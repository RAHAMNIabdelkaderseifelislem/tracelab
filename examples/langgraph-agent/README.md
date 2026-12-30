# LangGraph agent example

The same shape as the [demo agent](../demo-agent) — a router, two lanes, a
writer — but built as an actual LangGraph `StateGraph` and traced with a real
OpenTelemetry SDK exporter (OTLP/HTTP, protobuf on the wire). It exists to
prove the second acceptance criterion of v0.4.0 from the other direction: the
demo shows TraceLab accepts spans from a hand-rolled stdlib sender; this one
shows it accepts them from the tooling a real LangGraph service already has.

```
router ──► retriever ──────────────► writer
  │
  └────► order-agent ──► lookup_order ──► writer
```

## Run it

```bash
pip install -r requirements.txt

# Answers one question and exits (with tracing, if configured):
python serve.py --once "How long do refunds take?"

# Or as the HTTP target TraceLab calls:
python serve.py --port 8795
```

Node bodies are deterministic stand-ins, not model calls — the wiring is the
point, and a wiring example that needs an API key proves nothing on a fresh
clone. Replace a node's body with a real model call and the span around it
stays where it is.

## Tracing it (L2)

```bash
export TRACELAB_OTLP_URL="http://127.0.0.1:8787/v1/ingest/otlp/v1/traces"
export TRACELAB_API_KEY="tl_..."   # a project key, sent as a Bearer token
python serve.py --port 8795
```

`GET /health` reports which mode the server is in (`tracing.enabled`,
`tracing.endpoint`, `tracing.format`) so there is no guessing why no spans
arrived. Without the two variables the answers are byte-identical and runs
report **L0** — tracing is optional instrumentation, never a precondition.

Three details in `agent.py` are the whole integration:

1. **Continue the caller's trace.** The run root span is created with the
   extracted `traceparent` context, so the graph's spans join the trace
   TraceLab opened for the test case. Minting a fresh trace id would produce
   a beautiful tree attached to nothing.
2. **Name the component and the operation.** Every span carries
   `tracelab.component.id` (what the architecture graph groups by) and
   `gen_ai.operation.name` (`invoke_agent`, `retrieval`, `execute_tool`,
   `chat` — what decides the span kind). The writer adds
   `gen_ai.request.model` and `gen_ai.usage.*_tokens`.
3. **Parent the writer to its supplier.** Graph nodes execute as siblings
   under the run; call-stack parentage alone would draw `router → writer`
   and hide who fed whom. Each lane leaves its span in state and the writer
   parents its span to it, so the tree matches the declared `supplies`
   edges. (LangSmith-style run-tree instrumentation gets this for free.)

## Registering it as a target

The declared components are the graph, verbatim:

| id | kind | role |
| --- | --- | --- |
| `router` | `agent` | classifies the question and routes it |
| `retriever` | `retriever` | reads policy docs |
| `order-agent` | `agent` | calls `lookup_order` |
| `lookup-order` | `tool` | looks an order up |
| `writer` | `agent` | composes the answer |

Declared edges: `router → retriever`, `router → order-agent`,
`order-agent → lookup-order`, `retriever → writer`, `order-agent → writer`.

A policy question exercises `router → retriever → writer`; a question naming
an order (`A-1001`) exercises `router → order-agent → lookup-order → writer`.
[`golden.jsonl`](golden.jsonl) carries both kinds, which is what makes the
architecture report's `complete` verdict reachable: every declared component
observed, every declared edge observed, no gaps. Point a run at a dataset
with only policy questions and the report will — correctly — name
`order-agent` and `lookup-order` as never exercised rather than pretending
the graph was fully seen.

## Files

| file | what it is |
| --- | --- |
| `agent.py` | the graph, the nodes, the spans |
| `serve.py` | `POST /run` HTTP target + SDK exporter setup |
| `golden.jsonl` | four cases covering both lanes |
| `requirements.txt` | `langgraph` + the OpenTelemetry SDK/exporter |
