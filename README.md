# TraceLab

**Observe. Evaluate. Improve.**

Open-source LLM observability, evaluation and continuous reliability platform.
Trace every request your LLM application serves, score the answers, and stop
quality regressions before they reach users — self-hosted, MIT licensed.

[![CI](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml/badge.svg)](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-0.2.0%20alpha-orange.svg)](./CHANGELOG.md)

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

## Two implementations, one product

| | What it is | State |
| --- | --- | --- |
| **v0.2.0 — Python backend** (`backend/`) | Evaluation-first API: register a target, upload a golden dataset, run it, read ranked evidence-linked findings. | **New.** Does not ingest traces yet. |
| **v0.1.0 — TypeScript reference** (`apps/`, `packages/`) | Tracing loop: SDK, evaluators, regression gate, Fastify API, Next.js dashboard. | Running, published, and the acceptance test for the port. |

They do not talk to each other: there is no compatibility shim (ADR-0018). The
dashboard still runs on the v0.1 API. [ROADMAP.md](./ROADMAP.md) says exactly
which exit criteria v0.2.0 met and which it did not.

## Quickstart — evaluate an agent (v0.2.0, Python)

Requires Python 3.11+ and a PostgreSQL 14+ you can reach. Five commands:

```bash
cd backend && pip install -e '.[dev]'                       # 1. install
export TRACELAB_DATABASE_URL=postgresql+psycopg://you@127.0.0.1:5432/tracelab
alembic upgrade head                                        # 2. create the schema
python -m tracelab.cli bootstrap                            # 3. one API key, printed once
python -m tracelab.api                                      # 4. http://localhost:8787/docs
```

Then register a target, a dataset and a run (5):

```bash
export K=tl_live_...                                        # the key from step 3
curl -s localhost:8787/v1/targets -H "authorization: Bearer $K" \
  -H 'content-type: application/json' \
  -d '{"name":"my-agent","endpointUrl":"https://my-agent.test/run"}'
# POST /v1/targets/{id}/probe  -> observes L0 or L1 (a declaration is never trusted)
# POST /v1/datasets, POST /v1/datasets/{id}/versions  -> an immutable golden set
# POST /v1/runs                -> runs it inline and returns the report
```

What comes back is the point of the release: per case `pass` / `fail` / `error` /
**`unknown`**, a metric coverage table, caveats that name what could not be
measured and why, and up to three ranked hypotheses per failing case, each tied
to recorded evidence. A metric that needs metadata the target did not return is
`null` with a reason — never `0`, never a pass.

The target contract is one HTTP POST: `{"caseId", "input", "metadata"}` in,
`{"output"}` (plus optional `usage` / `toolCalls` / `steps` for L1) out.

## Quickstart — trace an LLM application (v0.1.0, TypeScript)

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
backend/             Python API (v0.2.0): FastAPI, SQLAlchemy, Alembic, evaluation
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

- [Concepts](./docs/concepts.md) — traces, spans, scores and how they compose
- [Evaluators](./docs/evaluators.md) — every built-in evaluator and when to use it
- [API reference](./docs/api-reference.md) — endpoints, payloads, auth
- [Self-hosting](./docs/self-hosting.md) — Docker, Vercel, Postgres, secrets
- [Product specification](./docs/PRODUCT_SPECIFICATION.md) — the authoritative requirements baseline (18 modules, acceptance criteria, milestones)
- [Architecture](./ARCHITECTURE.md) — how the pieces fit (modular monolith, module boundaries, lifecycles, deployment)
- [Database schema](./DATABASE_SCHEMA.md) — 40 tables, constraints, indexes, retention
- [API design](./API_DESIGN.md) — endpoint contracts, error taxonomy, pagination
- [Security model](./SECURITY_MODEL.md) — authn/authz, secrets, tenancy isolation, threat model
- [Architecture decision records](./docs/adr/README.md) — 28 decisions with rationale and trade-offs
- [Architecture review](./docs/ARCHITECTURE_REVIEW.md) — consistency findings and open decisions
- [Roadmap](./ROADMAP.md) — what lands before v1.0.0, with v0.2.0's met and unmet exit criteria
- [Backend development](./backend/README.md) — running the Python API, tests and migrations

## Status

`0.2.0` — an **evaluation-first Python backend** exists and is tested: tenancy,
targets, datasets, runs, a 10-metric catalog, observability levels, and ranked
evidence-linked diagnosis, behind a FastAPI API with a generated contract.

What is deliberately missing in this release, and stated in
`GET /v1/meta/capabilities` rather than in a footnote:

- trace ingestion and the Python SDK (v0.3.0) — the v0.1 TypeScript SDK still
  does that job;
- a background worker: runs execute inline and are capped at 500 cases
  ([ADR-0028](./docs/adr/0028-inline-run-execution.md));
- the dashboard on the new API, gates, alerts and multi-user auth.

The v0.1.0 TypeScript implementation remains the running tracing product and the
oracle the Python port is measured against. Both are pre-1.0 and their APIs may
change; see the [roadmap](./ROADMAP.md).

## Contributing

Issues and pull requests are welcome — start with
[CONTRIBUTING.md](./CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md).

## Security

Never commit credentials. Report vulnerabilities privately per
[SECURITY.md](./SECURITY.md).

## License

[MIT](./LICENSE) © 2026 RAHMANI AbdElKader Seif El Islem
