# Release 0.7.0 — Fault-injection benchmark and regression gate

Authoritative scope: the v0.7.0 definition — *prove the gate catches real
regressions and stays quiet on controls, then let it block a pull request* —
read together with the roadmap's exit criteria (`ROADMAP.md` §v0.7.0), which
this release implements.

**Done when:** one command reproduces the benchmark; a seeded regression
blocks CI (gate exit 1) while the control passes (exit 0); an undersized
sample is `inconclusive` (exit 2).

## What this release adds

1. **Fault-injection benchmark** (`tools/benchmark/`). Every demo fault
   (16, incl. the clean control) × every golden item, diagnosed end to end
   through the real API and ingestion path. Reports top-1/top-3 kind
   accuracy and top-1 component accuracy per fault, false-positive rate on
   controls, for rules-only, model-only and combined rankings. A held-out
   item split is scored separately and never tuned against. Results are
   published as measured, including the bad numbers.
2. **Run comparison + baselines.** Named baselines (promote a run, list,
   resolve) and a comparison document: per-metric deltas, per-case
   transitions (newly failing / fixed / still failing), architecture diff,
   and cross-run localisation that separates *systematic* failures
   (metric fails on (nearly) every measured case → target behaviour, one
   finding) from *case-specific* failures (one case → its input or
   expectation), with different components and wording.
3. **Gate.** `tracelab gate` CLI: baseline vs candidate → verdict
   `pass` (0) / `regression` (1) / `inconclusive` (2), human summary,
   JSON report, self-contained HTML report. Example GitHub Actions
   workflow (dispatch-driven) + `docs/GATE.md` (scheduled gate as the
   pre-1.0 alerting primitive, ADR-0029).
4. **Prompt/config registry (M10).** `prompts`, `prompt_versions`
   (immutable), `prompt_aliases` (movable pointers), `config_versions`:
   tables, CRUD + alias resolution endpoints.
5. **Calibration check in CI.** `scripts/check_calibration.py` computes
   Cohen's κ on a committed reference corpus and fails below 0.60; plus a
   provenance/determinism test for `model_graded` judge scores.

## Exit criteria (roadmap) → stages

| # | Criterion | Stage |
| --- | --- | --- |
| 1 | Benchmark localises seeded defects to the correct component; no finding on control | 1 |
| 2 | 20% seeded drop → exit 1; control → 0; undersized → 2 (fixtures) | 4 |
| 3 | Cross-run localisation: systematic vs case-specific, distinct components/wording | 2 |
| 4 | Calibration in CI fails below κ < 0.60 on the reference corpus | 5 |
| 5 | Judge score is `model_graded` with provenance; deleting the judge leaves deterministic results byte-identical (provenance shipped in v0.5.0; test added here) | 5 |
| 6 | CI blocks a PR in the example workflow, then unblocks after the fix — recorded | 4 |
| 7 | Scheduled `tracelab gate` documented as the pre-1.0 alerting primitive | 4 |

## Stages

| Stage | What |
| --- | --- |
| 0 | Tracker (this doc) |
| 1 | Benchmark corpus + harness + frozen results (before the gate exists, per the roadmap risk mitigation) |
| 2 | Baselines table + promote/list API + run comparison (deltas, transitions, architecture diff, systematic vs case-specific) |
| 3 | Prompt/config registry: tables, versions, aliases, endpoints |
| 4 | Gate engine + `tracelab gate` CLI (exit codes, JSON/HTML reports) + Actions example + seeded-regression proof |
| 5 | Calibration CI check + judge provenance/determinism test |
| 6 | Close-out: schema/API docs, CHANGELOG, full verification |

## Decisions

- **Benchmark before gate.** The corpus and its results are committed
  (stage 1) before any gate code exists, and expected labels are frozen in
  the corpus module — the numbers cannot be tuned into existence after
  the fact.
- **Held-out split.** Golden items 0/1/3 (refunds, shipping, A-1001) are
  the tune set; 2/4/5 (pricing, A-9999, bitcoin) are held out. Headline
  numbers are the held-out ones; per-fault rows show both counts. No
  analyzer changes are made from held-out results in this release.
- **Model mode is live-only.** The benchmark measures model-only and
  combined rankings only when a judge is configured
  (`TRACELAB_BENCH_JUDGE`, a JudgeConfig JSON). Without one, those columns
  are recorded as `unavailable` with the reason — never faked with a stub.
- **Ground truth is per (fault, item).** The demo routes by lane, so a
  fault affects only the items on its lane (e.g. `hallucinate` rewrites
  the refunds answer only). Unaffected items under a fault score as
  controls (any finding is a false positive). `flaky` is scored on the
  cases that actually errored (`server_error`), since request parity
  under concurrency is not a property a corpus can freeze.
- **Gate thresholds are explicit and conservative.** Default
  `--max-drop 0.05` (absolute mean drop on a gated metric, both sides
  measured) and `--min-measured 3` (below → `inconclusive`). A systematic
  newly-failing metric also trips `regression` regardless of drop size.
- **Calibration corpus is a disclosed fixture.** The CI check runs the κ
  pipeline over committed (judge, human) verdict pairs so the *mechanism*
  (compute + threshold + exit code) is proven in CI. Real calibration
  comes from operator labels through the existing calibration API.
- **No web UI for comparison/gate in 0.7.0.** The HTML report is the
  human-readable surface; the API + CLI are the machine surfaces.

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 0 | Tracker | — |
| 1 | Benchmark (`tools/benchmark/`): frozen corpus (16 faults × 6 items, tune/held-out split), one-command harness, published results. Rules (held-out): top-1 kind **100%** (26/26), top-1 component 96%, FPR **0%**; overall top-1 kind 98% (54/55) — misses: `bad_tool_args` (golden dataset lacks `expectedToolCalls`) and `drop_tool` component (router, not order-agent), both documented in the results. Model modes unavailable (no judge configured) | `docs/benchmarks/v0.7.0-results.md`; scoring unit tests (7) + pipeline smoke test green; full run reproduced identically (~40s) |
| 2a | Baselines: migration `0011`, `baselines` table + promote/list/get/delete endpoints (per-project names, 409 on duplicate), `bsl` id prefix | `test_baselines.py` (3 passed); migration gate green (23 tables) |
| 2b | Run comparison (`GET /v1/runs/{id}/comparison?baseline=`): metric deltas, per-case transitions (newly failing/fixed/…), architecture diff, cross-run localisation — systematic (≥80% measured cases failing vs quiet baseline → `target`) vs case-specific (→ `dataset_item`) | `test_comparison.py` unit (6) + integration (4): clean-vs-self quiet, hallucinate → case-specific, slow → systematic |
| 3 | Prompt/config registry (roadmap M10): migration `0012`, `prompts` + immutable `prompt_versions` + movable `prompt_aliases` + `config_versions` (`prm/prmv/pal/cfgv` prefixes); CRUD/alias/resolve endpoints, per-project scoping. System prompts shipped in code keep their version constants; the registry mirrors operator prompts under change control | `test_prompts.py` (4); migration gate green (27 tables) |
| 4 | Gate engine + `tracelab gate` CLI: verdicts pass(0)/regression(1)/inconclusive(2)/error(3), drop trigger (`--max-drop 0.05`, `--min-measured 3`) + systematic-localisation trigger, JSON + self-contained HTML reports, baseline by name or run id; dispatch/schedule Actions example + `docs/GATE.md` (scheduled gate = pre-1.0 alerting primitive, ADR-0029). The recorded-proof driver caught a real bug: migrations 0009/0010 created NOT NULL timestamp columns without the models' server defaults (invisible to `create_all` tests) — repaired in `0013_timestamp_defaults`, `0011`/`0012` fixed in place, and `check_migrations.py` now compares server defaults model-vs-migrated | `test_gate.py` unit (19) + `test_gate_cli.py` integration (6); migration gate green with the new default check; recorded run in `examples/gate-regression/transcript.md`: control 0, hallucinate 1, fixed 0 |
| 5 | Calibration CI check: `scripts/check_calibration.py` computes Cohen's κ (the production `cohens_kappa`) over `scripts/calibration_corpus.json` — a disclosed synthetic corpus (seed 20270101, 240 pairs, known 12% disagreement; measured κ = 0.74, agreement 87.1%), exits 1 below κ 0.60 / on degenerate or undersized corpora, 2 on IO errors; wired into the CI sqlite job. Plus the criterion-5 test: judge scores are `model_graded` with model/promptVersion/params/parsingRule/rubricHash provenance, and deterministic scores are byte-identical with the judge present, absent, and after deleting its rows | `test_calibration_check.py` (8: pass/fail/threshold/degenerate/undersized/IO + committed-corpus band 0.60 ≤ κ < 0.95) + `test_judge_determinism.py` (1) |
| 6 | Close-out: `API_DESIGN.md` §20 (baselines/comparison/registry as built; render endpoint and snapshot baselines recorded as planned-vs-built deltas), `DATABASE_SCHEMA.md` as-built note for migrations 0011–0013, CHANGELOG v0.7.0 entry, workspace versions bumped to 0.7.0 (`packages/{core,evaluators,sdk}` + `apps/api` + `apps/web` + lockfile; release workflow verifies packages against the tag). Full verification green (below). Also fixed en route: benchmark tools brought under the root ruff config CI enforces (renderer output verified byte-identical to the frozen results afterwards), and a pre-existing test time-bomb (`?from=2027-01-01` hardcoded bound in `test_ingest_and_query`) made clock-independent | Backend full suite **593 passed, 195 skipped** (SQLite); mypy clean (75 files); root `ruff format --check` + `ruff check` clean; migration gate green incl. server-default comparison (27 tables); calibration κ = 0.7418 exit 0; web typecheck + `npm ci --dry-run` clean |

All seven roadmap exit criteria are met and evidenced by the stages
above; the branch is ready to merge and tag `v0.7.0`.
