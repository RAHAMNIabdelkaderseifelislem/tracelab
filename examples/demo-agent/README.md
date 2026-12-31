# demo-agent

A four-agent system with a **mock model** and **switchable faults**, plus the golden
dataset that scores it. This is the example the quickstart uses, because it needs no
API key, no network, and no install step.

```bash
python serve.py                                  # http://127.0.0.1:8099
python serve.py --once "How long do refunds take?"   # one answer, on stdout
python serve.py --fault hallucinate               # a system that is confidently wrong
```

## What the system does

```
question ──► router ──┬─► retriever ──┐
                      ├─► order-agent ┼─► writer ──► answer
                      └─► (refuse) ───┘
```

| component | kind | what it does |
| --- | --- | --- |
| router | agent | sends the question to a lane; an order id beats keyword overlap |
| retriever | retriever | picks the policy document that shares a meaningful word with the question |
| order-agent | agent | calls the one tool, `lookup_order` |
| writer | agent | composes the answer from whichever lane ran |

That table is also the **declared architecture** the quickstart registers with the
target, and the span tree the agent emits when tracing is on has the same shape:
`router` wraps everything, `retriever` and `order-agent` hang off it, and `writer`
hangs off whichever of them produced the material. A graph the code does not have
would be a drawing, not a finding.

The model is deterministic on purpose: a golden dataset whose expected outputs
change between runs tests nothing. `demo-mock-1` counts tokens (whitespace split) so
`usage` and `costUsd` are real numbers, and reports `steps` so the run is **L1** —
the same shape a real system reports through a black-box HTTP surface.

## Tracing it (L2)

With two environment variables the demo reports what it did, and the run stops being
a black box:

```bash
TRACELAB_OTLP_URL=http://127.0.0.1:8787/v1/ingest/otlp/v1/traces \
TRACELAB_API_KEY=$TRACELAB_API_KEY \
python serve.py
```

Every request then opens a span tree under the `traceparent` TraceLab sent with the
test case, which is what joins the spans to the case:

```
router (agent)                       demo.lane=policy
└── retriever (retriever)            tracelab.context.documents=[...]
    └── writer (llm)                 gen_ai.request.model, gen_ai.output.messages
```

and the order lane emits `router → order-agent → lookup_order`, with `writer` under
`order-agent`. `GET /health` says whether it is tracing; `TRACELAB_OTLP_URL` unset
means no spans at all, the run stays **L0/L1**, and everything else works — which is
the point: instrumentation is optional, and a target without it is still a target.

`tracing.py` is deliberately stdlib-only and small enough to read in one sitting: it
continues the caller's trace id, names the component on every span, and emits real
OTLP/JSON. It retries the codes OTLP says to retry (`429`, `502`, `503`, `504`) and
drops the rest, like an exporter, because retrying a bad key forever is a load
problem, not resilience. Any OpenTelemetry SDK does the same job with more features;
this exists so the example proves the loop without an install step.

## The faults

Faults are the second half of the demo. A golden dataset that always passes teaches
nothing.

| fault | what it looks like | what should catch it |
| --- | --- | --- |
| `none` | the healthy system | everything passes |
| `hallucinate` | "90 days" instead of "30 days" — confident, plausible, wrong | `output.exact`, `output.contains`, `facts.covered`; diagnosis: `wrong_answer` |
| `drop_tool` | the tool call never happens, the writer answers anyway | `tools.expected`; diagnosis: `missing_tool_call` |
| `bad_retrieval` | the shipping policy answers every question | retrieval metrics; diagnosis: `retrieval_miss` |
| `loop` | the order agent repeats one lookup four times | `trajectory.loops`, `tools.redundant`; diagnosis: `loop` |
| `bad_tool_args` | the order agent looks up A-9999 whatever was asked | `tools.arguments`; diagnosis: `bad_tool_arguments` |
| `tool_error` | the order lookup raises inside its span | the span's error status; diagnosis: `tool_exception` |
| `no_documents` | retrieval returns nothing for a question that has an answer | `facts.covered`; diagnosis: `empty_retrieval` |
| `guardrail` | an output guardrail blocks the reply | the guardrail span's block decision; diagnosis: `guardrail_block` |
| `slow` | every hop adds 600ms, answers stay correct | `latency.budget`; diagnosis: `slow` |
| `flaky` | every second request answers 500 | retries, then `status.ok` |
| `timeout` | the request sleeps past any sane timeout | `status.ok` with `errorClass: timeout`; diagnosis: `timeout` |
| `bad_json` | the reply is HTML | `status.ok` with `errorClass: invalid_json`; diagnosis: `invalid_json` |
| `auth` | the reply is 401 and is **not** retried | `status.ok` with `errorClass: auth_failed`; diagnosis: `auth_failed` (`target.auth`) |
| `rate_limit` | every request answers 429 with a Retry-After | `status.ok` with `errorClass: rate_limited`; diagnosis: `rate_limited` |
| `empty_response` | a well-formed 200 with no text in it | diagnosis: `empty_response` (`target.response`) |

Run a case under any fault and open the run page's **Failure diagnosis**
panel: each fault above is named there with its suspect and its evidence.

Switch at runtime, so a run can be poisoned mid-flight:

```bash
curl -X POST localhost:8099/faults -d '{"fault": "hallucinate"}'
curl localhost:8099/faults          # the list, and what is active
```

`quality` faults change the answer while the transport stays perfect — those are the
interesting ones, because the run reports `succeeded` with `failedCases > 0`. That
distinction is the whole point of separating "the target did not answer" from "the
target answered badly".

## The golden dataset

`golden.jsonl`, six rows, one per behaviour worth protecting:

| line | question | checks |
| --- | --- | --- |
| 1 | refunds | `expectedFacts: ["30 days"]` — the hallucination canary |
| 2 | delivery time | two facts, so `facts.covered` can score partially |
| 3 | pricing | a second document, so retrieval cannot be hardcoded |
| 4 | order `A-1001` | `expectedTools: ["lookup_order"]` |
| 5 | order `A-9999` | a tool that finds nothing is a normal outcome, not an error |
| 6 | bitcoin | the refusal: "I do not have that information." is the correct answer |

Rows 5 and 6 deliberately declare no facts or tools, which is why the coverage
report says `facts.covered 4/6 measured, 2 unavailable` rather than inventing two
zeros. A metric that could not run says so.

## Wiring it up by hand

```bash
# 1. the target
curl -X POST localhost:8787/v1/targets -H "authorization: Bearer $TRACELAB_API_KEY" -d '{
  "name": "demo-agent", "environment": "sandbox", "connectorKind": "http_json",
  "config": {"url": "http://127.0.0.1:8099/run", "method": "POST",
    "body": {"input": "{{input}}"},
    "response": {"outputPath": "$.output", "textPath": "$.output.text",
      "toolCallsPath": "$.toolCalls", "usagePath": "$.usage",
      "costPath": "$.costUsd", "stepsPath": "$.steps"}}}'

# 2. the dataset            (content is the JSONL above, escaped)
curl -X POST localhost:8787/v1/datasets -H "authorization: Bearer $TRACELAB_API_KEY" \
  -d '{"name": "demo-golden", "format": "jsonl", "content": "..."}'

# 3. the run                (ids from the two responses)
curl -X POST localhost:8787/v1/runs -H "authorization: Bearer $TRACELAB_API_KEY" -d '{
  "datasetVersionId": "dsv_...", "targetVersionId": "tgtv_...",
  "metrics": ["status.ok","output.exact","facts.covered","tools.expected"],
  "concurrency": 3, "retries": 1}'

# 4. the result
curl localhost:8787/v1/runs/run_.../cases -H "authorization: Bearer $TRACELAB_API_KEY"
```

A local target is a private address, so the API needs
`TRACELAB_ALLOW_PRIVATE_TARGETS=1` — the explicit allowlist that exists for exactly
this case. Without it the target is refused, which is the SSRF guard doing its job.

Or let the repository do all of it, timed:
`scripts/timed_quickstart.sh` (clone → finished run, fails if it takes over ten
minutes).

## Serving contract

`POST /run` accepts `{"input": "..."}` and answers the fields an `http_json` target
maps:

```json
{
  "output": {"text": "Refunds are available within 30 days of purchase."},
  "toolCalls": [{"name": "lookup_order", "arguments": {"order_id": "A-1001"}}],
  "usage": {"input": 13, "output": 9},
  "costUsd": 0.000049,
  "steps": 2,
  "demo": {"faultNotes": []}
}
```

Without `TRACELAB_OTLP_URL` nothing is claimed about internals, so the run is **L1**
— the reply carries tool calls and usage, and no span pretends otherwise. Set it and
the same run is **L2**, with each case joined to its spans by the trace id the engine
put in `traceparent`.
