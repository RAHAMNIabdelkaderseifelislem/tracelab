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
| 6 | Scoring: port the deterministic evaluators, the retrieval evaluators and the model judge | PR-M07-02, PR-M07-03, PR-M07-04, PR-M07-06, PR-M07-07, PR-M19-11, PR-M19-18 | done (15 deterministic / structural metrics including `retrieval.context_precision` and `retrieval.context_recall`, plus `judge.groundedness`; 17 catalog entries) |
| 7 | UI wizard: add target, upload dataset, run, read results per case | PR-M15 (dashboard) | done (`/evaluate`; writes via an allow-listed server-side proxy so no key reaches the browser) |
| 8 | `examples/demo-agent`: router, retriever, tool agent, writer running on a mock model, with a golden dataset and switchable injected faults | PR-M19-24 (precursor) | done |
| 9 | Dataset splits: named splits, deterministic assignment from a seed, split-filtered runs | PR-M08-06, PR-M08-07 | done (`POST` / `GET` `/v1/datasets/{id}/versions/{n}/splits`; `RunCreate.split`) |
| 10 | Duplicate detection at import, trace promotion into a new dataset version, dataset lineage | PR-M08-08, PR-M08-09 | done (`/duplicates`, `/promote`, `/lineage`) |
| 11 | Metric catalog re-publish guard: a published metric version cannot change meaning | PR-M07-01 | done (`POST` / `GET` `/v1/metrics/versions`; 409 `evaluator_version_immutable`) |
| 12 | Import benchmark: 100,000 items inside budget | PR-M08-05 | done (`backend/scripts/bench_import.py`, 100,000 items in **77 s**, budget 300 s) |

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 1 | registry, credentials, connectors, probe, migration `0002` | SQLite 255 passed / 89 skipped; PostgreSQL 344 passed; `tracelab-db check` 17 tables on both |
| 2 | datasets, metric catalog, judge, run engine, datasets + runs API, migration `0003` | SQLite 333 passed / 118 skipped; PostgreSQL 451 passed; ruff and mypy clean on 52 files |
| 2 | the two bugs the Postgres leg found: lost counter increments under READ COMMITTED, and a session opened inside the closing transaction | `test_a_run_scores_every_case_and_reports_coverage[postgres]`, `test_a_cancellation_stops_scheduling...` |
| 3 | `examples/demo-agent` (four agents, mock model, eight faults), `golden.jsonl`, `scripts/timed_quickstart.sh` | clone → finished run in **47 s** (budget 600 s) on this container; `test_demo_agent_example.py` drives the real `serve.py` subprocess |
| 4 | the `/evaluate` wizard and its server-side proxy; nav entry and version badge | `tsc --noEmit` clean on the dashboard. **`next build` was not completed locally** — this container is too slow for it (>15 min without finishing) — so the build is verified by CI, not here. |
| 4 (blockers) | splits + split-filtered runs, duplicate report, promote, lineage, retrieval metrics, metric re-publish guard, migration `20261227_0004` | SQLite **357 passed / 130 skipped**; PostgreSQL **489 passed** (file by file — see the note below); `tracelab-db check` 18 tables upgrade/downgrade on both; `scripts/timed_quickstart.sh` **151 s** of a 600 s budget; `bench_import.py` **100,000 items in 77.1 s** of a 300 s budget (parse 1.5 s, store 74.9 s, verify 0.7 s) |

**How the Postgres leg was run.** The suite is backend-parametrised, so one run with
`TRACELAB_TEST_DATABASE_URL` set exercises every test twice — once on SQLite, once on
PostgreSQL. On this container the *whole suite in one process* cannot complete: its
`/tmp` is a 992 MB tmpfs that is already 100 % full, and pytest's capture files land
there and disappear mid-run (`FileNotFoundError` from `_pytest/capture.py`, hundreds of
spurious errors; the same tests pass one at a time). So the Postgres number above is
the sum of **per-file runs** — `tests/unit` in one process, then each
`tests/integration/test_*.py` in its own — every item executed, none skipped. CI runs
the suite in a single process on a normal filesystem, which is where an interference
bug between test modules would show up; that is exactly why this note is here rather
than a claim that the single process run was green.

## What is not done

- `next build` for the wizard: verified by typecheck only in this environment (see
  the table above). If CI fails, the wizard is the first suspect.
- L2 span ingestion (PR-M19-10); the architecture map and localisation
  (PR-M19-14…16, 21…26). Both stay recorded as gaps in
  `PRODUCT_SPECIFICATION.md` — L2 needs span-level capture in the run engine, which
  is a design change, not a column.
- The four items this release originally carried as gaps — splits/lineage/duplicates
  (PR-M08-06…09), retrieval evaluators (PR-M07-03), the catalogue re-publish guard
  (PR-M07-01) and the 100k import benchmark (PR-M08-05) — are **built in this
  release** (promises 9–12). They were release blockers, not v0.4 work.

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
- **v0.3.0 adds ten tables** (`credentials`, `targets`, `target_versions`,
  `datasets`, `dataset_versions`, `dataset_items`, `runs`, `run_cases`,
  `case_scores`, and `evaluator_versions` for the re-publish guard) and no others.
  ADR-0028 still holds: a table exists only once a release reads and writes it.
  Splits, duplicates, promotion and lineage needed columns, not tables — a split is
  a property of an item, a duplicate is a report about a version, and provenance is
  two nullable columns, so none of the four earned a join table.
- **Probing is not a run.** `POST /v1/targets/{id}/probe` answers 200 with
  `{ok: false, errorClass, message}` when the target is unreachable: the endpoint
  works, the probe is what failed, and the operator needs the class rather than a
  500.
