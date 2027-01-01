# TraceLab

**Observe. Evaluate. Improve.**

Open-source LLM observability, evaluation and continuous reliability platform.
Trace every request your LLM application serves, score the answers, and stop
quality regressions before they reach users — self-hosted, MIT licensed.

[![CI](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml/badge.svg)](https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-0.3.0%20alpha-orange.svg)](./CHANGELOG.md)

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

The whole loop is a few function calls in Python, and the storage is plain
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
| **Dashboard** | Trace list and waterfall over the live API — Next.js, Tailwind and shadcn/ui. |
| **Self-hosted** | `docker compose up` or deploy to Vercel with any Postgres. No telemetry leaves your infrastructure. |

## Quickstart

Requires Python 3.11+ and Node.js 20+. Nothing else: the local stack runs on
SQLite unless you point it at Postgres.

```bash
git clone https://github.com/RAHAMNIabdelkaderseifelislem/tracelab.git
cd tracelab
make install          # backend/.venv + both Python packages + npm workspaces
make dev              # migrations, API :8787, worker, dashboard :3000
```

In a second terminal:

```bash
make example          # traces a fake support agent and scores it
open http://localhost:3000/traces
```

The dashboard lists the trace; clicking it opens the waterfall with the retrieval,
the two generations, the failing tool call and the scores.

`make dev` writes `.local/dev.env` with the endpoint, key and project, so any
process you start in that shell can send telemetry:

```bash
set -a; . .local/dev.env; set +a
python my_agent.py
```

### Evaluate a system you did not instrument

This is the v0.3.0 path, and it needs nothing from the SDK: point TraceLab at an
HTTP endpoint, give it a golden dataset, and read the result per case.

```bash
scripts/timed_quickstart.sh      # clone → finished run on the demo agent, timed
```

That script does the whole loop on `examples/demo-agent` — a four-agent system
(router → retriever → tool agent → writer) on a mock model, with a golden dataset
and eight switchable faults — and fails if it takes more than ten minutes. On a
clean container it takes about a minute.

By hand, it is four requests:

```bash
# 1. the target: how to call it, and how to read the reply
curl -X POST localhost:8787/v1/targets -H "authorization: Bearer $TRACELAB_API_KEY" -d '{
  "name": "demo-agent", "environment": "sandbox", "connectorKind": "http_json",
  "config": {"url": "http://127.0.0.1:8099/run", "method": "POST",
    "body": {"input": "{{input}}"},
    "response": {"outputPath": "$.output", "textPath": "$.output.text",
      "toolCallsPath": "$.toolCalls", "usagePath": "$.usage",
      "costPath": "$.costUsd", "stepsPath": "$.steps"}}}'

# 2. the dataset: JSONL or CSV, validated line by line, immutable once imported
curl -X POST localhost:8787/v1/datasets -H "authorization: Bearer $TRACELAB_API_KEY" \
  -d '{"name": "golden", "format": "jsonl", "content": "{\"input\": \"...\"}"}'

# 3. the run: a dataset version × a target version × a metric set
curl -X POST localhost:8787/v1/runs -H "authorization: Bearer $TRACELAB_API_KEY" -d '{
  "datasetVersionId": "dsv_...", "targetVersionId": "tgtv_...",
  "metrics": ["status.ok", "output.exact", "facts.covered", "tools.expected"],
  "concurrency": 3, "retries": 1}'

# 4. the evidence: every case, with every metric's verdict and reason
curl localhost:8787/v1/runs/run_.../cases -H "authorization: Bearer $TRACELAB_API_KEY"
```

Two things behave differently from what you may expect, on purpose:

- **A metric that cannot run is `null` with a reason, never `0`.** `facts.covered`
  on a case with no `expectedFacts` is *unavailable*; the run reports
  `measured 4/6, unavailable 2` rather than averaging in two zeros. A target that
  reveals no tool calls cannot be scored on `expectedTools` at all.
- **A target outside `sandbox` needs confirmation.** `POST /v1/runs` answers
  `400 confirmation_required` and repeats the warning; the same request with
  `"confirmSideEffects": true` proceeds, and the run records that it was confirmed.

The same four steps exist in the dashboard at `/evaluate`: describe the target (with
a **Test connection** button), paste a dataset, pick the metrics, start the run and
read the cases. Writes go through a server-side route (`app/api/eval/.../route.ts`)
that holds the project key, because a browser must never be given one.

Beyond the four steps, the v0.3.0 API answers four questions the wizard does not yet
ask, so they are backend-only (no proxy entry, no button):

```bash
# splits: dev/test/holdout/train, deterministic from a seed and the item's content
curl -X POST localhost:8787/v1/datasets/dst_.../versions/1/splits \
  -H "authorization: Bearer $TRACELAB_API_KEY" \
  -d '{"seed": "run-2026", "weights": {"dev": 0.2, "test": 0.4, "holdout": 0.4}}'
# then run only the holdout slice by adding "split": "holdout" to POST /v1/runs

# duplicates: reported with the line numbers that share a hash, never dropped
curl localhost:8787/v1/datasets/dst_.../versions/1/duplicates -H "authorization: Bearer $TRACELAB_API_KEY"

# promote: a failing production trace becomes a dataset item, with provenance
curl -X POST localhost:8787/v1/datasets/dst_.../promote \
  -H "authorization: Bearer $TRACELAB_API_KEY" -d '{"datasetVersionId": "dsv_...", "traceIds": ["trc_..."]}'
curl localhost:8787/v1/datasets/dst_.../lineage -H "authorization: Bearer $TRACELAB_API_KEY"

# pin the metric catalog: re-publishing a used version with new logic is a 409
curl -X POST localhost:8787/v1/metrics/versions -H "authorization: Bearer $TRACELAB_API_KEY" -d '{}'
```

Retrieval quality is measured, not inferred: give the target
`config.response.contextPath` and the dataset items an `expectedContext`, and
`retrieval.context_precision` / `retrieval.context_recall` score what the agent
actually retrieved. Without both, they report *unavailable with a reason* — a target
that cannot show its context has not been measured for retrieval.

Import scale is a tested property rather than a hope: `backend/scripts/bench_import.py`
imports 100,000 items and checks every line number and the digest (77 s on the
reference container, budget 300 s).

Run `POST /v1/targets/{id}/probe` before a dataset to find out whether the endpoint,
the credential or the response mapping is the problem — a failed probe is a `200`
with an error class, not an HTTP error.

### Docker, on Postgres

```bash
cp .env.example .env          # edit TRACELAB_BOOTSTRAP_API_KEY
docker compose up --build     # Postgres, API, worker, dashboard
```

`make up` is the same thing. The API applies migrations on start and provisions
the tenancy, so a fresh volume needs no manual step.

### Instrument an application (Python)

```python
import tracelab

tracelab.init(
    api_key=os.environ["TRACELAB_API_KEY"],
    endpoint="http://localhost:8787",
    project="default",
    environment="production",
)

def answer(question: str) -> str:
    with tracelab.trace("support-agent", input={"question": question}, tags=["prod"]) as trace:
        with tracelab.span("retrieve-policy", type="retriever") as span:
            docs = search_knowledge_base(question)
            span.set_output({"documents": len(docs)})

        with tracelab.generation("draft-answer", model="gpt-4o-mini") as gen:
            completion = call_model(question, docs)
            gen.set_usage(input=completion.usage.input, output=completion.usage.output)
            gen.set_output(completion.text)

        trace.score("groundedness", 1.0 if completion.grounded else 0.0)
        return completion.text
```

Nesting is automatic (contextvars), a failing span is recorded *and* re-raised,
and the SDK never raises into your application: telemetry that cannot be
delivered is dropped with a log line. Call `tracelab.flush()` in your shutdown
hook so buffered telemetry is delivered.

The full example lives in
[`examples/python-agent/agent.py`](./examples/python-agent/agent.py).

### Evaluate and gate (in-process, TypeScript)

There are two evaluation surfaces, and they answer different questions. The one above
is **black box**: TraceLab calls your HTTP endpoint and scores what comes back, which
works on a system you did not build. The one below is **in-process**: it ships with
the TypeScript packages and calls your function directly, which is the shorter loop
when the code is yours and you want a gate in CI.

The Python backend owns the black-box path (`/v1/targets`, `/v1/datasets`, `/v1/runs`,
and `/evaluate` in the dashboard). The in-process surface stays in TypeScript for now;
`/v1/eval-runs` does not exist in the Python API, and this snippet is not a description
of it.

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
backend/             Python API + worker (FastAPI, SQLAlchemy 2, Alembic)
sdk/python           Python SDK (tracelab)
shared/              Shared primitives: ids, clock, redaction, cost accounting
apps/web             Dashboard (Next.js, Tailwind, shadcn/ui)
tools/parity         The fixture and harness that pin Python to the TS reference
examples/python-agent  Runnable trace that the dashboard renders
packages/ apps/api/  The TypeScript prototype: the parity reference until v0.3.0
db/migrations        PostgreSQL schema of the prototype
docker/              Container builds
docs/                Concepts, ADRs, baseline, specification
```

## Documentation

Start here if you want to know what actually runs today:
[**docs/BASELINE.md**](./docs/BASELINE.md) separates verified behaviour from
designed-but-absent features, command by command.

- [Concepts](./docs/concepts.md) — traces, spans, scores and how they compose
- [Evaluators](./docs/evaluators.md) — every built-in evaluator and when to use it
- [API reference](./docs/api-reference.md) — endpoints, payloads, auth
- [Self-hosting](./docs/self-hosting.md) — Docker, Vercel, Postgres, secrets
- [Operator runbook](./docs/runbook.md) — backup/restore drill, upgrades, failure modes
- [Calibration corpus](./docs/calibration-corpus.md) — human-label collection flow replacing the synthetic seed
- [Release policy](./docs/release-policy.md) — the single `VERSION` source and tag rules
- [Product specification](./docs/PRODUCT_SPECIFICATION.md) — the authoritative requirements baseline (19 modules incl. **target evaluation**, acceptance criteria, verification method)
- [Architecture](./ARCHITECTURE.md) — how the pieces fit (modular monolith, module boundaries, lifecycles, deployment)
- [Database schema](./DATABASE_SCHEMA.md) — the 43-table design target, delivered per release (ADR-0028)
- [API design](./API_DESIGN.md) — endpoint contracts, error taxonomy, pagination
- [Security model](./SECURITY_MODEL.md) — authn/authz, secrets, tenancy isolation, threat model
- [**Parity**](./PARITY.md) — how the Python core is proven identical to the TypeScript reference
- [Architecture decision records](./docs/adr/README.md) — 30 decisions with rationale and trade-offs
- [Architecture review](./docs/ARCHITECTURE_REVIEW.md) — consistency findings, now closed; D-04…D-18 remain open
- [Roadmap](./ROADMAP.md) — the milestone plan with testable exit criteria (0.2 → 1.0)

## Status

`0.2.0` — the product backend is now Python/FastAPI, at parity with the
TypeScript prototype it replaces.

Verified on this tree: **97 backend tests on SQLite and on PostgreSQL**,
**9 SDK tests**, ruff and mypy strict clean across `backend/`, `sdk/` and
`shared/`, migrations upgrading, matching the models and downgrading on both
engines, and **parity holds** over 25 fixture steps against the TypeScript
reference. One command starts the stack, and
[`examples/python-agent`](./examples/python-agent/agent.py) puts a real trace in
the dashboard. The record is in [docs/BASELINE.md](./docs/BASELINE.md); the
comparison rules are in [PARITY.md](./PARITY.md).

The TypeScript API and SDK still ship, and the TypeScript API is **the parity
reference** for everything both implement — Python had to match its observable
behaviour rather than invent new behaviour. `0.3.0` is the MVP: the target registry,
golden datasets, the run engine and scoring live in the Python backend, with the
`/evaluate` wizard over them; what is still unbuilt (L2 span ingestion, the
architecture map, localisation) is listed in
[docs/RELEASE-0.3.0.md](./docs/RELEASE-0.3.0.md) and tracked in
[ROADMAP.md](./ROADMAP.md). Deliberately **not** in the 0.x line: alerting and
incidents, which move after 1.0 so their thresholds can be calibrated against the
fault-injection benchmark ([ADR-0029](./docs/adr/0029-alerts-and-incidents-after-1-0.md)).
The public API may still change before `1.0.0`.

## Contributing

Issues and pull requests are welcome — start with
[CONTRIBUTING.md](./CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md).

## Security

Never commit credentials. Report vulnerabilities privately per
[SECURITY.md](./SECURITY.md).

## License

[MIT](./LICENSE) © 2026 RAHMANI AbdElKader Seif El Islem
