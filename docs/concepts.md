# Concepts

Four objects carry the whole model. Learn them once and the rest is detail.

## Trace

One end-to-end request through your application — a chat turn, a document
question, an agent run. A trace has an id (`trc_…`), a project, a name, a
timestamp, optional `sessionId` / `userId`, tags and metadata.

Traces are what you search, list and attach scores to.

## Span

A unit of work inside a trace. Span types:

| Type | Meaning |
| --- | --- |
| `llm` | A model call, carrying `model`, `provider`, `usage` and cost |
| `tool` | A function/tool invocation (search, database, HTTP) |
| `retriever` | Vector or keyword retrieval |
| `agent` | A planning/decision step |
| `chain` | A prompt chain or orchestration node |
| `embedding` | An embedding call |
| `event` | Anything else worth a timestamp |

Spans nest through `parentId`, with `level` cached for rendering. The root span
has `parentId: null`.

```ts
await tracelab.trace('agent-run', async (trace) => {
  await trace.span('retrieve', () => search(q));      // parentId = null (level 1)
  const gen = trace.generation('answer', { model });   // parentId = null (level 1)
  gen.end({ output, usage });
});
```

Sequential spans created with `generation()` nest under the most recently
opened unclosed span. For **concurrent** siblings, use `client.span()` /
`trace.span()`, which snapshot the parent instead of mutating the stack.

## Score

A measurement attached to a trace or a specific span.

- Value is always `0..1`, higher is better.
- `dataType` is `numeric`, `boolean` or `categorical`. Booleans are stored as
  `1`/`0` so aggregation still works.
- `source` is `api`, `evaluator` or `human` — so you can separate automated
  quality signals from human review.
- Scores are immutable events. Re-scoring creates a new row; the dashboard shows
  the history.

## EvalRun

The result of pushing a dataset through your application and scoring every case.

```
EvalRun
├── cases[]        each: input, expected?, output, latencyMs, costUsd, scores[]
└── summary        passRate, avgScore, totalCostUsd, p50/p95 latency
```

A case passes when the **mean of its evaluator scores** reaches the run's
`passThreshold` (default `0.5`). Per-evaluator verdicts are kept too, so you can
see which metric failed.

Runs are compared with `assertNoRegression(baseline, current)`, which reports:

- `passRateDelta` and `scoreDelta` against the baseline
- `regressedCases` — passed before, failing now
- `fixedCases` — failed before, passing now
- `regressedEvaluators` — a single metric degrading even if the average holds

## The loop

```
instrument ──► traces + scores ──► dashboard (what happened?)
     │                                    │
     └──► dataset ──► eval run ──► gate ──┘ (is it still good?)
                            │
                     fail the pull request
```
