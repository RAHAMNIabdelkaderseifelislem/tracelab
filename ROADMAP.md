# Roadmap

**Status:** Accepted · **Version:** 3.0.0 · **Date:** 2026-12-27
**Authoritative for:** the milestone schedule and its exit criteria. Requirement
content lives in [docs/PRODUCT_SPECIFICATION.md](docs/PRODUCT_SPECIFICATION.md)
(§14 of that file mirrors this one; a disagreement is a bug in the newer file).
**Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md) · **Decisions:** [docs/adr/](docs/adr/README.md) · **Where we are now:** [docs/BASELINE.md](docs/BASELINE.md)

TraceLab ships when its exit criteria are met, not on a date. Slipping a date is
disappointing; shipping a regression gate that lies is fatal.

---

## What changed in this roadmap, and why

The previous (2.0.0) roadmap ordered the product as *instrumentation → evaluation
→ operations*, and put alerting inside the 0.x line. Three observations from the
v0.1.0 baseline ([docs/BASELINE.md](docs/BASELINE.md)) reordered it:

1. **The product's centre is the target, not the trace.** The question users ask
   is "is my agent any good, and where is it wrong?" — a system under test can be
   evaluated as a black box before anyone instruments it. Tracing is what raises
   the observability level, not the entry fee.
2. **Metrics decide what telemetry matters.** The span payload is defined by the
   metrics that read it, so the metric catalog and the levels have to exist
   before the SDK does. Building spans first means guessing the payload.
3. **Alerts are worthless without measured thresholds.** Paging a human needs a
   benchmark to calibrate against, so alerts move after 1.0 (ADR-0029).

Recorded decisions: [ADR-0025](docs/adr/0025-organisation-is-the-tenancy-root.md)
(organisation is the tenancy root), [ADR-0026](docs/adr/0026-mvp-is-v0-3-0.md)
(MVP is v0.3.0), [ADR-0027](docs/adr/0027-python-is-the-canonical-sdk.md) (Python
is the canonical SDK), [ADR-0028](docs/adr/0028-tables-arrive-per-release-through-alembic.md)
(tables arrive per release), [ADR-0029](docs/adr/0029-alerts-and-incidents-after-1-0.md)
(alerts and incidents after 1.0).

---

## v0.1.0 — Bootstrap alpha ✅ *shipped 2026-12-27*

**What exists:** the observe → evaluate → gate loop in one stack — TypeScript SDK
with redaction and price book, deterministic evaluators and LLM judge, eval
runner, regression gate, Fastify API with memory and PostgreSQL stores, Next.js
dashboard, Compose stack, CI + CodeQL, live deployment.

**Verified at tag (see [BASELINE.md](docs/BASELINE.md)):** build clean, typecheck
clean, lint clean, 142 hermetic tests, 8 live-PostgreSQL tests, zero dependency
advisories.

**Why it matters:** it is a working **oracle**. Its fixtures and its bugs are the
specification the Python implementation must match.

**Status against the target stack:** ⚠️ does not satisfy the mandated
architecture (Python/FastAPI/SQLAlchemy/Alembic, Tailwind + shadcn/ui). ADR-0001
supersedes it as the production backend; it stays runnable and published.

---

## v0.2.0 — Python core

**Theme.** A deployable, migrated, tested Python service that owns tenancy,
identity and health — the foundation everything else hangs from. **Not the MVP.**

**Scope.** M18 (health/ready/version), M17 (audit record on mutation), M16 (local
single-user mode only). ARCHITECTURE modules `core`, `db`, `tenancy`, `audit`,
`api`, `jobs` (table only). Tables per ADR-0028: `organizations`, `workspaces`,
`projects`, `api_keys`, `users` (schema only), `audit_logs`, `jobs`.

**Exit criteria** (all must hold; each names its verification in parentheses)

1. `alembic upgrade head` from an empty database creates exactly the v0.2.0
   table set, and `alembic downgrade -1` removes exactly it; `alembic heads`
   prints one head (`I`).
2. `GET /healthz`, `/readyz` and `/version` answer without authentication, and
   `/readyz` reports the applied schema revision read from `alembic_version`
   (`I`).
3. Every request carries `x-request-id`; the error envelope
   `{error, code, message, requestId}` returns the **same** id as the header for
   4xx, 5xx and validation errors (`U`,`I`).
4. Two organisations cannot see each other's rows: a route matrix over every
   endpoint returns `404` for foreign ids, and a composite-FK violation is
   rejected by the database, not only by the handler (`I`).
5. API keys are stored only as SHA-256 digests with a searchable prefix; a
   generated key's plaintext is returned exactly once and never logged (`U`,`R`).
6. With no key configured the API starts **closed** (ready, admitting nobody) and
   says so in the log; with `TRACELAB_BOOTSTRAP_API_KEY` set it provisions the
   local org/key idempotently (`I`).
7. Every mutating endpoint writes exactly one `audit_logs` row in the same
   transaction; a trigger rejects `UPDATE`/`DELETE` on that table (`I`).
8. CI runs lint, typecheck (strict), unit tests and the migration round-trip
   against a real PostgreSQL service; coverage ≥ 85% on shipped modules (`S`).

**Principal risk.** The rewrite grows into a feature release. *Mitigation:* no
evaluation, dataset or tracing code lands here; endpoints that do not have their
tables are absent, not stubbed.

---

## v0.3.0 — Targets and golden datasets (**the MVP**)

**Theme.** Point TraceLab at a running system, run a golden dataset against it,
and read a report that never claims more than the evidence supports.

**Scope.** M19 (PR-M19-01…05, 07–09, 11–13): target registry and versions,
probe, generic HTTP connector, black-box L0 runs, deterministic metric catalog v1,
coverage, unavailable-with-reason, deterministic re-run, self-contained case
evidence. M08 (PR-M08-01…05): datasets, immutable versions, JSONL import,
digests. M07 (deterministic suite). M09 (runs pinned to versions). M11 (baseline
storage only). M15 (run and case detail).

**Tables as shipped** — nine, not the thirteen this section first listed:
`credentials`, `targets`, `target_versions`, `datasets`, `dataset_versions`,
`dataset_items`, `runs`, `run_cases`, `case_scores`. Three changes from the
original plan, recorded rather than edited away: probes are requests, not rows
(a probe leaves no state, so `target_probes` became a URL and a response);
`evaluation_runs`/`evaluation_results`/`evaluation_result_scores` shipped under the
names `runs`/`run_cases`/`case_scores`, because a run *is* the evaluation and two
names for it would have meant two report paths; and `experiments`,
`experiment_variants` and the `evaluators` tables moved to v0.5 with the full
metric catalog, since a variant of a run is only meaningful once there is more than
one metric set worth comparing.

**Exit criteria**

1. A new user registers a target, uploads a 10-case JSONL dataset and reads the
   run report in ≤ 5 minutes from a clean machine, recorded as a script with its
   output committed (`M`).
2. A black-box target produces per-case `pass` / `fail` / `error` verdicts and a
   run-level report labelled **L0**; no finding names an internal component (`I`).
3. Every metric that could not run is stored with `value IS NULL` **and** a
   non-empty reason — enforced by a database CHECK, by the metric outcome type,
   and by an assertion over a real run's rows (`U`,`I`).
4. A run with one unavailable metric reports measured / failed / unavailable
   counts per metric, and the mean score is computed over measured cases only
   (`I`).
5. Re-running the same dataset version × target version × metric set reproduces
   byte-identical deterministic scores and case order (`F`)

**As built (on `feat/v0.3.0-targets`).** Criteria 2–5 are tests
(`test_runs_api.py`, `test_datasets_api.py`, `test_metrics.py`). Criterion 1 is
`scripts/timed_quickstart.sh`, which measures clone → finished run on the demo
agent and fails above ten minutes; it reports **47 s** on the reference container,
against a 10-case budget of 5 minutes. The wizard of M15 is the remaining item.

**Deviation to note for v0.4.** The exit criteria assume a metric can only be
scored when the evidence exists, and that assumption needed a column: `run_cases.level`
(migration `0003`). "No tool calls revealed" and "no tool calls made" are different
facts, and without the per-case level `tools.expected` had to either score a blind
target 0 or abstain always..
6. Editing a dataset creates version *n+1* with a new content digest while the
   existing run still resolves version *n* (`I`).
7. A probe of an unreachable endpoint records `transport_error` and returns 200
   with a failed probe; an unreachable target never turns into a run failure
   (`I`).
8. `openapi.json` regenerates with no diff, and a generated client can complete
   the whole loop without undocumented fields (`S`,`E`).

**Principal risk.** The connector contract is under-specified, so every new
target needs code. *Mitigation:* the generic HTTP connector with a documented
request template and response mapping is the contract; anything else is an
adapter, added later.

---

## v0.4.0 — Deep tracing and the architecture map

**Theme.** Raise the observability level: instrumented runs, spans, and an
architecture map that distinguishes what was declared from what was seen.

**Scope.** M01 (Python SDK core), M02, M03, M04, M05 (registry), M19
(PR-M19-06, 10, 14, 15): instrumented runs and L1/L2, OpenAI-compatible
connector, declared and observed architecture map, M08 (splits, trace→dataset
promotion), M15 (trace explorer, waterfall). Tables: `traces`, `spans`,
`events`, `model_calls`, `provider_configs`, `environments`.

**Exit criteria**

1. The Python SDK emits a 3-span trace that validates against the wire schema,
   and the TypeScript SDK emits the same canonical JSON for the shared fixture
   (`C`).
2. 200 concurrent async tasks produce 200 traces with correct `parentId`
   nesting and no cross-talk (`F`).
3. Instrumentation never performs inline network I/O: added p95 ≤ 1 ms per span
   for metadata-only capture (`P`).
4. Forced exporter failure, DNS failure and 500s leave the host code path
   unaffected; failures surface through `on_error` (`F`).
5. A target that returns `toolCalls`/`usage`/`steps` unlocks its L1 metrics, and a
   run whose weakest case is L0 is reported as **L0** with per-case levels (`I`).
6. The architecture map renders declared-but-unobserved components as *declared,
   unverified*; only span or tool-call evidence marks a component *observed*, and
   a negative fixture proves it (`U`,`E`).
7. A trace is readable end to end (list → detail → span → scores) with its
   capture level shown, and a deliberately missing field renders *unknown*, never
   `0` (`E`).

**Principal risk.** Level inflation — claiming L1/L2 from partial metadata.
*Mitigation:* level = weakest case observation, plus a negative fixture per
level.

---

## v0.5.0 — The metric catalog

**Theme.** Metrics become a versioned product surface with declared
requirements, not constants in code.

**Scope.** M19 (PR-M19-16…19): catalog as data with `requiresLevel` /
`requiresExpected` / determinism class / default threshold, the deterministic
suite, coverage reporting, map-to-metric linkage. M06 (percentiles, coverage),
M05 (price-book versioning, unknown-model handling), M07 (retrieval evaluators,
provenance).

**Exit criteria**

1. Each catalog entry declares the observability level it needs; a metric run
   below its level is unavailable **with** that reason, never zero (`U`).
2. The nine deterministic metrics of PR-M19-18 pass their fixtures, including
   `latency_budget` and expected-tool-called (`U`).
3. Every run stores the catalog version it used, and a catalog change is a new
   version, not an edit (`I`).
4. Cost and token metrics report `null` for an unknown model rather than `$0`,
   asserted at the API and in the report (`U`,`E`).
5. Each component in the architecture map lists the metrics it unlocks at each
   level; asking for a metric whose component is unobserved names that component
   in the unavailability reason (`I`).
6. A run report is complete enough to re-derive every number from stored rows
   alone — no recomputation from live data (`I`).

**Principal risk.** Catalog breadth turns into a metric zoo nobody trusts.
*Mitigation:* every metric needs a determinism class, a fixture and a stated
level; unlisted metrics stay out.

---

## v0.6.0 — Errors and fault localisation

**Theme.** When a case fails, name the likeliest cause and show the evidence —
or say honestly that it is unknown.

**Scope.** M13 (diagnosis engine), M19 (PR-M19-21…23): ranked findings with
resolvable evidence, level-bounded localisation, `inconclusive` as a first-class
outcome. Tables: `diagnoses`, `diagnosis_findings`, `diagnosis_evidence`.

**Exit criteria**

1. Every finding carries ≥ 1 evidence reference that resolves to a stored row; an
   unresolvable reference is rejected at write time (`U`,`I`).
2. Error classes are distinguished end to end — `timeout`, `transport_error`,
   `auth_failed`, `rate_limited`, `client_rejected`, `server_error`,
   `invalid_json`, `empty_response`, `contract_mismatch`, `target_error` — each
   with a fixture and each mapping to a distinct finding component (`U`).
3. At L0 no finding names an internal component; a fixture that would require L1
   evidence yields `inconclusive` instead (`U`).
4. A credential rejection is reported as `target.auth` and never counted as a
   quality regression (`I`).
5. Identical inputs produce identical findings, ordering and confidences —
   the ranker is a pure function (`F`).
6. A passing case produces **no** finding; unavailable metrics on a passing case
   appear in coverage, not as a fault (`U`).

**Principal risk.** Confident blame on thin evidence. *Mitigation:* the level
bound, the resolvable-evidence rule, and `inconclusive` as a supported answer.

---

## v0.7.0 — Fault-injection benchmark and regression gate

**Theme.** Prove the gate catches real regressions and stays quiet on controls,
then let it block a pull request.

**Scope.** M19 (PR-M19-20, 24, 25); M11 (baselines, deltas, per-case and
per-evaluator drift, budgets); M14 (CLI `gate`, exit codes, JSON report);
M07 (judge provenance and calibration harness); M10 (prompt/config versions);
M09 (comparison, replay). Tables: `baselines`, `prompts`, `prompt_versions`,
`prompt_aliases`, `config_versions`.

**Exit criteria**

1. The fault-injection benchmark localises each seeded defect — omitted tool
   call, wrong retrieval, refusal, latency regression, truncated output — to the
   correct component, and produces **no finding** on the control run (`I`,`Q`).
2. A seeded 20% correctness drop is caught by the gate (exit 1); the control run
   passes (exit 0); an undersized sample is `inconclusive` (exit 2) — all three
   proven by fixtures (`U`).
3. Cross-run localisation states systematic (metric fails on every measured case
   → target behaviour) versus case-specific (one case → input or expectation),
   with different components and different wording (`I`).
4. Judge calibration runs in CI and fails below κ < 0.60 on the reference corpus
   (`Q`).
5. A judge score is labelled `model_graded` with model, prompt version, params and
   parsing rules; deleting the judge leaves deterministic results byte-identical
   (`I`).
6. CI blocks a pull request in the example repository, then unblocks after the
   fix, recorded (`M`).
7. A scheduled `tracelab gate` run is documented as the pre-1.0 alerting
   primitive: non-zero exit plus the operator's own pager (ADR-0029) (`S`).

**Principal risk.** The benchmark is tuned until it passes instead of the product
being fixed. *Mitigation:* the benchmark corpus is committed before the gate
exists and its expected results are frozen in the same commit.

---

## v0.8.0 — Multi-turn, safety and access control

**Theme.** Evaluate conversations, not only single calls; and let a team use it
without sharing one key.

**Scope.** M19 (PR-M19-26 multi-turn), M16 (orgs, workspaces, members, roles,
project-scoped hashed keys), M17 (audit export, retention policy), M15 (settings
and member screens), safety metrics in the catalog. Tables: `org_members`,
`user_sessions`, `retention_policies`.

**Exit criteria**

1. A multi-turn connector receives an ordered conversation and the run reports
   per-turn and per-conversation verdicts; a single-turn dataset is unaffected
   (`I`).
2. Safety metrics (refusal correctness, forbidden-content detection over a fixture
   set, PII echo) declare their level and produce `inconclusive` rather than a
   guess when the target's output cannot support them (`U`).
3. A route × role permission matrix is fully asserted, and cross-organisation
   access is denied on 100% of routes with `404` semantics (`I`,`R`).
4. No plaintext API key exists at rest; rotation produces a new key and revokes
   the old one without downtime (`R`,`D`).
5. Every mutating endpoint still emits exactly one audit event, now attributable
   to a member, and the audit log is exportable (`I`).
6. Retention dry-run removes exactly the expected rows and audits the deletion
   (`I`).

**Principal risk.** RBAC arrives with a schema change that rewrites scoping.
*Mitigation:* the org root was fixed in v0.2.0 (ADR-0025) precisely so that
membership is additive.

**Delivered.** See `docs/RELEASE-0.8.0.md` for the stage-by-stage record
(exit criteria proven in `test_rbac_matrix.py`, `test_audit_log.py`,
`test_retention.py`, `test_multi_turn_runs.py`, `test_adversarial_packs.py`).

---

## v0.9.0 — Hardening

**Theme.** No new features. Everything proven, measured and documented.

**Scope.** No new requirements accepted. Bug fixes, performance, accessibility,
documentation, upgrade paths, security review.

**Exit criteria**

1. All `M` and `D` verification items from v0.2.0–v0.8.0 executed with recorded
   results attached to the release (`M`,`D`).
2. Trace detail p95 ≤ 2 s on a seeded 1M-span database; ingest ≥ 5,000 spans/s
   (`P`).
3. Zero data loss across a simulated 60-second API outage (`E`).
4. Air-gapped installation completes the full loop with egress blocked (`D`).
5. Backup → restore drill reproduces traces, datasets, runs, findings, audit and
   keys (`D`).
6. Zero open critical/high security findings; dependency policy met on both
   ecosystems (`S`).
7. axe clean on core flows; keyboard-only traversal of the run detail documented
   (`M`,`E`).

---

## v1.0.0 — Release

**Theme.** The public contract is frozen and supported.

**Exit criteria**

1. API, wire format, report schema and CLI verbs frozen under §9.9 of the spec
   (path-versioned, ≥ 90-day deprecation policy) (`S`).
2. `tracelab` on PyPI and `@tracelab/sdk` on npm, published with provenance (`D`).
3. All modules at or above their v1.0 requirement set **except M12**, which is
   explicitly `post-1.0` (ADR-0029) and documented as such in the README (`S`).
4. Security review complete: authz model, redaction corpus, dependency policy,
   secret handling (`R`).
5. Migration guide from every 0.x release, exercised against a real database (`D`).
6. Sustained 10M spans/day for 24 h with retention running and no data loss
   (`P`,`D`).

---

## post-1.0 — Alerts and incidents

M12 (alert rules, events, incidents, signed webhooks) is designed but explicitly
unscheduled until after 1.0: thresholds must be calibrated against the v0.7.0
benchmark before they may page a human (ADR-0029). The interim path for operators
is a scheduled `tracelab gate` run plus Prometheus rules they own. Then §12.2 of
the spec (SAML/SCIM, statistical significance, live tail, mobile, multi-region).

---

## The stack transition (explicit, reversible)

| Step | Gate | Reversible? |
| --- | --- | --- |
| 1. Build the Python service alongside the TS prototype | v0.2.0 exit criteria | yes |
| 2. Contribute the tables each release needs (ADR-0028) | per release | yes |
| 3. Reach feature parity for tracing: same fixtures through both | v0.4.0 exit criteria 1–4 | yes |
| 4. Point the dashboard at the Python API | v0.4.0 exit criterion 7 | yes (env var) |
| 5. Retire `apps/api/` and `packages/evaluators/` | v0.7.0 exit criteria | via git history |
| 6. Keep the TypeScript SDK in `sdks/ts/`, mirroring Python | v0.4.0 exit criterion 1 | not applicable |

---

## How work is scheduled

1. Requirement IDs from the spec (`PR-M<module>-<n>`) are the unit of scope; a
   milestone is "these IDs at these verification codes".
2. An ADR is required before any code that contradicts an accepted decision.
3. No milestone starts before the previous one's exit criteria are recorded in
   `CHANGELOG.md` — the criteria, not a date, are the gate.
4. A milestone that cannot be finished is split. It is never renamed: the
   numbers mean something (ADR-0026).
5. Tables are created by the release that queries them; the authoritative
   table-per-release schedule is
   [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) §1.2 (ADR-0028). A milestone's scope
   line and that table must agree — a disagreement is a bug in the milestone.
6. Alerting and incidents (M12) are post-1.0 and are not scheduled here at all
   (ADR-0029).
