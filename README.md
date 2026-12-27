# TraceLab

**Observe. Evaluate. Improve.**

Open-source LLM observability, evaluation and continuous reliability platform.
Trace every request your LLM application serves, score the answers, and stop
quality regressions before they reach users — self-hosted, MIT licensed.

[![CI](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml/badge.svg)](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-0.1.0%20alpha-orange.svg)](./CHANGELOG.md)

---

## Why TraceLab

An LLM feature is easy to demo and hard to keep reliable. The failure mode is
rarely an exception — it is a prompt change that quietly drops answer quality by
four percent, or a retrieval tweak that triples token spend.

Most teams end up with three disconnected tools: a tracer, a spreadsheet of eval
runs, and a code review process hoping someone notices. TraceLab makes those one
loop:

- **Observe** — spans for every model call, tool, retrieval and chain, with
  token usage and cost attached.
- **Evaluate** — deterministic metrics plus LLM-as-judge, run against a dataset.
- **Improve** — compare runs and fail the pull request when quality regresses.

The whole loop is a few function calls in TypeScript, and the storage is plain
Postgres you can inspect with `psql`.

## Features

| | |
| --- | --- |
| **Zero-config tracing** | `trace()` / `span()` / `generation()` with automatic nesting via `AsyncLocalStorage`. Nothing is exported unless you configure a transport. |
| **Secret redaction by default** | API keys, bearer tokens, cookies and passwords are scrubbed in-process *before* export. Prompt payloads never leak credentials. |
| **Cost accounting** | Per-span cost from a price book you control, with cache-token support. Unknown models report `null`, never a misleading `$0`. |
| **Deterministic evaluators** | `exact-match`, `contains`, `regex-match`, `json-schema`, `numeric-range`, `latency-budget`, `cost-budget`. |
| **LLM-as-judge** | Provider-agnostic: pass a function, keep your own client, gateway and caching. |
| **Regression gate** | `assertNoRegression()` turns "is this prompt better?" into a CI exit code. |
| **Dashboard** | Trace explorer with waterfall, quality signals, eval history. |
| **Self-hosted** | `docker compose up` or deploy to Vercel with any Postgres. No telemetry leaves your infrastructure. |

## Quickstart

Requires Node.js 20+.

```bash
git clone https://github.com/RAHAMNIabdelkaderseifelislem/tracelab.git
cd tracelab
npm install
npm run build
npm test
```

Start the API and the dashboard:

```bash
export TRACELAB_API_KEY="$(openssl rand -hex 32)"   # required by write endpoints
npm run dev:api     # http://localhost:8787
npm run dev:web     # http://localhost:3000
```

Run the end-to-end example, which traces a fake support agent, scores it and
prints the regression gate:

```bash
node examples/quickstart/index.mjs
```

### Instrument an application

```ts
import { TraceLab } from '@tracelab/sdk';

const tracelab = new TraceLab({
  projectId: 'production',
  apiKey: process.env.TRACELAB_API_KEY,
  baseUrl: 'http://localhost:8787',
  environment: 'production',
  release: process.env.GIT_SHA,
});

export async function answer(question: string) {
  return tracelab.trace('support-agent', async (trace) => {
    trace.setInput({ question });

    // Retrieval: a child span, closed automatically.
    const docs = await trace.span('retrieve-policy', () => searchKnowledgeBase(question));

    // A model call: opened explicitly so usage and cost can be attached.
    const generation = trace.generation('draft-answer', {
      model: 'gpt-4o-mini',
      provider: 'openai',
      input: { question, docs },
    });

    try {
      const completion = await callModel(question, docs);
      generation.end({ output: completion.text, usage: completion.usage });

      // Record quality on the trace so the dashboard can aggregate it.
      trace.score('groundedness', completion.grounded ? 1 : 0);
      return completion.text;
    } catch (error) {
      generation.error(error);
      throw error;
    }
  });
}
```

Process exit: call `await tracelab.shutdown()` (or `await tracelab.flush()`) in
your shutdown hook so buffered telemetry is delivered.

### Evaluate and gate

```ts
import { exactMatch, llmJudge, runEval, assertNoRegression, formatRegressionReport } from '@tracelab/evaluators';

const cases = [
  { id: 'q1', input: 'Capital of France?', expected: 'Paris' },
  { id: 'q2', input: 'Capital of Spain?', expected: 'Madrid' },
];

const run = await runEval({
  name: 'geography',
  cases,
  target: async ({ input }) => ({ output: await answer(String(input)) }),
  evaluators: [exactMatch()],
  concurrency: 4,
});

console.log(run.summary); // { total, passed, passRate, avgScore, p95LatencyMs, ... }

// In CI, against a stored baseline run:
const report = assertNoRegression(baseline, run, { maxPassRateDrop: 0.02 });
console.log(formatRegressionReport(report));
```

## Repository layout

```
packages/core        Domain model, zod schemas, redaction, pricing, statistics
packages/sdk         Instrumentation SDK (TypeScript)
packages/evaluators  Evaluators, eval runner, regression gate
apps/api             Ingestion + query API (Fastify)
apps/web             Dashboard (Next.js)
db/migrations        PostgreSQL schema
docker/              Container builds
examples/            Runnable end-to-end walkthroughs
docs/                Concepts, API reference, self-hosting
```

## Documentation

Start here if you want to know what actually runs today:
[**docs/BASELINE.md**](./docs/BASELINE.md) separates verified behaviour from
designed-but-absent features, command by command.

- [Concepts](./docs/concepts.md) — traces, spans, scores and how they compose
- [Evaluators](./docs/evaluators.md) — every built-in evaluator and when to use it
- [API reference](./docs/api-reference.md) — endpoints, payloads, auth
- [Self-hosting](./docs/self-hosting.md) — Docker, Vercel, Postgres, secrets
- [Product specification](./docs/PRODUCT_SPECIFICATION.md) — the authoritative requirements baseline (19 modules incl. **target evaluation**, acceptance criteria, verification method)
- [Architecture](./ARCHITECTURE.md) — how the pieces fit (modular monolith, module boundaries, lifecycles, deployment)
- [Database schema](./DATABASE_SCHEMA.md) — the 43-table design target, delivered per release (ADR-0028)
- [API design](./API_DESIGN.md) — endpoint contracts, error taxonomy, pagination
- [Security model](./SECURITY_MODEL.md) — authn/authz, secrets, tenancy isolation, threat model
- [Architecture decision records](./docs/adr/README.md) — 29 decisions with rationale and trade-offs
- [Architecture review](./docs/ARCHITECTURE_REVIEW.md) — consistency findings, now closed; D-04…D-18 remain open
- [Roadmap](./ROADMAP.md) — the milestone plan with testable exit criteria (0.2 → 1.0)

## Status

`0.1.0` — the observe → evaluate → gate loop works end to end in TypeScript and
is covered by tests. Verified on this tree: build, typecheck and lint clean, **142
hermetic tests**, **8 live-PostgreSQL tests**, **zero dependency advisories** — the
full record is in [docs/BASELINE.md](./docs/BASELINE.md).

The shipped implementation is a TypeScript prototype. The product backend is
Python/FastAPI, specified in [ARCHITECTURE.md](./ARCHITECTURE.md) and scheduled in
[ROADMAP.md](./ROADMAP.md), which reorders the work around **target evaluation**:
evaluate a running system as a black box first (v0.3.0, the MVP), then raise the
observability level with tracing (v0.4.0), then the metric catalog (v0.5.0),
fault localisation (v0.6.0) and the fault-injection benchmark plus regression gate
(v0.7.0).

Deliberately **not** in the 0.x line: alerting and incidents, which move after
1.0 so their thresholds can be calibrated against that benchmark
([ADR-0029](./docs/adr/0029-alerts-and-incidents-after-1-0.md)). The Python SDK,
the architecture map and multi-turn evaluation are planned as described in the
roadmap. The public API may still change before `1.0.0`.

## Contributing

Issues and pull requests are welcome — start with
[CONTRIBUTING.md](./CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md).

## Security

Never commit credentials. Report vulnerabilities privately per
[SECURITY.md](./SECURITY.md).

## License

[MIT](./LICENSE) © 2026 RAHMANI AbdElKader Seif El Islem
