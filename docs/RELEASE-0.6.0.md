# Release 0.6.0 — Errors and fault localisation

Authoritative scope: the v0.6.0 definition given at the start of this stage —
*find where and why a case failed* — read together with the roadmap's exit
criteria (`ROADMAP.md` §v0.6.0), which this release implements.

**Done when:** each deterministic analyzer finds its injected fault in the
demo agent and stays silent on the clean run; every finding carries at least
one evidence reference that resolves to a stored row; a model claim citing
evidence that does not exist is rejected.

## What this release adds

1. **Capture every failure.** The connector already classifies transport-level
   failures (`timeout`, `transport_error`, `auth_failed`, `rate_limited`,
   `client_error`, `server_error`, `invalid_json`, `empty_response`,
   `contract_mismatch`, `ssrf_blocked`, `credential_unresolved`). Diagnosis
   maps those onto a documented taxonomy and adds the in-target kinds the
   connector cannot see: tool exceptions (error spans), bad tool arguments,
   missing/unexpected tool calls, loops, retrieval misses (including empty
   retrieval), guardrail blocks, slowness, and wrong answers. See
   `docs/FAILURE_TAXONOMY.md`.
2. **A documented taxonomy, informed by published research.** Cemri et al.'s
   MAST taxonomy (14 failure modes in 3 categories, from 1,642 annotated
   multi-agent traces) and the SWE-agent/SWE-EVO execution-failure taxonomy
   inform the kind list and its grouping; every mapping is stated in the
   taxonomy doc with citations. Where MAST describes *cognitive* failures
   (theory-of-mind collapse, information withholding) that stored evidence
   cannot directly prove, the doc says so and maps to the nearest observable.
3. **Two stages.** Deterministic analyzers first — exceptions, error spans,
   retrieval miss, bad tool arguments, tool selection, loops, guardrail
   blocks, latency, divergence from passing siblings. Then an optional
   model-based attributor that sees only a redacted trace (secrets scrubbed,
   personal-data patterns redacted, fields truncated) and whose claims are
   validated against the evidence that actually exists.
4. **Output shape.** Per failed case: ranked findings (top suspects first),
   each with suspect component(s) and span(s), evidence references that
   resolve to stored rows (`span` / `score` / `case`), a confidence label
   (`high` / `medium` / `low`), and a suggested check. `inconclusive` is a
   first-class verdict when evidence is weak. At evidence level L0 the
   diagnosis says internal localisation is not possible and names no internal
   component. Model claims citing nonexistent evidence are rejected at write
   time and recorded as rejected claims.
5. **Target output is untrusted.** Everything from the target (outputs, span
   attributes, reasons) is rendered to the attributor inside explicit
   delimiters with an instruction to treat it as data, never as instructions.
   The attributor's reply is parsed as JSON only, schema-checked, and every
   cited span id must come from the span list actually sent.
6. **UI.** Run page: failure list grouped by cluster (kind), with counts.
   Case panel: expected vs actual, failed scores, timeline link to the
   stored trace, suspects with evidence, "Diagnose with model" and
   "Replay case" actions. Replay re-executes one case as a new single-case
   run against the same target version and metrics.

## Roadmap exit criteria → implementation

| Criterion | Where it lands |
| --- | --- |
| 1. Every finding ≥1 resolvable evidence ref; unresolvable rejected at write | `diagnosis_evidence` rows validated against stored rows at persist; model claims filtered to the span ids sent |
| 2. Error classes distinguished end to end, each with a fixture and a distinct finding kind | Taxonomy mapping (doc) + demo-fault fixtures per class |
| 3. At L0 no internal component named; L1-only evidence → `inconclusive` | `localisation: none` + L0 fixture test |
| 4. Credential rejection reported as `target.auth`, never a quality regression | `auth_failed` finding (suspect `target.auth`, transport cluster, separate from quality kinds) |
| 5. Identical inputs → identical findings/ordering/confidences (pure ranker) | Deterministic analyzers are pure functions of stored rows; fixed analyzer precedence |
| 6. Passing case → no finding; unavailable metrics on a passing case are not faults | Diagnosis only covers cases with an error status or a failed measured score |

Storage (migration 0010): `diagnoses`, `diagnosis_findings`,
`diagnosis_evidence` per the roadmap. Deterministic findings are computed
from stored rows and persisted on refresh; model findings are persisted when
the attributor runs. `GET /v1/runs/{id}/diagnosis` returns the stored
deterministic snapshot (computed live and flagged `stored: false` when no
snapshot exists yet).

## Stages

| Stage | What |
| --- | --- |
| 0 | Tracker + taxonomy doc with citations |
| 1 | Demo-agent fault modes: `loop`, `bad_tool_args`, `tool_error`, `no_documents`, `guardrail`, `rate_limit`, `empty_response` |
| 2 | Taxonomy mapping + deterministic analyzers + `GET` diagnosis endpoints + unit tests |
| 3 | Done-when integration tests: every analyzer finds its injected fault; silent on clean |
| 4 | Model attributor (redaction, untrusted-content handling, evidence validation) + `diagnoses` tables + `POST` diagnose |
| 5 | Replay one case (`POST .../replay`) |
| 6 | UI: cluster list on run page, case diagnosis panel, diagnose/replay actions |
| 7 | Close-out: full verification, docs, CHANGELOG |

## Decisions

- **Diagnosis kinds are a layer above connector `error_class`.** The stored
  connector vocabulary stays stable; `client_error` (4xx) maps to
  `client_rejected` and 5xx to `server_error` at diagnosis time, and LLM-span
  errors map to `target_error` — the roadmap's distinct classes without
  rewriting stored history.
- **The ranker is deterministic and pure.** Same rows in, same findings,
  ordering and confidences out. Analyzer precedence is fixed; ties break by
  evidence count. The model stage never overrides deterministic evidence — it
  appends its own findings, marked as model-attributed.
- **`inconclusive` is a verdict, not an error.** A failed case with no
  analyzer signal, or only low-confidence inference, reports exactly that,
  with what evidence was missing.
- **Guardrail blocks are fault-scoped in the demo.** The `guardrail` fault is
  the only time the demo emits a guardrail span; the clean architecture (and
  every existing graph assertion) is unchanged.
- **Replay is a new run, not a mutation.** It copies the dataset item into a
  fresh single-item version and runs the same target version and metrics, so
  the original run's evidence is never overwritten.

## Progress log

| Stage | What landed | Evidence |
| --- | --- | --- |
| 0 | Tracker + `docs/FAILURE_TAXONOMY.md` (MAST, SWE-agent/SWE-EVO informed) | — |
| 1 | Demo faults: `loop`, `bad_tool_args`, `tool_error`, `no_documents`, `guardrail`, `rate_limit`, `empty_response` | Fault smoke across span tree |
| 2 | Taxonomy mapping + pure analyzers + `GET` diagnosis endpoints | `test_diagnosis.py` (24 tests) |
| 3 | Done-when integration suite: every fault diagnosed, clean run silent, L0 inconclusive | `test_diagnosis_demo.py` (15 tests) |
| 4 | Migration `0010` (`diagnoses`/`diagnosis_findings`/`diagnosis_evidence`), evidence-checked writes, model attributor (redacted + delimited prompt, ghost-citation rejection), `POST` refresh + per-case diagnose | `test_attributor.py` (13) + `test_diagnosis_model.py` (4); SQLite migration gate green (22 tables), PG gate deferred to CI (no server binaries in sandbox) |
| 5 | Replay one case: fresh single-item dataset version + new run pinned to the original target version/metrics/judge (`POST .../replay`, 202, fresh side-effect confirmation) | `test_replay_reruns_one_case_against_current_behaviour` |
| 6 | UI: cluster chips + per-case diagnosis cards (expected vs actual, failed scores, suspects with trace links, rejected claims shown), diagnose-with-model and replay actions, snapshot refresh; proxy allow-list extended in the same commit | `tsc` clean, biome clean, vitest 151 passed, SSR render 20/20 checks |
| 7 | Close-out: `API_DESIGN.md` §14 rewritten to the shipped run-scoped endpoints, CHANGELOG v0.6.0 entry, demo README fault table extended, taxonomy wording aligned. Full gates run | ruff + format clean (142 files); mypy strict clean (backend/sdk/shared); parity holds; backend suite **534 passed, 178 skipped** (SQLite); langgraph 2p/2s; SDK 11p; quickstart **PASS 45s** (two earlier attempts failed on sandbox FUSE/SQLite lock contention, then passed); web `tsc`/biome clean, vitest **151 passed/8 skipped**, `next build` green; fresh SQLite migration `0001→0010` exercised by quickstart (Postgres gate deferred to CI — no server binaries in sandbox) |
