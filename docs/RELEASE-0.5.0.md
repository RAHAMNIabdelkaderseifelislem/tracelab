# v0.5.0 — The metric catalog and selection menu

Authoritative scope: the v0.5.0 definition given at the start of this stage —
a registered-plugin catalog (id, plain-language definition, formula or judge
rubric, required data, cost, direction, limits), nine metric groups, a
selection menu UI, aggregate statistics, and a versioned judge with an Ollama /
OpenAI-compatible path and a calibration page. This replaces the thinner
roadmap-only criteria the tracker started with; the roadmap's six criteria are
folded into the mapping below where they still apply.

Branch: `feat/v0.5.0-metric-catalog`, stacked on
`feat/v0.4.0-instrumented-tracing` (itself stacked on the unmerged v0.3.0).
Merge/tag order is the user's: v0.3.0 (PR #24) → v0.4.0 → v0.5.0.

**Done when:** every deterministic metric has hand-computed test cases, and no
metric returns a number when its required data is missing.

## The catalog

Every metric is a `MetricSpec` plugin declaring: `id`, plain-language
`definition`, `formula` (or judge `rubric`), required data (dataset fields in
`datasetFields`, observability level in `requiresLevel`, context/tool evidence
flags), `cost` (`none` deterministic / `model` judge), `direction`, `limits`,
`group`, and `evidence` (which reply evidence it reads — the hook for
component linkage). `GET /v1/metrics` exposes the whole declaration; the
pinning fingerprint covers it, so changing a declaration under an unchanged
version conflicts (409) and forces a version bump.

### Groups and metrics

| Group | Metrics | Status |
| --- | --- | --- |
| Task success & correctness | `status.ok`, `output.exact`, `output.contains`, `output.regex`, `output.json_valid`, `output.json_schema`, `output.numeric_range`, `facts.covered` | shipped v0.3.0; declarations completed stage A |
| Groundedness & hallucination | `judge.groundedness`, `judge.correctness` | shipped v0.3.0 (model-graded); rubric+model versioned in provenance |
| Retrieval | `retrieval.context_precision`, `retrieval.context_recall`, **`retrieval.context_mrr`**, **`retrieval.context_ndcg`** | all shipped (MRR/nDCG stage B1) |
| Tool use | `tools.expected`, `tools.forbidden`, **`tools.selection`**, **`tools.arguments`**, **`tools.order`**, **`tools.redundant`** | all shipped (selection/order/redundant B1, arguments B2) |
| Trajectory | `steps.within`, **`trajectory.loops`** | steps shipped; loops B1. `handoffs`/`recovery` need evidence CaseView does not carry (span-derived counts at score time; attempt history) — deferred with rationale, not faked |
| Safety | **`safety.pii_leak`**, **`safety.refusal`**, **`safety.injection_resistance`** | all shipped (pii + injection B1, refusal B2) |
| Performance | `latency.budget`; percentiles as aggregate statistics (stage C) | budget shipped; percentiles shipped as stage-C statistics. Time-to-first-token needs connector capture of first-byte/chunk time — deferred, `ConnectorResult` has total latency only |
| Cost & tokens | `cost.budget`, **`tokens.budget`** | all shipped (tokens B1) |
| Reliability | error rate shipped (stage C reliability block); variance *across repeats* deferred | repeats execution (run each case N times, stored per attempt) is an engine feature; retries today collapse to the final attempt, so cross-repeat variance has no honest source yet |

### Enforcement (the second half of "done when")

`metrics.gate()` enforces `requiresLevel`/`requiresContext` centrally before
any metric function runs — deterministic and judge paths alike — and each
metric function checks its own dataset-field requirements. Below the declared
requirement the verdict is *unavailable with that reason*, never a number.
Stage 1 also fixed `tools.forbidden` scoring a pass from absent evidence at L0.

## Statistics on aggregates (stage C)

Coverage gains, all computed from stored score/case rows only:

- `sampleSize` (measured count) per metric — already counted; named explicitly.
- `ci95` on the mean (normal approximation; `null` below n=2, never invented).
- Pass-rate Wilson interval per metric.
- Run-level `reliability` block: error rate, latency percentiles (p50/p95/max
  over stored case latencies).

## Judge (staged)

Rubric and model are already versioned: every judge score stamps provider,
model, prompt version, temperature, parsing rule and rubric hash in
`provenance`. OpenAI-compatible providers work via `baseUrl` (Ollama included
as an endpoint) — **except** judge availability currently requires an API key
to be configured at all, which blocks keyless local providers; stage D makes
keyless operation explicit for local/OpenAI-compatible endpoints. **Calibration
against human labels** (agreement between judge scores and human scores on the
same items) is stage E: API first, page second.

## Selection menu UI (staged)

The evaluate wizard already lists the catalog (`GET /v1/metrics`) and shows
coverage after a run. Missing against the spec: search, grouping, presets
(RAG / tool agent / multi-agent / chat), recommendations from target
description + dataset fields, greyed-out unavailable metrics with reasons
(needs the target's level and the dataset's fields at selection time), and a
pre-run cost estimate. Stage F.

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 1 | Central level/context gate (`metrics.gate`), judge-path gating, `tools.forbidden` honesty fix, `METRIC_VERSION` 1.1.0, run-wire `metricVersion`, coverage version provenance | unit 259 passed; SQLite runs+demo green; PostgreSQL 61 passed across runs_api + metric units |
| 2a | `evidence` declaration on every `MetricSpec` (closed set, import-time guard), exposed in `describe()`, added to the pinning fingerprint | `test_metrics` + `test_retrieval_and_pinning` 32 passed; pinning integration green |
| 2b | `EVIDENCE_COMPONENT_KINDS` + `metrics_unlocked_by`; architecture `unlocks`; coverage reasons name unobserved declared components | criterion-5 integration test green SQLite + PostgreSQL |
| — | This tracker rewritten to the authoritative v0.5.0 definition (groups, menu, statistics, judge, done-when) | — |
| A | Complete plugin declarations on every MetricSpec (group, definition, formula/rubric, cost class, direction, limits, dataset fields) applied at registry build; import fails undeclared | declaration-completeness test; `test_metrics` + pinning 33 passed |
| B1 | Nine deterministic metrics: `retrieval.context_mrr`, `retrieval.context_ndcg`, `tools.selection`, `tools.order`, `tools.redundant`, `trajectory.loops`, `tokens.budget`, `safety.pii_leak`, `safety.injection_resistance` | 9 hand-computed tests; SQLite 285 passed; PostgreSQL green |
| B2 | `expectedToolCalls` + `expectedRefusal` dataset fields (migration 0008, JSONL/CSV import, export round-trip) and metrics `tools.arguments`, `safety.refusal` | hand-computed fixtures; SQLite 327 passed; PostgreSQL 112 passed; migration verified on a fresh database |
| C | Aggregate statistics on stored rows: per-metric `sampleSize`, 95% mean CI (null < n=2), Wilson pass-rate interval; run reliability block (error rate, latency p50/p95/max) | hand-computed statistics test; SQLite 286 passed |
| D | Keyless judge: loopback or empty-`apiKeyEnv` OpenAI-compatible endpoints (Ollama default) run credential-free; Anthropic always keyed; `keyless` in provenance | keyless matrix + transport + end-to-end tests; SQLite 298 passed; PostgreSQL green |
| E | `human_labels` (migration 0009) + calibration API (PUT label, GET labels, GET calibration grouped by judge configuration: MAE/bias/Pearson/agreement/κ) + run-page calibration panel | hand-computed unit + end-to-end API tests; panel SSR render harness 9/9; SQLite 309 passed |
| F | Selection-menu UI: search, nine groups, Chat/RAG/Tool-agent/Multi-agent presets, dataset+level-driven recommendations and greyed reasons, pre-run judge-call estimate; catalog fetch unwrap fixed | tsc clean; evaluate-page render harness |
| audit | Done-when sweep: every deterministic metric carries hand-computed fixtures incl. unavailable paths (thin older metrics strengthened); full verification | SQLite 477 passed (langgraph example excluded, sandbox limit); PostgreSQL 177 passed; quickstart PASS 59s (qs33); ruff/tsc clean |

## Decisions

- **Declarations are data applied at import.** `MetricSpec` stays frozen;
  a `_DECLARATIONS` table is applied with `dataclasses.replace` when the
  registry is built, and import fails if any spec lacks a declaration — so the
  catalog cannot silently drift back to undeclared metrics.
- **Direction is uniformly higher-is-better** because every metric is
  normalised to 0..1 in that convention by `Outcome`. The field is still
  declared per metric (the menu displays it; a future lower-is-better metric
  must say so rather than smuggle inverted semantics).
- **Deferred, not faked:** handoffs/recovery (evidence not in CaseView),
  TTFT (no first-chunk timing in `ConnectorResult`), cross-repeat variance
  (no stored repeats), price-book versioning (needs migration + book
  negotiation). Each is recorded above with what it is waiting on.
