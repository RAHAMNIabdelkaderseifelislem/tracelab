# Contributing to TraceLab

Thanks for helping make LLM applications more reliable.

## Development setup

```bash
git clone https://github.com/RAHAMNIabdelkaderseifelislem/tracelab.git
cd tracelab
npm install
npm run build
npm test
```

Requirements: Node.js >= 20, npm >= 10.

## Repository layout

```
packages/core        Domain model, schemas, redaction, cost tables
packages/sdk         Instrumentation SDK (TypeScript)
packages/evaluators  Deterministic + LLM-as-judge evaluators, regression gates
apps/api             Ingestion + query API (Fastify)
apps/web             Dashboard (Next.js)
db/migrations        SQL schema
```

## Workflow

1. Open an issue describing the change (bug report or feature request template).
2. Branch from `main`: `feat/<slug>`, `fix/<slug>`, `docs/<slug>`.
3. Use Conventional Commits: `feat(sdk): batch export retries`.
4. Add or update tests. `npm test` and `npm run typecheck` must pass.
5. Open a pull request. CI must be green before review.

## Engineering rules

- **Never commit secrets.** Configuration arrives through environment variables.
- **Telemetry is opt-in and explicit** — nothing is exported unless you export it.
- Public API changes require a CHANGELOG entry.
- New evaluators must document their scoring scale. TraceLab standardises on
  `0..1`, higher is better.
