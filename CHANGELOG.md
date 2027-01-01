# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

Per-release notes live in `docs/RELEASE-<version>.md`; the sections below
accumulate what shipped since the last cut.

### Added (v0.8.1 — alerts, annotation, retrieval, release hygiene)

- **Alert rules with signed webhook delivery (#7).** Threshold rules over
  project windows (error rate, p95 latency, spend, score averages) fire
  idempotently once per window to a webhook carrying an HMAC-SHA256
  signature over the exact payload bytes, with bounded retries (3) and a
  delivery ledger. Secrets are sealed at rest and shown once. Dashboard:
  Settings → Alerts (CRUD, test-fire, deliveries); semantics in
  `docs/alerts.md`. Rules also evaluate automatically when runs finish.
- **Human annotation queue (#9).** `/annotate` works a run's cases one at
  a time, filtered by dataset tag (now carried on the case wire) and
  stored-score threshold, with numeric/boolean/categorical scoring,
  comments, reviewer attribution from the signed-in member, an agreement
  summary, and keyboard-first navigation (j/k/s/p/f) — writes go through
  the existing labels endpoint as `source: 'human'` scores.
- **Run-to-run diff view (#4).** `/runs/compare` renders pass rate, mean
  score, p95 latency and cost deltas, per-case pass→fail/fail→pass
  transitions with trace links, and evaluator drift — computed by core's
  `compareEvalRuns`, the same comparison the CI gate uses. Disjoint case
  sets are named with an explicit zero-overlap warning.
- **Retrieval metrics in TypeScript (#5).** `contextPrecision` /
  `contextRecall` pure functions and the `groundedness` LLM-judge preset
  (citation rubric, `metadata.retrievedContexts` shape documented on
  `EvalContext`) land in `@tracelab/evaluators` — superseding PR #19,
  whose branch was never merged. The Python text-containment retrieval
  metrics and `judge.groundedness` rubric predate this release.
- **Prompt render endpoint (#38).** `POST /v1/prompts/{id}/render` renders
  a pinned/aliased version with request variables; incomplete variables
  return `409` with the missing names.
- **Operator runbook (#12, `docs/runbook.md`).** Backup/restore with a
  rehearsed drill, minor-upgrade procedure, sizing guidance, and failure
  playbooks (store loss, key rotation/loss, disk pressure, failed
  migrations). Linked from README and the self-hosting guide.

### Fixed (post-v0.8.1 hardening review)

- **Alert webhook delivery pins its validated addresses.** Delivery
  resolved the webhook hostname for the SSRF check and then resolved it
  again when dialling — a DNS-rebinding window between validation and
  connect. It now dials exactly the addresses the guard returned
  (sharing the connector transport, name presented in Host/SNI,
  redirects unfollowed), with a regression test proving delivery to a
  hostname that does not resolve at dial time.

### Changed (v0.8.1)

- **CORS defaults are restrictive (#30).** Default origins are the local
  dashboard origins only; a wildcard is an explicit operator opt-in via
  `TRACELAB_CORS_ALLOW_ORIGINS` (documented in the self-hosting guide).
  All API verbs are allowed cross-origin when origins are configured,
  with preflight tests for DELETE/PATCH.
- **One version source of truth (#31).** The root `VERSION` file governs
  every artifact (npm root/workspaces + lockfile, all three
  `pyproject.toml`s, Python/TS version constants — previously drifted
  across 0.1.0–0.8.0). `tools/check_versions.py` enforces it in CI and
  in the release workflow against the tag. Policy: `docs/release-policy.md`.
- **GitHub Actions are SHA-pinned (#33).** Every `uses:` carries the full
  commit SHA with the version as a trailing comment; Dependabot's
  `github-actions` ecosystem keeps pins current, and
  `tools/check_action_pins.py` fails CI on any floating ref.
- **Benchmark freeze discipline (#39, #34, #36).** The frozen corpus now
  carries a hash manifest CI verifies before accepting results changes
  (corpus and results never change in one commit); golden tool-fault
  items record `expectedToolCalls` so `bad_tool_args` is attributable;
  the harness emits a judge-mode block (stub transport in CI) beside the
  rules columns. Frozen rerun: rules holdout+tune 100% top-1 kind and
  component, 0% FPR — both v0.7.0 misses closed.
- **Shared redaction corpus (#11).** `shared/redaction-corpus.json` pins
  25 credential-shape vectors (provider keys, JWTs, auth headers,
  connection strings, cards, benign lookalikes) against every scrubber —
  shared storage policy (Python + TS, byte-identical), attributor
  evidence redaction, and the `pii_leak` metric — with divergences
  recorded in the corpus. Corpus-first also extended all pattern sets
  (`github_pat_`, connection-string passwords, attributor provider shapes).
- **Human calibration collection (#37).** `collect_calibration.py`
  exports a provenance-stamped human corpus from labels-endpoint data
  (production pairing rules, recomputed κ); `docs/calibration-corpus.md`
  documents the flow. The in-repo corpus remains the disclosed synthetic
  seed until the first human freeze — it is not relabelled.

### Fixed (v0.8.1)

- **Diagnosis attribution (#35).** `missing_tool_call` now prefers the
  deepest agent span owning the tool boundary over the delegating router
  parent, closing the v0.7.0 component-localisation miss (was 0%).

### Erratum (v0.8.1)

- **Tag `v0.5.0` moved (#32).** The tag pointed at `8f9cdb8`, a
  pre-squash commit that never landed on `main`; the release shipped
  from `1d68e72`. The tag now points at `1d68e72`. Going forward, tags
  are annotated, point at squash-merged `main` commits, and move only
  via a documented erratum like this one (`docs/release-policy.md`).

### Added (v0.8.0 — multi-turn, safety and users, `docs/RELEASE-0.8.0.md`)

- **Login, roles, project keys, audit log (ADR-0031).** Org members sign
  in with email + password (PBKDF2) and receive hashed server-side
  sessions; project API keys carry a role (HTTP-minted default viewer)
  with rotate/revoke lifecycle; a central route × role matrix
  (`api/rbac.py`) is enforced by an ASGI guard before body validation and
  asserted exhaustively against the OpenAPI surface in tests. Every
  successful mutation writes exactly one audit event in the handler's own
  transaction, attributable to a member, exportable (JSONL/CSV).
- **Retention settings with dry run.** Per-project keep-N-days windows
  for traces and runs; `POST /v1/retention/dry-run` counts deletable rows
  per table without deleting; apply deletes children-first and is itself
  audit-logged. Audit events are never deletion targets.
- **Multi-turn scenarios.** Conversation-shaped inputs (`messages`,
  `userTurns`, `sessionId`, `userGoal`) run under a bounded simulated
  user (scripted or LLM, hard-capped, config on the run). Connectors gain
  `{{messages}}`/`{{sessionId}}`/`{{lastUser}}` templates and a
  `tracelab-session-id` header. Cases store session + transcript;
  per-turn deterministic scores (`turn_index`) sit beside the
  conversation-level rows (NULL) every gate/comparison reads.
- **MCP connector.** Model Context Protocol tool servers over Streamable
  HTTP (`initialize` → `tools/call`); tool errors are results, JSON-RPC
  errors map onto the standard error classes.
- **Adversarial packs (ADR-0032).** Built-in prompt-injection,
  tool-misuse and data-exfiltration packs materialise into ordinary
  datasets; the run engine refuses adversarial-tagged cases against
  targets no admin has authorised. Diagnosis gains `prompt_injection`
  and `data_leak` kinds; the demo agent's new `injection` fault plants
  the weakness the packs detect.
- **Web UI.** `/login` and a settings area (account, members, retention,
  adversarial packs + target authorisation); the evaluate wizard gains
  the MCP connector kind.

### Added (v0.7.0 — fault-injection benchmark and regression gate, `docs/RELEASE-0.7.0.md`)

- **Fault-injection benchmark.** `tools/benchmark/` runs 16 labelled
  faults crossed with the 6-item golden set (tune/held-out split frozen
  in the corpus before the gate existed) plus clean controls, and
  scores top-1/top-3 localisation and false positives for rules-only,
  model-only and both modes — model modes report `unavailable` when no
  judge is configured, never a stub. Published as measured in
  `docs/benchmarks/v0.7.0-results.{json,md}`: rules mode held-out
  top-1 kind **100%** (26/26), top-1 component 96%, false-positive
  rate **0%**; overall top-1 kind 98% (54/55), with the two misses
  documented rather than tuned away. One command reproduces it:
  `python tools/benchmark/run_benchmark.py`.
- **Baselines and run comparison** (migration `0011`). Promote a run to
  a per-project named baseline (`POST /v1/baselines`, unique names,
  resolve by `?name=`), and compare any two runs live:
  `GET /v1/runs/{id}/comparison?baseline={runId}` returns metric deltas,
  per-case transitions (newly failing/fixed/still…), the observed
  architecture diff, and cross-run localisation — a metric failing
  nearly everywhere against a quiet baseline is *systematic*
  (component `target`), an isolated failure is *case-specific*
  (component `dataset_item`), with different components and wording.
- **Prompt/config registry** (roadmap M10, migration `0012`):
  `prompts`, immutable `prompt_versions`, movable `prompt_aliases`,
  `config_versions` — register, version, alias and resolve endpoints,
  project-scoped. The registry stores and versions; consumers
  interpret. Code-shipped system prompts keep their version constants
  in score provenance.
- **`tracelab gate` CLI.** Baseline vs candidate → verdict with
  process exit codes: `pass` 0, `regression` 1, `inconclusive` 2
  (undersized data is never a quiet pass), gate error 3. Two triggers:
  per-metric drop beyond `--max-drop 0.05` (both sides measured at
  least `--min-measured 3`) and systematic localisation regardless of
  drop size. Human summary on stdout, deterministic JSON and
  self-contained HTML reports. Example dispatch/schedule GitHub
  Actions workflow in `examples/gate-regression/` with a recorded
  end-to-end run (seeded regression blocks, fix unblocks), and
  `docs/GATE.md` documenting the scheduled gate as the pre-1.0
  alerting primitive (ADR-0029).
- **Calibration in CI.** `backend/scripts/check_calibration.py`
  computes Cohen's κ (the production implementation) over a committed,
  disclosed synthetic reference corpus and fails below κ 0.60; plus a
  test pinning the judge-determinism invariant: `model_graded` scores
  carry model/prompt-version/params/parsing provenance, and
  deterministic results are byte-identical with the judge present,
  absent, and deleted.

### Fixed (v0.7.0)

- **Timestamp defaults missing from migrations 0009/0010.** `human_labels`
  and the diagnosis tables were created with NOT NULL
  `created_at`/`updated_at` columns lacking the `DEFAULT
  CURRENT_TIMESTAMP` the models declare, so inserts relying on the
  default failed on migrated databases (invisible to `create_all`
  test schemas; found by the gate example running against a migrated
  server). Repair migration `0013_timestamp_defaults` batch-alters the
  six columns (safe on PostgreSQL and SQLite); `check_migrations.py`
  now compares server defaults model-vs-migrated so the drift fails
  CI instead of shipping.

### Added (v0.6.0 — errors and fault localisation, `docs/RELEASE-0.6.0.md`)

- **Failure diagnosis engine.** For every failed case: ranked findings with
  confidence labels, suspect components/spans, a suggested check, and evidence
  references that resolve to stored rows. A documented taxonomy
  (`docs/FAILURE_TAXONOMY.md`, informed by the MAST multi-agent failure
  taxonomy and SWE-agent execution-failure categories) names the kinds across
  three clusters — transport, contract, execution — and connector error
  classes map onto distinct boundary components, so a credential rejection is
  `target.auth` and never a quality regression.
- **Level-bounded localisation.** Suspects name internal components only when
  spans exist; at L1 they name roles; at L0 the engine says internal
  localisation is not possible and answers `inconclusive` with what evidence
  is missing. A passing case produces no finding; unavailable metrics on a
  passing case stay in coverage, not in faults.
- **Two stages, one evidence discipline.** Deterministic analyzers first
  (error classes, error/blocked spans, bad/missing/unexpected tool calls,
  loops, empty and missed retrieval, latency, empty output, divergence from
  passing siblings — a pure ranker: identical inputs, identical findings).
  Then an optional model attributor that sees only redacted traces with target
  output delimited as untrusted data; its claims are validated against the
  spans actually shown, and a claim citing nonexistent evidence is rejected
  and recorded. Analysis: `GET /v1/runs/{id}/diagnosis` (per-case findings +
  cluster roll-up), `GET .../cases/{caseId}/diagnosis`,
  `POST /v1/runs/{id}/diagnosis` (store a snapshot),
  `POST .../cases/{caseId}/diagnose` (model attribution),
  `POST .../cases/{caseId}/replay` (re-execute one case as a new run).
- **Stored diagnoses** (migration `0010`): `diagnoses`, `diagnosis_findings`,
  `diagnosis_evidence` — normalised so every finding's evidence is its own
  row, resolvable at write time or rejected. The run page groups failures by
  cluster and shows per-case expected-vs-actual, suspects with trace links,
  rejected model claims, and diagnose/replay actions.
- **Demo faults** for every analyzer: `loop`, `bad_tool_args`, `tool_error`,
  `no_documents`, `guardrail`, `rate_limit`, `empty_response`.

### Added (v0.5.0, stacked on v0.4.0 — `docs/RELEASE-0.5.0.md`)

- **Declared metric requirements are enforced.** The catalog's `requires_level` /
  `requires_context` are now gated centrally (`metrics.gate`): a metric below its
  declared level — or with no retrieved documents where it needs them — is
  *unavailable with that reason*, never zero and never a pass. This fixes
  `tools.forbidden`, which scored a measured pass at L0 from absent evidence.
  Judge metrics are gated before any judge call is paid for. `METRIC_VERSION`
  1.0.0 → 1.1.0.
- **Every metric declares its evidence** (`evidence` in `GET /v1/metrics`, closed
  set, covered by the pinning fingerprint), and the architecture report lists per
  component the metrics it `unlocks`. Coverage reasons for unavailable metrics now
  name the declared producing component when it was unobserved in the run.
- **Run reports quote their own catalog version**: `metricVersion` is top-level on
  the run wire, and coverage reports the version the run used, not the live one.

### Added

- **OTLP/HTTP trace ingestion** at `/v1/ingest/otlp/v1/traces`, JSON and protobuf
  (plus gzip), translating into the same trace and span rows the SDK has always
  written. Unknown GenAI attributes are kept and listed rather than dropped, and
  the mapping is versioned (`1.0.0`) so a stored span says how it was read.
- **`traceparent` on every test request**, one trace id per case (reused across
  attempts), so a target's spans join the case that caused them. A span batch that
  arrives after the run finishes still counts: levels are recomputed on read.
- **Span kinds `memory`, `guardrail` and `handoff`**, with `llm`/`retriever` still
  canonical and `model`/`retrieval`/`tool_call`/`guard`/`transfer` accepted as input
  aliases — no wire break, no rename migration.
- **An architecture report** at `GET /v1/runs/{id}/architecture`: the graph derived
  from observed spans, compared against the components the target declares, with
  four separate findings — `missing`, `neverExercised`, `unexpected`, and
  `unobservedEdges`. `spans.component_id` (migration `0007`) is what makes a span
  name a component.
- **Instrumented examples**: `examples/demo-agent/tracing.py`, a stdlib-only OTLP
  sender (JSON), and `examples/langgraph-agent`, a LangGraph `StateGraph` traced by a
  real OpenTelemetry SDK exporter (protobuf) — each with a span tree that has exactly
  the shape its declared architecture claims, and each asserted end to end. Off by
  default; `TRACELAB_OTLP_URL` turns them on.
- **Dashboard tracing views**: a run page (`/runs`, `/runs/{id}`) with the
  declared-vs-observed architecture graph — missing, never-exercised and unexpected
  components and unobserved edges drawn distinctly, with the report's reasons beside
  the graph — and an interactive trace waterfall whose span inspector shows the
  span's stored input/output (redaction is applied at ingest, server-side), its
  attributes, and its component identity. Span serialization now carries
  `componentId` when a span declared one.
- **Slow-transaction logging** (`tracelab.db`): a transaction that holds SQLite's
  single write lock for over a second logs how long and which frame opened it,
  because that lock is what every other writer is waiting on.

### Fixed

- **The OTLP door ran its database work on the event loop.** One contended write
  showed up as a five-second freeze of *every* request in the process, and each
  queued request then failed with `database is locked` as well — a run's spans were
  lost and an unrelated `GET /v1/runs/{id}` answered 503. Reading the body is why
  the handler is `async`; storing it now happens in the threadpool.
- **Both ingest doors borrowed the request-scoped session.** If an exporter gives up
  and disconnects, a request-scoped session can be torn down without the rollback
  that releases SQLite's write lock, and the lock then stays held for as long as the
  abandoned session lives. `/v1/ingest` and `/v1/ingest/otlp/v1/traces` now own
  their transaction, and the OTLP store retries a busy lock inside the request
  rather than handing the exporter a 503 it may not survive.
- **A probe held a write transaction across a network call.** Probing a slow target
  blocked every other writer on SQLite for the length of the probe; the probe now
  ends its transaction once it has read what it needs. `busy_timeout` also rises
  from 5 s to 15 s, because a run plus a span batch per case is a legitimate burst
  and five seconds of patience used to expire mid-burst — each expiry being a span
  batch dropped.

### Changed

- `GET /v1/runs/{id}/architecture` and the per-case `level`/`replyLevel`/`traceId`
  fields are additive; no existing field changed shape.

## [0.3.0] — targets, golden datasets and black-box runs

In progress on `feat/v0.3.0-targets`; `docs/RELEASE-0.3.0.md` tracks every promised
item against the specification requirement it satisfies.

### Added

- **Ten new tables** and three migrations (`0002_evaluation_spine`, `0003_run_case_level`,
  and `0004_splits_context_pinning`) for the evaluation spine: `credentials`,
  `targets`, `target_versions`, `datasets`, `dataset_versions`, `dataset_items`,
  `runs`, `run_cases`, `case_scores`, `evaluator_versions`.
  `tracelab-db check` now asserts the exact table set (18) on both SQLite and
  PostgreSQL, so an unlisted table fails the build.
- **Credentials encrypted at rest.** AES-256-GCM with the key read from
  `TRACELAB_SECRET_KEY`, ciphertext bound to its own row by associated data. The
  API is write-only: reads return a keyed fingerprint, never the value, and there
  is no endpoint that could. `kind=env_ref` stores the *name* of an environment
  variable instead, so a deployment that does not want secrets in the database has
  a supported option.
- **An env-ref denylist.** `env_ref` means "send this variable to my endpoint", so
  `TRACELAB_*`, cloud-provider and package-registry prefixes are refused: without
  that rule a tenant could name this deployment's master key and have it delivered
  to a server they control.
- **Target registry with immutable versions.** Creating or editing a target's
  callable shape mints a version; editing only the description does not. Every
  version carries a SHA-256 digest over exactly what a call depends on.
- **Three connectors behind one interface**: `http_json` (request template +
  JSONPath mapping), `openai_chat`, `sse_stream`. Configuration is validated by
  the connector that will perform the call, so a bad template is a 400 at
  registration instead of a `contract_mismatch` on case 12.
- **A classified failure vocabulary** (`transport_error`, `timeout`,
  `auth_failed`, `rate_limited`, `server_error`, `client_error`, `invalid_json`,
  `empty_response`, `contract_mismatch`, `ssrf_blocked`,
  `credential_unresolved`) stored on the case, so a report can say *why*.
- **Observability levels computed from evidence**: `L0` for a mapped output, `L1`
  when the reply revealed tool calls/usage/cost/steps, `L2` when it revealed
  spans. A run's level is the weakest case's level.
- **SSRF protection**: scheme allowlist, legacy IPv4 forms (`2130706433`,
  `0x7f000001`, `127.1`), IPv4-mapped/NAT64/6to4 unwrapping, whole-record-set
  classification, per-hop redirect validation, and **DNS pinning** — the socket
  is opened to the validated address with the operator's name in `Host` and TLS
  SNI, so a second DNS answer cannot redirect it. Private targets require
  `TRACELAB_ALLOW_PRIVATE_TARGETS` or an explicit `TRACELAB_TARGET_ALLOWLIST`
  entry; link-local (instance metadata) stays refused even then.
- **`POST /v1/targets/{id}/probe`**, the test-connection endpoint: 200 with
  `{ok, level, latencyMs, errorClass, message}` — a failed probe is a successful
  request, because the operator needs the class, not a 500.
- **`GET /v1/connectors`**, so the wizard offers exactly what the server can call.

- **Golden datasets with immutable, content-addressed versions.** `POST
  /v1/datasets` imports JSONL or CSV and validates line by line; one bad line
  refuses the whole file with `line` and `field` on every issue, because a
  partially imported dataset is worse than none. The digest is SHA-256 over the
  canonical JSONL, so an export re-imports to the same digest and mints no new
  version. A version a run pins cannot be deleted (409).
- **A metric catalog with an honesty rule.** Thirteen deterministic metrics plus
  `judge.correctness`, each declaring `requiresLevel`, `requiresExpected` and a
  default threshold; `GET /v1/metrics` publishes the catalog and
  `covered`-style aggregates are computed from the rows, never from constants. A
  metric that cannot run stores `value = NULL` **and** a reason — never a zero —
  enforced by a database check constraint as well as a test.
- **The model judge**: OpenAI-compatible chat completions and Anthropic Messages
  behind one interface, one parsing rule (`SCORE: <n>`), and provenance on every
  score (provider, model, temperature, prompt version, rubric hash, parsing rule).
  No key means *unavailable*, not zero; an unparseable reply is a zero carrying
  `parseFailed` and the raw reply. `POST /v1/runs` refuses a judge metric with no
  key (`400 judge_not_configured`) instead of scoring a run at zero.
- **The black-box run engine**: bounded concurrency, retries on retryable classes
  only, a token bucket from the target's rate limit, a cost cap, cancellation, and
  one `run_cases` row written per case as it finishes. `POST /v1/runs` answers
  `202` before any target call happens, so progress is a counter a client polls.
  Non-sandbox targets need `confirmSideEffects: true`; the run records that it was
  given, and the response repeats the side-effect warning either way.
- **Per-case observability level** (`run_cases.level`, migration
  `0003_run_case_level`). Without it `tools.expected` could not tell "the reply
  revealed no tool calls" from "the tool was not called": at L0 it is unavailable
  with that reason, at L1 an empty list is evidence and scores 0.
- **`examples/demo-agent`**: router → retriever → tool agent → writer on a
  deterministic mock model, with a six-row golden dataset and eight switchable
  faults (`hallucinate`, `drop_tool`, `slow`, `flaky`, `timeout`, `bad_json`,
  `auth`), switchable at runtime. Stdlib only: `python serve.py` works in a fresh
  clone with no install step.
- **The dashboard wizard** at `/evaluate`: four steps (target → dataset → run →
  result) with a **Test connection** button, the metric catalog rendered with its
  `requiresLevel` and "needs a judge key" flags, a confirmation tick for
  non-sandbox environments, live progress from the run counters, and per-case
  evidence that renders an unmeasured score as *unavailable + why* rather than 0.
  Writes go through `app/api/eval/[...path]/route.ts`, an allow-listed server-side
  proxy: the project key stays on the server, and the proxy is not a blanket
  forwarder.
- **`scripts/timed_quickstart.sh`**: times clone → finished run on the demo agent
  and fails if it exceeds ten minutes. Measured on this container: **47 seconds**.
- New integration suites: `test_datasets_api.py`, `test_runs_api.py` (create,
  cancel, cap, retries, tenancy, determinism), `test_demo_agent_example.py` (drives
  the real `serve.py` subprocess), plus unit suites for the metric catalog, the
  judge and the dataset parser.

- **Dataset splits.** `POST /v1/datasets/{id}/versions/{n}/splits` assigns every item
  to `dev`, `test`, `holdout` or `train` from a seed and the item's content hash
  (`int(sha256("seed:hash")[:8], 16)` over cumulative weight edges), so the same file
  and the same seed always produce the same split regardless of row order. The names
  are a closed set: anything else is a 400 with `path: "split"`. `POST /v1/runs`
  accepts `split` and runs only that slice.
- **Duplicate detection without silent loss.** An import report names every repeated
  `contentHash` with the line numbers that share it. Duplicates stay in the version
  with their original line numbers; dropping copies is the caller's decision.
- **Trace promotion and dataset lineage.** `POST /v1/datasets/{id}/promote` turns
  failing production traces into a new dataset version (tagged `promoted`, each item
  keeping `sourceTraceId`), all-or-nothing so a bad trace id writes nothing.
  `GET /v1/datasets/{id}/lineage` answers which runs used a version and which items
  were promoted into it.
- **Retrieval evaluators**: `retrieval.context_precision` and
  `retrieval.context_recall`. Both require a captured context on the case and a
  `expectedContext` on the item; without either they report **unavailable with a
  reason** (naming `context`/`contextPath` or `expectedContext`) rather than scoring
  zero, because a missing context is not an empty one.
- **Context capture (`L1`)**: a connector target can declare `config.response.contextPath`,
  and whatever that path resolves to is stored on `run_cases.context` and echoed per
  case by `GET /v1/runs/{id}/cases`.
- **Metric re-publish guard**: `POST /v1/metrics/versions` pins the SHA-256 of a
  metric's declaration *and* of `inspect.getsource(spec.evaluate)`. Re-pinning an
  unchanged metric is idempotent; re-pinning a published `metricId@version` with
  different code is **`409 evaluator_version_immutable`** naming both hashes, because
  stored scores cite that version and must not change meaning underneath them.
- **`scripts/bench_import.py`**: imports 100,000 items and verifies every line number
  and the digest. Measured **77.1 s** on this container (parse 1.5 s, store 74.9 s,
  verify 0.7 s) against a 300 s budget. The store step is chunked at 2,000 rows per
  statement after a single 100k-row insert was OOM-killed on a 1.9 GB box.

### Changed

- A run is `failed` only when it produced nothing usable; a run where some cases
  errored and others completed is `succeeded` with `errorCases > 0`. `failedCases`
  counts cases that ran and missed a check, which is now a different number from
  `errorCases` by construction.
- `tracelab_core.ids` gains the v0.3.0 prefixes (`cred`, `tgt`, `tgtv`, `dst`,
  `dsv`, `dit`, `evr`, `rca`, `csc`), reusing the TypeScript reference's `dst` and
  `dit` where it already had them.

### Fixed

- **Run counters lost increments under PostgreSQL.** `completed_cases` was
  incremented read-modify-write in Python, so two cases finishing at once could
  both read 1 and write 2. SQLite's `BEGIN IMMEDIATE` serialised writers and hid
  it completely; the Postgres leg of the suite reported 2 of 3 cases completed.
  Counters and cost now move with `UPDATE … SET n = n + 1`.
- **The run engine deadlocked against SQLite.** The closing transaction called a
  stop check that opened its own session, which waited on the write lock the
  closing transaction held until the busy timeout expired — every run answered
  `503 database_busy`. Stop conditions are read before the transaction opens, and
  again per case (which also made cancellation and the cost cap effective, since
  the pool had already queued every case).
- `as_text` and the response mapping no longer leak the internal `MISSING`
  sentinel into JSON serialisation; a absent mapped field is a
  `contract_mismatch` naming the path.
- A host that resolves to both an IPv6 and an IPv4 address no longer fails when
  the first family is unreachable: the guard returns every validated address and
  the transport falls back across them.

### Planned

- v0.3.0 is code-complete: the wizard (§7) landed, and the four items that were
  carried as gaps — splits/lineage/duplicates, retrieval evaluators, the re-publish
  guard and the 100k import benchmark — are built in this release rather than
  deferred.
- Later, per `ROADMAP.md`: deep tracing and the architecture map (0.4), the full
  metric catalog (0.5), fault localisation (0.6), the fault-injection benchmark
  and regression gate (0.7), multi-turn/safety/access control (0.8), hardening
  (0.9), release (1.0).
- **After 1.0, deliberately**: alerting and incidents (ADR-0029).

## [0.2.0] - 2026-12-27

The product backend is now Python/FastAPI, and it is **provably** the same
product: a shared fixture replayed against both implementations must produce
identical responses, and CI fails the build if it does not.

### Added

- **Python service** (`backend/`, `tracelab-server` 0.2.0): FastAPI app with
  Pydantic wire contracts and OpenAPI, SQLAlchemy 2 models, and ingestion
  (`POST /v1/ingest`, `POST /v1/scores`) that is **idempotent** — replaying a
  batch is a no-op, not a duplicate.
- **Alembic-owned schema** with exactly the eight tables v0.2.0 needs
  (`organizations`, `workspaces`, `projects`, `api_keys`, `traces`, `spans`,
  `scores`, `jobs`), delivered per release per ADR-0028. `scripts/check_migrations.py`
  upgrades, compares the migrations with the models and downgrades, on SQLite and
  on Postgres.
- **Python SDK** (`sdk/python`, `tracelab`): `init`, `trace`, `span`,
  `generation`, `score`, `observe`, contextvars nesting, batched export with one
  retry, and `copy_context()` for raw threads. It **never raises into the host
  application**.
- **Worker process** with a Postgres job queue (`SELECT ... FOR UPDATE SKIP
  LOCKED`, leases, attempts) and a re-costing handler.
- **Redaction and cost accounting ported** from `packages/core` into
  `shared/` (`tracelab-core`), so both SDKs share one implementation.
- **Parity harness** (`tools/parity`): 25 fixture steps, a recorded TypeScript
  golden, structural diff, and `--start-typescript --start-python` to run both.
  See [PARITY.md](./PARITY.md).
- **Dashboard trace list and waterfall** on Tailwind 4 and shadcn/ui, reading
  `/v1/traces`, `/v1/traces/{id}` and `/v1/stats`, with filters (search, status,
  tags) and a demo-data fallback.
- **One command**: `make dev` (SQLite, no Docker) or `docker compose up` /
  `make up` (Postgres, API, worker, dashboard). Migrations and tenancy
  provisioning run on start.
- **Runnable example** (`examples/python-agent`): a support agent whose trace the
  dashboard renders, healthy or failing (`make example`, `make example-fail`).
- **CI**: `python` job (ruff, mypy strict, SQLite tests, SDK tests, migrations),
  `python-postgres` job (the same suite plus the migration gate on a Postgres
  service container) and `parity` job (TypeScript vs Python over the fixture).

### Changed

- Version 0.1.1 → 0.2.0 across the workspace.
- The Bootstrap/health contract: `/health` reports `auth: required` from a
  configured key or an existing project key, matching the reference instead of
  always reporting `required`.
- `tracelab-db` gains `ensure`: provision the tenancy without minting a key,
  which is what a one-command start needs.

### Fixed

- `parity` normalisation bug where a volatile key was re-normalised after being
  replaced.
- The TypeScript prototype and the Python service answered unauthenticated
  malformed requests differently; the Python service now authenticates in
  middleware, so **401 comes before 400**.
- An `OPTIONS` catch-all route in the Python router was shadowing real routes and
  turning them into 405s.
- Two latent `NameError`s in the SDK's exception paths (`exc` referenced from a
  lambda after its `except` block), found by ruff once linting covered `sdk/`.
- `timestamp_column()` is typed by nullability via overloads, so assigning
  `None` to a nullable timestamp stopped being a type error at every call site.
- The parity harness now refuses to run against an occupied port instead of
  comparing against whatever else was listening.
- **Cross-tenant job execution** (found in review): `POST /v1/jobs` accepted a
  `traceId` or `projectId` belonging to another organisation, and the worker
  happily executed it — an org could reprice a stranger's trace (a span costing
  999 became 0.0075). The route now resolves the target inside the caller's org
  (404 otherwise) and the worker re-checks the job's `org_id` against the
  target's org, failing the job permanently rather than retrying it.
- **Filter wildcards**: `search` and `tags` now escape `%`, `_` and `\`, so a
  search for `%` matches a literal percent sign instead of the whole project.
- **A malformed `from`/`to` on `GET /v1/traces` was a 500** (an uncaught
  `ValueError` from `parse_iso`); it is now a 400 `invalid_payload` naming the
  offending parameter.
- `limit=0` and negative `limit` returned one row where the reference returns
  fifty; both now clamp to the default exactly as the reference does.
- The parity harness wrote `.parity.db` (plus `-wal`/`-shm`) into the source
  tree and reused it between runs, so a run could fail on state left by the
  previous one. It now uses a fresh temporary directory per run.
- Requests carrying a body over 8 MiB are refused with 413 before parsing
  (hardening; the reference has no cap). Batches stay bounded by their own
  per-request limits.
- **The SDK could export a score before the trace it scores.** A score produced
  while its trace is still open (the example does this in a `finally:` block) was
  buffered while the trace was not yet enqueued; a background flush in that
  window sent `/v1/scores` alone, the API answered 404, and the never-raise
  contract dropped the score. Seen live in the demo stack — a 404 followed by a
  successful retry 100 ms later. The exporter now holds scores whose trace it has
  not yet exported (and releases them if the trace never lands).

### Closed after the review

- **Redaction now happens on ingest too.** The API re-applies the SDK's policy to
  trace input/output/metadata and span input/output/attributes, so a raw
  `POST /v1/ingest` cannot persist a credential. The policy gained payment-card
  detection (15-16 digits, Luhn-checked) in **both** implementations, with the
  same corpus on each side; `TRACELAB_SERVER_REDACTION=false` turns the second
  pass off for a deployment that needs byte-exact payloads.
- `POST /v1/ingest` refuses a batch that names the same trace or span twice
  (`400 invalid_payload`), instead of silently keeping the last copy. The same id
  in two requests is still an idempotent replay.
- `GET /v1/jobs` echoes each job's `payload`, `maxAttempts` and `runAt`, so an
  operator can tell what a job acted on.
- The 8 MiB body cap now holds for chunked uploads too: the previous version
  only read `content-length`, so `Transfer-Encoding: chunked` walked past it.
  It is a pure-ASGI middleware that reads the body before the application does.
- `scripts/dev.sh` no longer ships a literal default API key: a local key is
  generated once and remembered in git-ignored `.local/dev.key`.
- Test timestamps are relative to the clock. The factories were pinned to
  `2026-12-27T10:00Z`, which made every window test a time bomb — the suite
  started failing the next day at 10:00 with no code change.
- **The parity gate no longer expires.** The fixture asks for a *default*
  24-hour statistics window over traces stamped the day before; on 2026-12-28 it
  failed with `traceCount 0 != 2` on both implementations, which says nothing
  about parity. Both servers now honour `TRACELAB_FIXED_NOW` (Python
  `tracelab_core.clock`, TypeScript `apps/api/src/clock.ts`) and the harness pins
  it just after the fixture's data.

- **The dev stack no longer fails under its own concurrency.** Running the API and
  the worker against one SQLite file produced `database is locked` and a 500 on
  ingest (and, once, a score 404 because its trace had failed to land). Four
  causes, four fixes: authentication wrote `last_used_at` on *every* request,
  turning every read into a write (now refreshed at most once a minute); a
  read-then-write transaction cannot be upgraded once another process commits
  (SQLite transactions now open `BEGIN IMMEDIATE`); the busy timeout was unset
  (now 5 s); and a failed job was logged through a session that had already been
  rolled back, which raised `PendingRollbackError` and killed the worker process
  (the id is captured first, the session is rolled back before it is read, and
  the poll loop survives a failed batch instead of dying with it).
- A transient database condition answers **503 `database_busy`** with
  `Retry-After: 1`, not 500. Both the auth path and the handlers translate it,
  because "the database was busy" is retryable and "this request is broken" is
  not.

### Tests

- Added `backend/tests/integration/test_hardening.py`. The review's mutation
  pass had shown the suite could not feel a change to the default page size, to
  p95, to half-up rounding or to LIKE escaping; each of those mutations now
  fails a named test. The same pass added assertions for `p50LatencyMs`,
  `p95LatencyMs`, `totalCostUsd`, a forged cross-tenant job the worker must
  refuse, and a job whose target does not resolve in the caller's org. Also
  pinned: redaction of a raw ingest (and that it agrees with the SDK), duplicate
  ids in one batch, the chunked body cap, the job payload echo, the 503 on a busy
  database, and four concurrent writers on one SQLite file.

## [0.1.1] - 2026-12-27

Patch release: the gate is clean, the v0.1.0 baseline is documented, and the
specification, roadmap and architecture now describe the same schedule. No new
product features.

### Changed

- **The roadmap was re-based around target evaluation** (0.2 Python core, 0.3
  targets + golden datasets = MVP, 0.4 deep tracing + architecture map, 0.5
  metric catalog, 0.6 errors + fault localisation, 0.7 fault-injection benchmark +
  regression gate, 0.8 multi-turn + safety + access control, 0.9 hardening, 1.0).
  `ROADMAP.md` 3.0.0 carries the scope and testable exit criteria for each;
  `docs/PRODUCT_SPECIFICATION.md` 1.1.0 re-bases all 200 requirements onto it and
  adds module **M19 Target Evaluation** (26 requirements), so the specification
  now covers 19 modules instead of 18. Five ADRs record the decisions:
  ADR-0025 organisation as tenancy root, ADR-0026 MVP = v0.3.0, ADR-0027 Python
  as the canonical SDK, ADR-0028 tables delivered per release through Alembic,
  ADR-0029 alerts and incidents after 1.0.
- **Dependencies**: `vitest` 2 → 4.1.12 (clears the critical advisory chain,
  including `esbuild` dev-server file read and `vite` path traversal),
  `zod` → 4.6.7 (clears the memory-DoS advisory). `vitest.config.ts` →
  `vitest.config.mts`, which removes the ESM/CJS config warning. `npm audit`
  now reports **0 vulnerabilities**; the test count rose 136 → 142.

### Added

- `docs/BASELINE.md` — the verified-state record for 0.1.0: what is proven to
  work (with the command that proves it), what exists only as design, and the gap
  to the product goal.
- `docs/adr/0025`–`0029`, and `docs/API_DESIGN.md` §7 for the target registry,
  connectors and probes.
- Technical architecture for the mandated stack: `ARCHITECTURE.md`,
  `DATABASE_SCHEMA.md` (the table design, now 43 tables with constraints, indexes and retention),
  `API_DESIGN.md`, `SECURITY_MODEL.md`, a rewritten `ROADMAP.md`, 24 ADRs in (29 today)
  `docs/adr/`, and `docs/ARCHITECTURE_REVIEW.md` recording six conflicts found
  against the approved specification and eighteen open decisions.
  Documentation only — no application code.
- Opt-in live PostgreSQL suite (`npm run test:live`, 8 tests) that verifies
  `PostgresStore` against a real database: nested spans, project scoping,
  search/tag filters, cursor pagination, score range handling, eval-run
  persistence and aggregates. Skipped automatically when
  `TRACELAB_TEST_DATABASE_URL` is unset, so CI stays database-free.
- `PostgresStore.raw()` for schema checks, maintenance jobs and test cleanup.
  Deliberately outside the `Store` contract.

### Fixed
- `PostgresStore` forced TLS on every connection, so a self-hosted PostgreSQL
  without certificates failed with "The server does not support SSL
  connections". `resolveSsl()` now honours `sslmode` in the URL the way libpq
  does (`disable`/`allow`/`prefer` → no TLS, `require`/`no-verify` → TLS without
  CA verification, `verify-ca`/`verify-full` → verification), keeping the managed
  provider default. Covered by 5 new unit tests.
- `stats().spanCount` counted only spans carrying a `model`, so tool,
  retrieval and agent spans were dropped from the total and the PostgreSQL
  figure disagreed with the in-memory store. It now counts every span.
- `addScores` passed an explicit `NULL` for `created_at`, defeating the column
  default and violating `NOT NULL` when a score arrived without a timestamp.
  It now falls back to the current time.

## [0.1.0] - 2026-12-27

First public alpha. The observe → evaluate → improve loop works end to end.

### Added
- `@tracelab/core`: domain types, zod wire schemas, prefix-stable ids, deep
  secret redaction, model price book with cache-token support, percentile and
  regression statistics.
- `@tracelab/sdk`: `trace()` / `span()` / `generation()` / `score()` with
  automatic nesting via `AsyncLocalStorage`; HTTP, console and in-memory
  exporters; bounded retry, re-queue on failure, and a never-throw contract.
- `@tracelab/evaluators`: `exact-match`, `contains`, `regex-match`,
  `json-schema`, `numeric-range`, `latency-budget`, `cost-budget`, plus a
  provider-agnostic LLM-as-judge and a concurrent eval runner.
- Regression gate (`assertNoRegression`, `formatRegressionReport`) that fails
  CI on pass-rate, mean-score or per-evaluator drift while ignoring improvements.
- `@tracelab/api`: ingest and score endpoints with bearer auth and constant-time
  key comparison, trace list/detail with cursor pagination, project statistics,
  eval-run storage. `MemoryStore` and `PostgresStore` implementations.
- `@tracelab/web`: dashboard with project overview, searchable trace list,
  span waterfall, score tables and eval-run history; falls back to a demo
  dataset when no API is reachable.
- PostgreSQL schema (`db/migrations/0001_init.sql`) with indices for
  project/time, session and score lookups.
- Tooling: npm workspaces, strict TypeScript project references, Biome, Vitest
  (136 tests), GitHub Actions CI on Node 20/22, CodeQL, tag-driven release
  workflow, Docker images and a Compose stack.

### Security
- Payloads are redacted in-process before export: secret-shaped keys are
  replaced wholesale, and credential-shaped substrings (provider keys, bearer
  tokens, JWTs, AWS key ids) are scrubbed from free-form text.
- Write endpoints require `TRACELAB_API_KEY`; the server logs a warning when it
  is unset and runs in open development mode.
- No credentials are stored in source; configuration is environment-only.

[Unreleased]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/releases/tag/v0.1.0
