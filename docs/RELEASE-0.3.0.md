# Release 0.3.0 — targets, datasets and black-box runs

This is the release tracker. Every item the release promises appears here with
the specification requirement it satisfies and its current status, so "done" means
"the code, the test and the doc agree" and nothing is quietly dropped.

Status vocabulary: **done** (implemented, tested, documented), **staged** (in
progress on `feat/v0.3.0-targets`), **open** (not started).

## What the release promises

| # | Promise | Spec requirements | Status |
| --- | --- | --- | --- |
| 1 | Target registry: name, description, declared components and connections, environment, rate limit, timeout, budget | PR-M19-01, PR-M19-02, PR-M19-14 | done |
| 2 | Connectors behind one interface: OpenAI-compatible chat, generic HTTP with request template + JSONPath mapping, SSE streaming; test-connection button | PR-M19-04, PR-M19-05, PR-M19-06, PR-M19-03 | done (three transports, contract tests, `POST /v1/targets/{id}/probe`; the button lands with the wizard) |
| 3 | Security: credentials encrypted at rest with an environment key, write-only in the API, never in traces; SSRF blocked including redirects and DNS rebinding, with an explicit local-development allowlist | PR-M19-01, PR-M19-07, §9.5 | done |
| 4 | Golden datasets: JSONL and CSV upload, schema validation with line-level errors, immutable versions, fields `input`/`expected`/`expectedTools`/`expectedFacts`/`tags` | PR-M08-01, PR-M08-02, PR-M08-03, PR-M08-04, PR-M08-10 | done |
| 5 | Run engine: concurrency limit, retries, cancellation, cost cap, progress, incremental saving; side-effect warning and confirmation for non-sandbox targets | PR-M19-08, PR-M19-09, PR-M19-12, PR-M19-13, PR-M09-05 | done |
| 6 | Scoring: port the deterministic evaluators and the model judge | PR-M07-02, PR-M07-03, PR-M07-04, PR-M07-06, PR-M07-07, PR-M19-11, PR-M19-18 | done (13 deterministic metrics; retrieval evaluators of PR-M07-03 deferred to v0.4 — see the spec note) |
| 7 | UI wizard: add target, upload dataset, run, read results per case | PR-M15 (dashboard) | done (`/evaluate`; writes via an allow-listed server-side proxy so no key reaches the browser) |
| 8 | `examples/demo-agent`: router, retriever, tool agent, writer running on a mock model, with a golden dataset and switchable injected faults | PR-M19-24 (precursor) | done |

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 1 | registry, credentials, connectors, probe, migration `0002` | SQLite 255 passed / 89 skipped; PostgreSQL 344 passed; `tracelab-db check` 17 tables on both |
| 2 | datasets, metric catalog, judge, run engine, datasets + runs API, migration `0003` | SQLite 333 passed / 118 skipped; PostgreSQL 451 passed; ruff and mypy clean on 52 files |
| 2 | the two bugs the Postgres leg found: lost counter increments under READ COMMITTED, and a session opened inside the closing transaction | `test_a_run_scores_every_case_and_reports_coverage[postgres]`, `test_a_cancellation_stops_scheduling...` |
| 3 | `examples/demo-agent` (four agents, mock model, eight faults), `golden.jsonl`, `scripts/timed_quickstart.sh` | clone → finished run in **47 s** (budget 600 s) on this container; `test_demo_agent_example.py` drives the real `serve.py` subprocess |
| 4 | the `/evaluate` wizard and its server-side proxy; nav entry and version badge | `tsc --noEmit` clean on the dashboard. **`next build` was not completed locally** — this container is too slow for it (>15 min without finishing) — so the build is verified by CI, not here. |

## What is not done

- `next build` for the wizard: verified by typecheck only in this environment (see
  the table above). If CI fails, the wizard is the first suspect.
- Splits, trace promotion, duplicate detection and dataset lineage (PR-M08-06…09);
  retrieval evaluators (PR-M07-03); the catalog re-publish guard (PR-M07-01); the
  100k-item import benchmark (PR-M08-05); L2 span ingestion (PR-M19-10); the
  architecture map and localisation (PR-M19-14…16, 21…26). All are recorded as
  gaps in `PRODUCT_SPECIFICATION.md` rather than quietly deferred.

## Release acceptance criteria

1. **A new user goes from clone to a finished run on the demo agent in ten
   minutes.** Measured, not asserted: `scripts/timed_quickstart.sh` starts a timer
   before `git clone` and stops it when a run's results are readable, on a clean
   checkout with a cold cache. The number is recorded in `CHANGELOG.md` when the
   release is cut.
2. **SSRF and secret-leak tests pass.** `tests/unit/test_ssrf.py`,
   `tests/unit/test_crypto.py`, `tests/integration/test_connector_contract.py`
   (which includes a TLS test proving the name is presented while the socket is
   pinned to a validated address) and `tests/integration/test_credentials_api.py`
   (which scans stored rows and every response body for the plaintext).

## Decisions taken at the start of the release

Recorded because each one narrows the work, and a reviewer should be able to see
that they were decisions rather than omissions.

- **Credentials support two kinds.** `encrypted` (AES-256-GCM, key from
  `TRACELAB_SECRET_KEY`, bound to the row by associated data) and `env_ref` (the
  name of an environment variable the operator sets). The spec's PR-M19-01 said
  "a reference, never a secret value"; the brief for this release asked for
  encrypted-at-rest. Both exist, `kind` discriminates, and the CHECK constraint
  makes a half-and-half row impossible.
- **The judge speaks two wire protocols**, OpenAI-compatible chat and Anthropic
  Messages, because those are the two that cover the models a team is likely to
  point a judge at. Everything else is reachable through the OpenAI-compatible
  path, which vLLM, Ollama and most gateways implement.
- **v0.3.0 adds nine tables** (`credentials`, `targets`, `target_versions`,
  `datasets`, `dataset_versions`, `dataset_items`, `runs`, `run_cases`,
  `case_scores`) and no others. ADR-0028 still holds: a table exists only once a
  release reads and writes it.
- **Probing is not a run.** `POST /v1/targets/{id}/probe` answers 200 with
  `{ok: false, errorClass, message}` when the target is unreachable: the endpoint
  works, the probe is what failed, and the operator needs the class rather than a
  500.
