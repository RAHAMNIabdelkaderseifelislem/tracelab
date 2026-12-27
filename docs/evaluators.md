# Evaluators

Every evaluator implements one interface:

```ts
interface Evaluator {
  id: string;
  name: string;
  kind: 'deterministic' | 'model-graded' | 'statistical';
  evaluate(ctx: EvalContext): EvalOutcome | Promise<EvalOutcome>;
}

interface EvalContext {
  input: unknown;
  expected?: unknown;
  output: unknown;
  metadata?: Record<string, unknown>;
  latencyMs?: number;
  costUsd?: number;
}

interface EvalOutcome {
  score: number;    // 0..1, higher is better
  passed: boolean;
  reason?: string;  // shown in the dashboard and CI logs
}
```

## Deterministic

Cheap, reproducible, safe to run on every commit.

| Factory | What it checks | Notes |
| --- | --- | --- |
| `exactMatch({ caseSensitive?, ignorePunctuation? })` | Output equals `expected` | Whitespace-normalised by default |
| `contains({ requireAll? })` | Output contains the expected substring(s) | `expected` may be an array; scores by coverage |
| `regexMatch(pattern, { flags? })` | Output matches a regex | Useful for format contracts |
| `jsonSchema(schema)` | Output is valid JSON matching a schema | Draft 2020-12 via Ajv; reports the failing path |
| `numericRange({ min?, max?, fromMetadata? })` | A number is inside a range | Can read the number from metadata instead of text |

## Statistical

| Factory | What it checks |
| --- | --- |
| `latencyBudget(maxMs)` | Latency inside budget; degrades linearly, not a cliff |
| `costBudget(maxUsd)` | Same model, for spend. Handles a zero budget |

Both fail when the measurement is missing, rather than silently passing.

## Model-graded

```ts
import { llmJudge } from '@tracelab/evaluators';

const judge = llmJudge({
  model: 'gpt-4o-mini',
  rubric: 'Is the answer factually supported by the reference? 0 = invented, 10 = fully supported.',
  judge: async ({ prompt }) => callYourModel(prompt),   // returns text
  scale: 10,           // default 10
  passThreshold: 0.6,  // on the normalised 0..1 score
});
```

TraceLab does not bundle a provider client — you supply `judge`, so your own
gateway, cache, retries and tracing apply. The reply is parsed tolerantly:
JSON (`{"score": 8, "reason": "…"}`), labelled (`Score: 8`), ratios (`4/5`), or
a bare first number. Unparseable replies score 0 with the raw text attached.

**Guidance:** pair a judge with deterministic checks. A judge is a signal, not a
source of truth; a flaky judge that gates CI will be disabled by your team within
a week.

## Using several at once

```ts
const run = await runEval({
  name: 'support-regression',
  cases,
  target: async ({ input }) => ({ output: await answer(String(input)) }),
  evaluators: [
    exactMatch(),
    jsonSchema(answerSchema),
    costBudget(0.01),
    llmJudge({ model: 'gpt-4o-mini', rubric: '…', judge }),
  ],
  passThreshold: 0.75, // case mean must clear this
  concurrency: 4,
});
```

A case's score is the mean of its evaluator scores. A throwing evaluator is
recorded as a failed score with the message, and never aborts the run.

## Writing your own

```ts
import type { Evaluator } from '@tracelab/evaluators';

export const noApologyForValidAnswers: Evaluator = {
  id: 'ev_no_apology',
  name: 'no-apology',
  kind: 'deterministic',
  description: 'The assistant should not apologise when it answered correctly.',
  evaluate({ output }) {
    const text = String(output).toLowerCase();
    const apologised = /^(sorry|i apologise|unfortunately)/.test(text.trim());
    return {
      score: apologised ? 0 : 1,
      passed: !apologised,
      reason: apologised ? 'starts with an apology' : 'no apology prefix',
    };
  },
};
```

Rules: return `0..1`, never throw for a *bad output* (only for a broken
evaluator), and put the reason in the reason field — future-you will be reading
it in a CI log at midnight.
