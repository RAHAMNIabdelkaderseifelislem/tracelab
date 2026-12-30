# v0.5.0 — The metric catalog

Theme (from `ROADMAP.md`): metrics become a versioned product surface with
declared requirements, not constants in code. Branch:
`feat/v0.5.0-metric-catalog`, cut from `feat/v0.4.0-instrumented-tracing`
(which is itself unmerged — squash-merge order is v0.3.0 → v0.4.0 → v0.5.0,
and each rebase drops the already-merged commits). Spec requirements:
PR-M19-16…19, M05/M06/M07 pieces as listed in the roadmap's v0.5.0 scope.

Status vocabulary follows `RELEASE-0.4.0.md`: **done** (built and verified),
**staged** (in progress on this branch), **open** (not started).

## Where we actually start

Much of the catalog surface already shipped in v0.3.0, because the run engine
needed it: the catalog lives in `evaluation/metrics.py` as `MetricSpec`
records with `requires_level` / `requires_expected` / `requires_context` /
`default_threshold` / `params`, exposed by `GET /v1/metrics`; pinning exists
(`POST /v1/metrics/versions`, fingerprint-conflict refusal); every stored case
score quotes `METRIC_VERSION`; run creation stamps `metricVersion` into the
run's config; unknown-model cost is `None` in the price book
(`shared/src/tracelab_core/cost.py`, tested); coverage is computed from stored
score rows only. The gap analysis below is against the roadmap's six exit
criteria, not against a blank page.

## Exit criteria

| # | Criterion (roadmap) | Status |
| --- | --- | --- |
| 1 | Each catalog entry declares the observability level it needs; a metric run below its level is unavailable **with** that reason, never zero | **done** (stage 1) — declarations existed; enforcement was per-metric folklore. `metrics.gate()` now enforces `requires_level` and `requires_context` centrally for deterministic metrics and before any judge call. Fixed in passing: `tools.forbidden` scored a measured pass at L0 from absent evidence |
| 2 | The nine deterministic metrics of PR-M19-18 pass their fixtures, incl. `latency_budget` and expected-tool-called | **done** — the catalog carries 15 deterministic metrics; fixtures in `tests/unit/test_metrics.py` + `test_retrieval_and_pinning.py` (negative cases first, per that file's doctrine) |
| 3 | Every run stores the catalog version it used; a catalog change is a new version, not an edit | **done** — stamped at creation (`config.metricVersion`), quoted per stored score, surfaced top-level on the run wire (stage 1), and coverage now reports the run's version rather than the live one. Semantics changes bump `METRIC_VERSION` under the pinning conflict rule |
| 4 | Cost/token metrics report `null` for an unknown model rather than `$0`, asserted at API and report | **done** — price book returns `None` (`test_cost.py::test_unknown_model_is_none_not_zero`); span `costUsd` is pruned when absent |
| 5 | Each component in the architecture map lists the metrics it unlocks at each level; asking for a metric whose component is unobserved names that component in the unavailability reason | **done** (stages 2a+2b) — catalog declares `evidence`; the architecture report lists per-component `unlocks` by producing kind; coverage reasons for unavailable metrics name the declared component(s) of the producing kind when none was observed in the run |
| 6 | A run report is re-derivable from stored rows alone — no recomputation from live data | **done** — `evaluation/service.py::coverage` reads `CaseScore` rows only (stage 1 removed its one live-data leak: the version stamp) |

## Stage 1 — declared requirements, actually enforced (landed)

- `evaluation/metrics.py`: `LEVEL_ORDER`, `gate(spec, case)`, applied by
  `evaluate()`; `_tools_expected`'s bespoke L0 check removed (subsumed);
  `METRIC_VERSION` 1.0.0 → **1.1.0** (scoring semantics changed: gated metrics
  flip measured→unavailable below their declared level).
- `evaluation/service.py`: the same gate runs before the judge dispatch, so
  `judge.groundedness` below L1 — or with no retrieved documents — is
  unavailable without paying for a judge call.
- `runs/engine.py`: `metricVersion` surfaced at the top level of the run wire.
- `evaluation/service.py::coverage`: reports the run's stamped catalog
  version, not the process's live one.
- Evidence: `tests/unit` 259 passed (incl. 3 new gate tests:
  `test_below_the_declared_level_is_unavailable_never_a_pass`,
  `test_the_context_requirement_is_gated_too`,
  `test_the_gate_applies_to_every_declared_level`); SQLite
  `test_runs_api` + `test_demo_agent_example` green; PostgreSQL
  `test_runs_api` + the two metric unit files green (61 passed).

## Stage 2 — component ↔ metric linkage (design note, open)

Criterion 5 needs a declared relationship between metrics and the evidence
that feeds them. The honest unit is not the component *name* (metrics run on
reply fields, not on spans) but the **evidence source** a metric reads:

| Metric family | Evidence it reads | Component that provides it |
| --- | --- | --- |
| `tools.*`, `steps.within` | tool calls / step count in the reply | the tool-using agent components |
| `retrieval.*`, `judge.groundedness` | retrieved documents (`context`) | the retriever component |
| `cost.budget` | reported cost | the model-calling component (writer) |

Two deliverables, deliberately separate:

1. **Catalog side** (data, no behaviour change) — **done in stage 2a**: each
   `MetricSpec` declares `evidence` from the closed set `EVIDENCE_KINDS`
   (`transport`, `output`, `latency`, `cost`, `tool_calls`, `steps`,
   `context`), exposed by `GET /v1/metrics` and covered by the pinning
   fingerprint, so redeclaring evidence under an unchanged version conflicts
   (409) like any other declaration change. Landed within 1.1.0: stage 1
   created that version on this unmerged branch, so no pin of it can exist
   yet to contradict.
2. **Report side** — **done in stage 2b**: `EVIDENCE_COMPONENT_KINDS` maps
   evidence to producing kinds (`context`→retriever, `tool_calls`→tool/agent,
   `steps`→agent, `cost`→llm/agent; transport/output/latency are reply-level
   and map to no component). Declared and observed component rows carry
   `unlocks` (metrics whose evidence that kind produces, aliases
   canonicalised). In coverage, an unavailable metric whose declared
   producing component(s) were all unobserved in the run gets its reason
   suffixed `(declared component(s) X unobserved in this run)`. Annotation
   only — CaseView remains reply-based; span-derived evidence as a *scored
   input* stays a later release's decision, recorded here so nobody backdoors
   it.

Watch-out: component linkage by *kind* is a heuristic (two retrievers, one
observed). The report must say "a retriever component" unless the metric names
a specific component id in its params. Precision here is the whole point of
the release.

## Roadmap scope items assessed (not exit criteria)

- **M05 price-book versioning — deferred, deliberately.** The book is a
  process-local dict (`shared/src/tracelab_core/cost.py`); spans record the priced
  `costUsd` but not which book version produced it, and `reprice_trace` recomputes
  from the current book. Proper versioning needs a migration (a pricing version on
  the span) plus SDK/server book negotiation — a design decision, not a patch, and
  none of the six exit criteria depend on it. Unknown-model `null` (criterion 4)
  is unaffected.
- **M06 percentiles — satisfied at project level.** `/v1/stats` reports p50/p95
  latency over the window (v0.1 parity). Run coverage reports measured-only means;
  per-run percentiles are not in the exit criteria and nothing here pretends
  otherwise.
- **M07 retrieval provenance — present where it is scored.** Judge scores stamp
  provider/model/rubric provenance; retrieval metrics carry their counts in the
  reason text (`3/5 retrieved document(s) were relevant`).

## Decisions

- **Gate in one place, reason names requirement + actuality.** Per-metric
  bespoke unavailability checks for *field absence at sufficient level* stay
  (e.g. cost.budget at L1 with no cost reported); the gate owns *level/context
  requirement* failures. Order matters: gate first, so the reason is always
  the most fundamental unmet requirement.
- **Version bump on enforcement change.** 1.1.0, per the catalog's own
  doctrine in `catalog.py`: the pinning fingerprint would (correctly) refuse
  to re-pin changed semantics under an old version.
- **`LEVEL_ORDER` duplicated, deliberately.** `evaluation/metrics.py` must not
  import `runs/` (the engine imports this module); three literals with a
  comment beat a cycle. (Pre-existing duplicates in `runs/engine.py` and
  `runs/evidence.py` are noted, not consolidated here.)

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 1 | Central level/context gate (`metrics.gate`), judge-path gating, `tools.forbidden` honesty fix, `METRIC_VERSION` 1.1.0, run-wire `metricVersion`, coverage version provenance | unit 259 passed; SQLite runs+demo green; PostgreSQL 61 passed across runs_api + metric units |
| 2a | `evidence` declaration on every `MetricSpec` (closed set, import-time guard), exposed in `describe()`, added to the pinning fingerprint | `test_metrics` + `test_retrieval_and_pinning` 32 passed; `test_dataset_features_api` (pinning) green; ruff clean |
| 2b | `EVIDENCE_COMPONENT_KINDS` + `metrics_unlocked_by`; architecture `unlocks` on declared and observed rows; coverage reasons name unobserved declared components | `test_architecture_api` 6 passed incl. new criterion-5 test (SQLite) and green on PostgreSQL with `test_runs_api` (42 passed); unit architecture+metrics 29 passed |
| 2b+ | Close-out: web `unlocks` in types + graph tooltips; scope assessment (price-book versioning deferred with rationale); changelog | `tsc --noEmit` clean; full SQLite suite 442 passed / 156 skipped (langgraph file excluded for sandbox memory, green standalone) |
