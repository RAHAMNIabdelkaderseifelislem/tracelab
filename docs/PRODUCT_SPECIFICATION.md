# TraceLab — Product Specification

**Observe. Evaluate. Improve.**

| | |
| --- | --- |
| **Document** | PRODUCT_SPECIFICATION.md |
| **Version** | 1.1.0 (planning baseline; adds M19 and the milestone re-basing) |
| **Status** | Approved for planning — implementation tracked per milestone |
| **Date** | 2026-12-27 |
| **Owner** | Principal Product Architect, TraceLab |
| **Audience** | Maintainers, contributors, design partners, technical evaluators |
| **Supersedes** | ROADMAP.md for **requirement content**; the milestone **schedule and exit criteria** are authoritative in [ROADMAP.md](../ROADMAP.md), which mirrors §14. A conflict between the two is a bug in the newer file |
| **Change control** | Any behavioural change to a shipped requirement requires an amendment here first, then a CHANGELOG entry. Requirement IDs are stable forever; retired requirements are marked `[WITHDRAWN]`, never renumbered. |
| **1.1.0 changes** | Adds **M19 Target Evaluation** (target registry, connectors, black-box and instrumented runs, architecture map, fault localisation, metric catalog); re-bases every `Rel` value onto the milestone schedule 0.2 → 1.0; moves the MVP to v0.3.0 (ADR-0026); makes the organisation the tenancy root (ADR-0025); makes Python the canonical SDK (ADR-0027); defers alerts and incidents beyond 1.0 (ADR-0029) |

---

## Table of contents

1. [Executive summary](#1-executive-summary)
2. [Vision and positioning](#2-vision-and-positioning)
3. [Product principles (and how each one is enforced)](#3-product-principles-and-how-each-one-is-enforced)
4. [Target users and personas](#4-target-users-and-personas)
5. [Scope: what TraceLab is and is not](#5-scope-what-tracelab-is-and-is-not)
6. [Canonical domain model](#6-canonical-domain-model)
7. [Verification method taxonomy](#7-verification-method-taxonomy)
8. [Module specifications (M01–M19)](#8-module-specifications-m01m19)
9. [Non-functional requirements](#9-non-functional-requirements)
10. [User journeys](#10-user-journeys)
11. [MVP boundaries](#11-mvp-boundaries)
12. [Out-of-scope functionality](#12-out-of-scope-functionality)
13. [Competitive differentiation](#13-competitive-differentiation)
14. [Milestones v0.1.0 → v1.0.0](#14-milestones-v010--v100)
15. [Requirements traceability](#15-requirements-traceability)
16. [Product success metrics](#16-product-success-metrics)
17. [Risks and open questions](#17-risks-and-open-questions)
18. [Appendix A — wire format, error taxonomy, glossary](#18-appendix-a--wire-format-error-taxonomy-glossary)

---

## 1. Executive summary

TraceLab is a self-hostable, provider-independent observability and continuous
evaluation platform for LLM applications and AI agents. It answers three
questions, in order, for every team that ships model-driven software:

1. **What actually happened?** — traces, spans, generations, tool calls,
   retrievals, token usage, cost and latency, captured from any provider or
   framework.
2. **Was it good?** — evaluation of real traffic and curated datasets with
   deterministic metrics and optional model-graded judges.
3. **Did it get worse?** — versioned datasets, experiments, baselines, drift
   detection and a CI gate that blocks a release when quality regresses.

The product's distinctive claim is not "we show traces". It is that every
number TraceLab displays is **measured, attributed and reproducible**, and that
every failure is accompanied by **evidence you can click through to**. Where a
value cannot be measured, TraceLab reports that it is unknown rather than
substituting a plausible-looking zero.

TraceLab ships as open source (MIT), runs on a single Postgres instance, and
imposes no provider, framework or hosting lock-in. The deterministic core —
ingestion, storage, metrics, evaluators, regression gates — works with no AI
model in the loop at all; AI assistance is an opt-in layer on top.

This specification defines the complete product across eighteen modules, states
a verifiable acceptance criterion for every requirement, and sequences delivery
from the shipped `v0.1.0` alpha to a stable `v1.0.0`.

---

## 2. Vision and positioning

### 2.1 Vision statement

> Any team that ships an LLM feature can, in under fifteen minutes, see what
> their system actually did, prove whether it was good, and prevent quality from
> silently regressing — without sending their data to a vendor or adopting a
> framework they did not choose.

### 2.2 Positioning statement

**For** AI developers, AI engineering teams, LLM application developers,
research engineers and companies operating agentic systems
**who** need to operate model-driven software with engineering discipline,
**TraceLab** is an open-source observability and continuous evaluation platform
**that** measures every request, evaluates quality reproducibly, and gates
releases on regressions — with evidence attached to every claimed failure.
**Unlike** closed SaaS evaluation suites and single-purpose tracing tools,
TraceLab is provider- and framework-independent, self-hostable under MIT, and
deliberately refuses to display any metric it cannot justify.

### 2.3 The problem, precisely

LLM applications fail differently from conventional software. There is no stack
trace for "the answer was subtly wrong". The observable failure modes are:

| Failure mode | Current industry coping mechanism | Why it fails |
| --- | --- | --- |
| Silent quality drift after a prompt or model change | Manual spot checks, vibes | Not detected until users complain |
| Cost explosions from long contexts or retry storms | Provider dashboards and alerts | Per-provider, disconnected from quality |
| Latency regressions from an extra retry or tool call | APM tools | Blind to generations, useless for attribution |
| Multi-step agent failures | Reading raw logs | No structure, no causality, no replay |
| Non-reproducible evaluations | Ad-hoc notebooks | Cannot tell improvement from noise |
| Unverifiable quality claims | Vendor dashboards | Opaque scoring, no evidence |

### 2.4 Product promise

Three guarantees, stated as product obligations rather than aspirations:

- **P1 — Every number is measured.** Any displayed value traces to stored raw
  data; unmeasurable values render as *unknown*, never as zero or an estimate
  presented as fact.
- **P2 — Every claim is attributable.** A quality change is attributable to a
  specific experiment, dataset version, prompt version, model and time window.
- **P3 — Every failure is evidenced.** A diagnosed failure links to the exact
  trace, span, score, evaluator version and comparison that produced it.

---

## 3. Product principles (and how each one is enforced)

A principle without an enforcement mechanism is marketing. Each principle below
states what it forbids, what it forces architecturally, and how compliance is
verified.

| # | Principle | What it forbids | Architectural consequence | Verification |
| --- | --- | --- | --- | --- |
| PP-1 | **Provider independence** | Provider SDKs inside the ingestion path; provider-specific schemas as the source of truth | TraceLab owns its wire format; provider data is mapped at the edge. Model registry is data, not code branches | Contract tests: identical trace shape from OpenAI, Anthropic, Gemini, Bedrock, Mistral and a local model fixture (`C`, `I`) |
| PP-2 | **Framework independence** | Requiring LangChain/LlamaIndex/Vercel AI to use the product | SDK is plain functions over a documented wire format; framework adapters are thin, optional packages | An integration test that emits a trace with **no** framework installed (`E`) |
| PP-3 | **Self-hostability** | Cloud-only features, telemetry phones-home, licence gates | Single Postgres dependency; one-command local stack; all modules executable offline | Air-gapped install drill: no outbound network, full loop works (`D`) |
| PP-4 | **Reproducibility** | Unpinned datasets/prompts/models in experiments; non-deterministic eval ordering | Every experiment references immutable versions; canonical JSON; stable sort orders; seeded sampling | Re-running a stored experiment reproduces identical scores bit-for-bit (`Q`, `F`) |
| PP-5 | **Evidence-based diagnosis** | "The model got worse" without artifacts | Diagnosis output is a graph of artifact references (trace/span/score/evaluator/version/diff), never prose alone | Every diagnosis finding must resolve to ≥1 stored artifact ID; a finding with no evidence fails validation (`I`) |
| PP-6 | **Explicit failure reporting** | Swallowing errors; empty states that look like healthy zeros | Failure taxonomy with machine-readable codes; partial results are labelled partial | Fuzz/injection suite: every failure path returns a typed code, never a silent empty success (`F`, `I`) |
| PP-7 | **Security and privacy by design** | Sending raw secrets or PII to storage; long-lived broad keys; cross-tenant reads | Redaction before transmission; hashed API keys; project-scoped tenancy enforced in the data layer | Redaction corpus suite + cross-tenant access matrix tests (`Q`, `I`, `R`) |
| PP-8 | **Deterministic core functionality** | Randomness, wall-clock or float-format drift in stored results | Deterministic evaluators, canonical serialisation, explicit time source, sorted iteration everywhere | Golden-file tests for every deterministic evaluator; same input twice → identical bytes (`C`, `F`) |
| PP-9 | **Optional AI-assisted evaluation** | Model-graded scores silently mixed with deterministic ones; AI required for any workflow | Judges are a distinct evaluator kind, versioned and labelled; every AI-derived score is marked `model-graded` | A run built only from deterministic evaluators must execute with zero model credentials present (`E`) |
| PP-10 | **No hidden or fabricated metrics** | Zero for unknown values; composite scores without a disclosed formula; extrapolated costs | `null` is a first-class value end-to-end; aggregates expose sample counts and denominators | Audit test: seeded data with unknown costs must render `unknown`, aggregated totals must exclude and count them (`U`, `E`) |

### 3.1 Metrics truth rules (normative)

These rules are binding on every module, API field and UI surface:

- **MT-1 Unknown ≠ zero.** A cost, latency or score that was not measured is
  stored and returned as `null` and rendered as *unknown*. `0` means exactly
  zero.
- **MT-2 Every aggregate carries its denominator.** Any average, rate or
  percentile is accompanied by the sample count and the number of excluded
  unknowns.
- **MT-3 No composite metric without a published formula.** Any "quality score"
  is either a documented arithmetic mean of named evaluators or is not shown.
- **MT-4 Model-graded scores are labelled.** Source and evaluator version travel
  with every score; the UI distinguishes `deterministic` from `model-graded`.
- **MT-5 Cost is computed from a versioned price book.** Each stored cost records
  the price-book version used, so historical cost remains explainable after a
  price change.
- **MT-6 No extrapolation presented as measurement.** Sampling and truncation are
  surfaced as such ("sampled 10% of traffic", "payload truncated at 10k chars").
- **MT-7 Reproducibility metadata is mandatory.** An experiment is replayable or
  it is explicitly marked non-replayable with the reason.

---

## 4. Target users and personas

Five primary personas. Each entry states context, jobs-to-be-done, current pain,
success signal, primary modules and anti-needs (what would make the product
wrong for them).

### P1 — Individual AI developer

*A solo developer shipping an LLM feature in a weekend and maintaining it for a year.*

- **Context:** one app, one provider (maybe two), no platform team, free tier
  hosting, low traffic (hundreds to tens of thousands of requests/day).
- **Jobs to be done:** (a) see exactly what happened in a bad request,
  (b) know what a prompt change costs per request, (c) avoid shipping a
  regression they cannot see.
- **Pain:** SaaS trace tools are priced per span; adding observability costs more
  than the feature. Provider dashboards are useless for multi-step flows.
- **Success:** one command to run locally, first trace visible in <5 minutes,
  cost per request visible, no credit card.
- **Modules:** M01, M02, M03, M04, M06, M15.
- **Anti-needs:** SSO, RBAC, approval workflows, seat minimums.

### P2 — AI engineering team

*Three to fifteen engineers sharing a quality bar and one CI pipeline.*

- **Context:** multiple services, several models, nightly evals, a shared
  prompt/config surface, production traffic that must not regress.
- **Jobs:** (a) gate PRs on eval results, (b) compare experiments across
  branches, (c) agree on what "good" means via shared datasets, (d) find which
  change caused a quality drop.
- **Pain:** evaluation results live in notebooks and screenshots; nobody trusts
  or re-runs them; reviews argue about non-comparable numbers.
- **Success:** a red CI check that names the regressed cases and evaluators; a
  shared baseline; experiments diffable in the dashboard.
- **Modules:** M07, M08, M09, M10, M11, M14, M15, M12.
- **Anti-needs:** heavyweight enterprise governance, mandatory hosted SaaS.

### P3 — LLM application developer

*A product engineer adding model features to an existing product.*

- **Context:** integrates models into an existing web app, uses whatever SDK the
  product already chose, cares about user-facing latency and cost, not about
  ML research.
- **Jobs:** (a) debug a specific user complaint by session, (b) keep p95 and
  cost per request inside product budgets, (c) trace across services.
- **Pain:** cannot correlate a user report with what the model saw; no
  per-session view; retries invisible.
- **Success:** find a trace by session or user in seconds; see the exact prompt
  and response with secrets redacted; know which span burned the budget.
- **Modules:** M02, M03, M04, M06, M15, M13.
- **Anti-needs:** research-grade abstractions, label schemes to learn.

### P4 — Research engineer

*Runs ablations and needs results they can defend in a paper or review.*

- **Context:** large curated datasets, many configurations, statistical
  comparisons, reproducibility as a hard requirement.
- **Jobs:** (a) run a controlled experiment and reproduce it exactly,
  (b) compare configurations with per-case evidence, (c) export results for
  external analysis.
- **Pain:** non-deterministic eval pipelines; lost configuration metadata;
  results that cannot be re-derived after a model deprecation.
- **Success:** a stored experiment replays to identical scores; every
  configuration delta is recorded; results exportable as CSV/JSONL.
- **Modules:** M07, M08, M09, M10, M11, M14.
- **Anti-needs:** opinions substituted for measurements; hidden judge prompts.

### P5 — Company operating agentic systems

*Runs multi-step agents in production with SRE, risk and cost ownership.*

- **Context:** tool-calling agents, MCP servers, multi-agent orchestration,
  contractual SLAs, incident response, auditors asking for records.
- **Jobs:** (a) know within minutes when an agent degrades or misbehaves,
  (b) attribute an incident to a change, (c) prove what happened after the fact,
  (d) cap spend.
- **Pain:** agent failures are multi-turn and non-local; no audit trail; cost
  surprises; no way to answer "which tool failed and with what input".
- **Success:** alert fires with a linked trace set; incident report assembled
  from evidence links; immutable activity log for auditors; spend limits
  enforced by sampling.
- **Modules:** M04, M12, M13, M16, M17, M18, M08, M11.
- **Anti-needs:** features that hide raw data behind an opaque AI summary;
  vendor lock-in that blocks data residency.

### 4.1 Persona ↔ module coverage matrix

| Module | P1 | P2 | P3 | P4 | P5 |
| --- | --- | --- | --- | --- | --- |
| M01 Python SDK | ● | ● | ● | ● | ● |
| M02 Instrumentation | ● | ● | ● | ● | ● |
| M03 Ingestion API | ○ | ● | ● | ○ | ● |
| M04 Trace/span engine | ● | ● | ● | ● | ● |
| M05 Model registry | ○ | ● | ● | ● | ● |
| M06 Cost/latency metrics | ● | ● | ● | ● | ● |
| M07 Evaluation framework | ○ | ● | ○ | ● | ● |
| M08 Datasets & versions | ○ | ● | ○ | ● | ● |
| M09 Experiments | ○ | ● | ○ | ● | ● |
| M10 Prompt/config versioning | ○ | ● | ● | ● | ● |
| M11 Regression detection | ○ | ● | ○ | ● | ● |
| M12 Alerting | | ● | ● | | ● |
| M13 Evidence-based diagnosis | ○ | ● | ● | ○ | ● |
| M14 CI integration | | ● | ○ | ● | ● |
| M15 Dashboard & explorer | ● | ● | ● | ● | ● |
| M16 Auth/workspaces/keys | ○ | ● | ● | ○ | ● |
| M17 Audit logs | | ○ | | ○ | ● |
| M18 Deployment/health | ● | ● | ● | ● | ● |
| M19 Target evaluation | ● | ● | ● | ● | ● |

● primary need ○ secondary/power use

---

## 5. Scope: what TraceLab is and is not

### 5.1 In scope

- Instrumenting any LLM application shape: direct calls, multi-provider,
  RAG, tool-calling, multi-agent, MCP-enabled, multimodal, custom.
- Storage and exploration of structured execution data with cost and latency.
- Deterministic and model-graded evaluation of both stored traffic and datasets.
- Versioned datasets, experiments, prompts and configuration.
- Regression detection with a machine-readable gate usable in CI.
- Alerting on operational and quality signals, with evidence links.
- Audit-grade activity records and deployment/health self-monitoring.
- Single-node self-hosting through to a modest horizontally scaled deployment.

### 5.2 Not in scope (permanent product boundaries)

See [§12](#12-out-of-scope-functionality) for the full list with rationale. In
summary: TraceLab is not a prompt IDE, not an AI gateway/proxy that holds your
provider keys, not a training or fine-tuning platform, and not a model router.

### 5.3 Application shapes that must work

Each shape has an explicit acceptance obligation somewhere in M01–M04; this
table is the product-level contract.

| Shape | Example | Product obligation |
| --- | --- | --- |
| Direct LLM calls | single function → provider | One span, cost + tokens attributed |
| Multi-provider | same app, OpenAI + Anthropic + Gemini | Per-model registry entries and comparable metrics |
| RAG | retrieve → rerank → generate | Retrieval spans with document ids; groundedness evaluators |
| Tool-calling | model emits tool call, app executes | Tool spans nested under the generation; tool errors first-class |
| Multi-agent | planner → workers → aggregator | Depth-correct trees; agent span type; per-agent cost rollup |
| MCP-enabled | tools served by MCP servers | MCP tool calls recorded with server/tool identity and payload redaction |
| Multimodal | image/audio/pdf inputs and outputs | Content parts with type + size; redaction and truncation rules; no binary blobs in default storage |
| Custom | bespoke orchestration | Manual span API with no framework dependency |

---

## 6. Canonical domain model

All modules speak this model. It is the single source of truth for the wire
format, the database schema and the public API types.

```
Workspace ─┬─ Project ─┬─ Trace ── Span ── (Generation | Retrieval | Tool | Agent | Event)
           │           ├─ Score ── (evaluator ref | human annotation)
           │           ├─ Dataset ── DatasetVersion ── DatasetItem
           │           ├─ Experiment ── Run ── CaseResult ── Score
           │           ├─ Prompt ── PromptVersion
           │           ├─ ConfigSet ── ConfigVersion
           │           ├─ Baseline (dataset × metric set)
           │           ├─ AlertRule ── AlertEvent
           │           ├─ Diagnosis ── Finding ── EvidenceRef
           │           └─ DeploymentHealthSample
           ├─ Membership (user × role × project scope)
           ├─ ApiKey (hashed, project-scoped)
           └─ AuditEvent
```

### 6.1 Entities and invariants

| Entity | Identity | Key invariants |
| --- | --- | --- |
| **Organisation** | `org_*` | **The tenancy root** (ADR-0025). Owns workspaces, members, API keys and the audit log. Every resource row carries `org_id`, taken from the credential and never from a request body |
| **Workspace** | `wsp_*` | A grouping inside one organisation; may not span orgs. Not a security boundary |
| **Project** | `prj_*` | Isolation unit inside one workspace: traces, scores, datasets, runs, targets and prompts belong to exactly one project. Queries never cross projects |
| **Trace** | `trc_*` | Immutable identity; `timestamp` = earliest span start; belongs to one project; `status` derived (error if any span error or trace-level error) |
| **Span** | `spn_*` | Belongs to one trace; `parentId` null ⇒ root; no cycles; `endTime ≥ startTime`; `durationMs` computed, never negative |
| **Generation** | span of type `llm` | Carries `model`, `provider`, `usage`; `costUsd` computed from a price-book version or `null` |
| **Retrieval** | span of type `retriever` | Carries document references (ids + optional scores), not document bodies by default |
| **ToolCall** | span of type `tool` | Carries tool name, optional MCP server identity, redacted arguments/result, `status` |
| **AgentSpan** | span of type `agent` | Carries role/name; children are the agent's steps |
| **Score** | `scr_*` | Value normalised to `0..1`; `dataType` ∈ {numeric, boolean, categorical}; `source` ∈ {api, evaluator, human}; append-only |
| **ScoreDefinition** | `evd_*` | Evaluator id + semantic version + kind (deterministic/model-graded/statistical); version immutable once used |
| **Dataset** | `dst_*` | Mutable head; items are versioned, not edited in place |
| **DatasetVersion** | `dsv_*` | Immutable; content-addressed digest; experiments reference a version, never a head |
| **Experiment** | `exp_*` | Groups runs across configurations; declares dataset version, metric set, and variable axes |
| **Run** | `run_*` | One configuration executed over one dataset version; records prompt version, config version, model registry snapshot, evaluator versions, seed |
| **CaseResult** | `csr_*` | Per dataset item outcome: output, per-evaluator scores, latency, cost, error |
| **Prompt** | `prm_*` | Logical prompt; `PromptVersion` immutable with content digest |
| **ConfigSet / ConfigVersion** | `cfg_*` | Non-prompt parameters (temperature, model choice, retrieval settings) versioned the same way |
| **Baseline** | `bsl_*` | Points at a run (or metric aggregate) that current runs are compared against, per dataset |
| **AlertRule** | `alr_*` | Declarative condition + window + severity + destinations; versioned |
| **AlertEvent** | `ale_*` | Immutable firing record with evidence references and dedupe key |
| **Diagnosis** | `dia_*` | Produced by deterministic analysis (optionally AI-assisted); contains findings, each with ≥1 `EvidenceRef` |
| **EvidenceRef** | inline | `{type, id, field?}` pointer to a stored artifact; must resolve to a real row |
| **ApiKey** | `key_*` | Stored as a hash; plaintext shown once; scoped to workspace + optional project; carries role and expiry |
| **AuditEvent** | `aud_*` | Append-only, immutable, never editable or deletable through the API |
| **DeploymentHealthSample** | `dhs_*` | Periodic self-health record (ingest rate, queue depth, DB latency, version) |
| **Target** | `tgt_*` | A system under test (agent, chain, endpoint). Versioned: changing the connector or the declared architecture creates a new version; runs pin a version |
| **TargetProbe** | `tpb_*` | One reachability/level observation of a target. Records the **observed** level; a declared level is never trusted for gating |
| **ArchitectureMap** | part of the target version | Declared components and edges. A component is `declared` until evidence confirms it; `observed` requires L1/L2 evidence |
| **EvalRun** | `run_*` | One target version × one dataset version × one metric set. Carries the run's observability level = the **weakest** level any case observed |
| **CaseResult** | `csr_*` | Per case: input, expected, output, error class, latency, per-metric outcome. A metric that could not run carries `value = null` **and** a reason |
| **Finding** | `fnd_*` | A ranked fault-localisation hypothesis bound to ≥1 resolvable evidence reference; `inconclusive` is an explicit outcome |
| **MetricDefinition** | catalog row, versioned | Metric id, `requiresLevel`, `requiresExpected`, determinism class, default threshold |

### 6.2 Score scale (normative)

- All scores are `0..1`, higher is better, always.
- Booleans map to `1`/`0` with `dataType: boolean` preserved.
- Categorical values map to a documented label→number table stored with the
  score definition; the mapping is never implicit.
- Aggregation across evaluators is an arithmetic mean **only** when explicitly
  configured; the UI always states which evaluators contributed.

### 6.3 Identity and ordering (normative)

- All ids are prefixed, URL-safe, lexicographically sortable within the same
  millisecond class; see `ids.ts` for the shipped implementation.
- All timestamps are UTC ISO-8601 with millisecond precision. No local time
  anywhere in storage or wire format.
- Pagination cursors are opaque and stable; ordering is `(timestamp DESC, id DESC)`.
- Canonical JSON: keys sorted, no insignificant whitespace, for anything hashed.

---

## 7. Verification method taxonomy

Every acceptance criterion in this document names how it is verified using these
codes. A requirement without an assigned code is not accepted into a milestone.

| Code | Method | Meaning |
| --- | --- | --- |
| `U` | Unit test | Deterministic, no I/O, runs in milliseconds |
| `I` | Integration test | Real database or in-process server, no external network |
| `C` | Contract test | Golden-file / schema conformance with fixtures from real providers |
| `E` | End-to-end test | Full loop through SDK → API → store → query |
| `S` | Static check | Type check, lint, schema validation, dependency policy |
| `F` | Property/fuzz | Randomised inputs; invariants must hold |
| `P` | Performance benchmark | Measured against a stated budget in CI |
| `Q` | Quality harness | Meta-evaluation: does the evaluator agree with human labels on a fixed corpus |
| `R` | Review/audit | Security, privacy or architecture review with a checklist |
| `D` | Ops drill | Deliberately exercised failure: restore, failover, air-gap, rotation |
| `M` | Manual script | A human follows a written checklist and records the outcome |

**Test-evidence rule:** a milestone cannot close while any acceptance criterion
for its requirements lacks automated evidence (`U`/`I`/`C`/`E`/`P`/`F`/`Q`),
except those explicitly marked `M` or `D`, whose results are attached to the
release checklist.

---

## 8. Module specifications (M01–M19)

Conventions for every module table:

- **Pri** — `M`ust / `S`hould / `C`ould (MoSCoW). Only `M` items may block a
  milestone exit.
- **Rel** — the release in which the requirement must ship (see §14).
- **Verify** — codes from §7.
- Requirements are stable IDs (`PR-<module>-<n>`); acceptance criteria are
  `AC-<module>-<n>`. A requirement always has at least one acceptance criterion
  naming its verification method.

---

### M01 — Python SDK

**Purpose.** Make Python a first-class citizen for instrumentation and CI
evaluation, with byte-compatible semantics to the TypeScript SDK. Python is
where most LLM/agent/ML code lives; the SDK is the product's front door.

**Responsibilities.** Instrumentation API, context propagation, batching,
redaction, schema validation before send, offline mode, framework adapters
(optional extras).

**Non-responsibilities.** Talking to providers, storing data, computing evals
locally beyond the thin client used by the CLI (that is M07 via the service or
the embedded runner).

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M01-01 | `pip install tracelab` with no mandatory third-party dependencies beyond the standard library and one HTTP client | M | Fresh venv, `pip install tracelab`, import succeeds with no provider SDK installed | `E` | v0.4 |
| PR-M01-02 | Fluent API: `tracelab.trace()`, `span()`, `generation()`, `score()`, usable as context manager **and** decorator | M | Context-manager and decorator forms produce identical span trees for the same call sequence | `U` | v0.4 |
| PR-M01-03 | Async support with `asyncio` and `contextvars`; correct nesting under concurrency | M | 200 concurrent tasks → 200 distinct traces, each span's `parentId` correct, no cross-talk | `F` | v0.4 |
| PR-M01-04 | Redaction parity with the TypeScript SDK over a shared corpus | M | Shared credential corpus produces identical redacted output in both SDKs | `C` | v0.4 |
| PR-M01-05 | Non-blocking hot path: instrumentation never performs network I/O inline | M | Benchmark: added p95 per span ≤ 1 ms for metadata-only capture on a 3-span trace | `P` | v0.4 |
| PR-M01-06 | Never raise into the host application | M | Forced exporter failure, DNS failure, 500s, malformed response → host code path unaffected, failure reported via `on_error` | `F` | v0.4 |
| PR-M01-07 | Bounded buffering with explicit overflow policy and counters | M | Queue overflow drops oldest and increments a `dropped_spans` counter exposed via `tracelab.stats()` | `U` | v0.4 |
| PR-M01-08 | Explicit flush/shutdown; atexit-safe | M | `tracelab.shutdown()` flushes remaining buffer; process exit without explicit shutdown loses ≤ flush-interval of data and logs a warning | `E` | v0.4 |
| PR-M01-09 | Capture levels: `metadata`, `summary`, `full` | M | Trace stored at `full` is ≥10× the payload size of `metadata` for the same fixture, and both validate against the wire schema | `I` | v0.4 |
| PR-M01-10 | Streaming generation support with time-to-first-token | M | Streamed response records `ttftMs` and full duration separately | `U` | v0.4 |
| PR-M01-11 | Optional adapters as extras: `tracelab[openai]`, `[anthropic]`, `[langchain]`, `[llamaindex]` | S | Installing an extra instruments that library with zero code change beyond client construction, and the base install remains importable without it | `E` | v0.4 |
| PR-M01-12 | Parity test suite shared with the TypeScript SDK | M | Both SDKs emit payloads that validate against the same schema fixtures and produce equal canonical JSON for a scripted scenario | `C` | v0.4 |
| PR-M01-13 | Environment-driven configuration (`TRACELAB_API_KEY`, `TRACELAB_BASE_URL`, `TRACELAB_DISABLED`, `TRACELAB_SAMPLE_RATE`) | M | With `TRACELAB_DISABLED=1` no socket is opened (verified by socket-patch spy) | `U` | v0.4 |

**Failure modes and required reporting.**
Exporter unreachable → retry with exponential backoff, then buffer, then drop
oldest with counter; 4xx schema rejection → emit a single structured warning per
process with the server's issue paths and drop the batch (never retry a
permanently invalid payload); 429 → honour `Retry-After`; clock skew → timestamps
taken from a monotonic source plus wall clock, and skew recorded as an attribute.

**Explicitly excluded.** Auto-instrumenting arbitrary libraries by monkey-patching
without opt-in; managing provider credentials; local evaluation engine (belongs
to M07).

---

### M02 — Instrumentation and event collection

**Purpose.** Define *what* is captured from an AI application so that traces are
complete enough to diagnose failures, without capturing so much that the tool
becomes a privacy liability or a cost centre.

**Responsibilities.** Span lifecycle, event vocabulary, streaming, multimodal
content parts, MCP identity, retries, capture levels, sampling, truncation,
redaction application points.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M02-01 | Standard event vocabulary: `generation.start/first_token/end`, `tool.call/result/error`, `retrieval.query/result`, `agent.step`, `guardrail.trigger`, `retry`, `human.feedback` | M | Each vocabulary event maps to exactly one span type or span attribute; fixtures exist for all seven | `C` | v0.4 |
| PR-M02-02 | Retries and fallbacks are visible, not collapsed | M | A request retried twice stores 3 generation attempts with a shared `attemptOf` linkage and correct per-attempt cost | `I` | v0.4 |
| PR-M02-03 | Multimodal content captured as typed parts (`text`, `image`, `audio`, `pdf`, `video`) with MIME type and byte size | M | Image part stores `{type, mime, bytes, ref}`; raw bytes are never stored by default; oversized parts keep metadata and a truncation marker | `U` | v0.4 |
| PR-M02-04 | MCP tool calls record server identity, tool name, protocol version | M | MCP call fixture produces a `tool` span carrying `mcp.server`, `mcp.tool`, `mcp.protocolVersion` | `C` | v0.4 |
| PR-M02-05 | Capture levels enforced at the SDK boundary | M | `metadata` capture stores no prompt/completion text; verified by asserting stored payload contains no input/output fields | `I` | v0.4 |
| PR-M02-06 | Configurable truncation with explicit markers | M | Payload over the limit is truncated with `…[truncated N chars]` and a `truncated: true` attribute; no silent loss | `U` | v0.4 |
| PR-M02-07 | Sampling policies: head-based rate, error-biased (keep 100% of errors), and tail-based by latency/cost thresholds | S | With error-biased sampling at 1% base rate, every erroring trace in a 10k fixture is retained while non-error ingest drops to ≈1% | `I` | v0.4 |
| PR-M02-08 | Redaction applied at capture, before serialisation | M | A secret placed in a tool argument never appears in the serialised payload (asserted at the exporter boundary) | `U` | v0.4 |
| PR-M02-09 | Redaction re-applied server-side on ingest, so a client that bypasses the SDK cannot persist a credential | M | A raw `POST /v1/ingest` carrying a provider key, a `Bearer` value, a secret-named attribute or a Luhn-valid 15-16 digit PAN is stored as `[REDACTED]`; the corpus is shared with both SDKs and false positives are pinned by the same tests | `I`,`Q` | v0.2 |
| PR-M02-09 | Session/thread and user identifiers propagated for grouping | M | Multi-turn chat fixture groups 5 traces under one `sessionId` and one `userId` | `I` | v0.4 |
| PR-M02-10 | Attribute namespacing to prevent collisions (`tracelab.*`, `gen_ai.*`, user attributes rejected if reserved) | M | Attempting to set a reserved attribute is rejected with a clear error and does not overwrite platform fields | `U` | v0.4 |
| PR-M02-11 | OpenTelemetry GenAI semantic-convention ingestion path | S | An OTLP/JSON payload with `gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.*` maps to TraceLab spans per a documented table | `C` | v0.4 |

**Failure modes.** Unknown event types are preserved as generic spans rather than
rejected; attribute collisions are rejected with the offending key named;
oversized multi-part payloads degrade to metadata only, with the reason recorded
on the span.

**Excluded.** Capturing full request bodies of the host application beyond the
instrumented span; browser/JS instrumentation of DOM events.

---

### M03 — Ingestion API

**Purpose.** Durable, idempotent, authenticated write path for telemetry. It is
the only way data enters TraceLab and therefore the main reliability surface.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M03-01 | `POST /v1/ingest` accepts up to 200 traces / 500 spans per trace per request | M | 501 spans → 400 with `code: payload_too_large` and the limit named; 500 spans → 202 | `I` | v0.1 ✅ |
| PR-M03-02 | Idempotent by id: replay merges spans, never duplicates | M | The same batch delivered 3× yields one trace with unchanged span count and identical totals | `I` | v0.1 ✅ |
| PR-M03-03 | Invalid payloads rejected with machine-readable issue paths | M | Missing `timestamp` → 400 with `issues[0].path = "traces.0.timestamp"` | `I` | v0.1 ✅ |
| PR-M03-04 | Bearer auth on all writes; constant-time comparison | M | Wrong key → 401; timing comparison does not short-circuit on prefix mismatch | `I`,`R` | v0.1 ✅ |
| PR-M03-05 | Backpressure signalling: 429 with `Retry-After` when over quota | M | Exceeding per-key rate limit returns 429 + header, and the SDK backs off accordingly | `I` | v0.4 |
| PR-M03-06 | Ingest p95 ≤ 150 ms for a 50-trace batch, per node | M | Benchmark in CI meets the budget at 500 req/s sustained for 60 s on the reference container | `P` | v0.4 |
| PR-M03-07 | No data loss across a 60 s API outage | M | With the API stopped for 60 s inside a 5-minute trace run, all traces eventually persist | `E` | v0.4 |
| PR-M03-08 | Compression accepted (`gzip`) and request size capped | S | Gzip payload ingests correctly; uncompressed body > 8 MB → 413 | `I` | v0.4 |
| PR-M03-09 | OTLP bridge endpoint `POST /v1/otlp/v1/traces` | S | OTel fixture ingests and appears as TraceLab spans with `attributes.otel` preserving unmappable fields | `C` | v0.4 |
| PR-M03-10 | Dead-letter record for permanently rejected batches (with reason, redacted payload digest) | S | A schema-invalid batch produces a dead-letter row queryable via the API with a stable reason code | `I` | v0.9 |
| PR-M03-11 | Unknown/extra JSON fields are preserved under `attributes.unmapped`, not dropped | C | Forward-compatible client sending a new field does not lose it | `I` | v0.4 |
| PR-M03-12 | Ingestion is authenticated per project; a key cannot write to another project | M | Project A key writing `projectId: B` → 403 with `code: project_mismatch` | `I` | v0.9 |

**Failure modes.** Store unavailable → 503 with `Retry-After` and no partial
writes (transaction per batch); validation error → 400 with paths, no partial
writes; auth failure → 401 without leaking whether the project exists;
oversized → 413 before deserialisation of the oversized portion where possible.

**Excluded.** Reading traces (that is the query surface), schema migrations,
long-polling/live-tail (v0.5+).

---

### M04 — Trace and span engine

**Purpose.** Turn flat span records into correct, queryable trees with derived
status, rollups and groupings. Everything user-facing depends on this being
right and stable.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M04-01 | Deterministic tree reconstruction from `parentId` regardless of arrival order | M | Shuffling the same span set 100× yields an identical ordered tree | `F` | v0.1 ✅ |
| PR-M04-02 | Cycle and orphan handling: cycles rejected, orphans attached to root with a marker | M | A span whose parent chain loops is rejected with `code: cyclic_parent`; a span with an unknown parent renders at root labelled `orphan` | `U` | v0.4 |
| PR-M04-03 | Depth limit of 64, enforced at ingest | M | Depth-65 payload → 400 with `code: max_depth_exceeded` | `I` | v0.4 |
| PR-M04-04 | Derived trace status: `error` if any span errored or trace-level error set | M | Fixtures for span error, trace error, and healthy trace produce the expected status | `U` | v0.1 ✅ |
| PR-M04-05 | Rollups: trace duration = last end − first start; trace cost = Σ known span costs, with unknown count reported | M | Rollup matches independent computation; a trace with 1 unknown-cost span reports `costUsd` plus `unknownCostSpans: 1` | `U` | v0.4 |
| PR-M04-06 | Session/thread grouping across traces | M | 5 traces sharing `sessionId` return in one session view ordered by time | `I` | v0.4 |
| PR-M04-07 | Late-arriving spans merge into an existing trace without duplication | M | Ingesting root first, child 30 s later → one trace, 2 spans | `I` | v0.1 ✅ |
| PR-M04-08 | Immutable identity: a trace's project and id can never change | M | Attempted re-ingest with a different `projectId` for an existing id → 409 with `code: identity_conflict` | `I` | v0.4 |
| PR-M04-09 | Span-level annotations do not mutate the span | M | Adding a score to a span leaves the span record byte-identical | `I` | v0.4 |
| PR-M04-10 | Trace search/filter: name, id, status, tags, model, session, user, prompt version, cost range, latency range, time range | M | Each filter has a test proving it includes the right rows and excludes the wrong ones | `I` | v0.4 |
| PR-M04-11 | Cursor pagination stable under concurrent inserts | M | Inserting rows mid-pagination never repeats or skips a row already returned | `F` | v0.4 |
| PR-M04-12 | Trace deletion (single and by policy) with cascading spans/scores | M | Deletion removes spans and scores; an audit event records who deleted what | `I` | v0.9 |

**Failure modes.** Malformed timestamps → rejected at ingest, never coerced;
negative durations → clamped to 0 and flagged with an attribute; duplicate span
ids within a batch → last-write-wins with a warning counter, never a crash.

---

### M05 — Model and provider registry

**Purpose.** Make every financial and comparative claim attributable to a
specific model, provider and price version, with no hardcoded provider logic in
the codebase.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M05-01 | Registry is data, not code: models described by records (provider, id, aliases, context window, modalities, status, deprecation date) | M | Adding a new model requires no code change; verified by inserting a record and computing its cost in a test | `I` | v0.4 |
| PR-M05-02 | Versioned price book; each computed cost records the price-book version used | M | Historical cost stays identical after a price update; the stored record shows the older version | `U` | v0.4 |
| PR-M05-03 | Unknown model → cost `null` and registry state `unregistered` | M | Ingesting `model: "mystery-1"` yields `costUsd: null`, `registryStatus: unregistered`, and a UI prompt to register | `I` | v0.1 ✅ |
| PR-M05-04 | Alias and date-suffix resolution with longest-prefix matching | M | `openai/gpt-4o-mini-2024-07-18` resolves to `gpt-4o-mini`, not `gpt-4o` | `U` | v0.1 ✅ |
| PR-M05-05 | Cache-read/write and reasoning-token pricing fields | M | A model with separate cache pricing produces the documented total for a fixture | `U` | v0.4 |
| PR-M05-06 | Deprecation status surfaced on traces using a deprecated model | S | Traces with a model marked `deprecated` carry a badge and can be filtered | `I` | v0.5 |
| PR-M05-07 | Custom/private model registration via API and UI (e.g. self-hosted vLLM, fine-tune) | M | Registering `my-finetune` with input/output prices yields non-null computed cost for subsequent traces | `I` | v0.5 |
| PR-M05-08 | Registry snapshot recorded per experiment run | M | Two runs before/after a price change record different price-book versions yet remain comparable | `I` | v0.5 |
| PR-M05-09 | Provider-agnostic normalisation of usage fields (input/output/cache/reasoning) | M | OpenAI, Anthropic, Gemini and Bedrock fixtures normalise to the same usage shape | `C` | v0.5 |

**Failure modes.** Missing price → `null` + `unregistered`, never 0; negative or
absurd usage values (>1e9 tokens) → accepted but flagged `suspect_usage` for
review; conflicting aliases → registration rejected with `code: alias_conflict`.

---

### M06 — Token, cost and latency metrics

**Purpose.** Deliver the numbers teams make decisions with — cost per request,
latency distribution, token composition — under the metrics truth rules (§3.1).

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M06-01 | Token accounting per span: input, output, cache read, cache write, reasoning, total (derived when absent) | M | Fixtures cover all five shapes; `total` derived as documented when only input/output are supplied | `U` | v0.1 ✅ |
| PR-M06-02 | Cost computed per span, per trace, per session, per experiment, per window | M | Every level's total equals the sum of its parts; unknown costs excluded and counted separately | `U`,`F` | v0.5 |
| PR-M06-03 | Latency decomposition: queue time (if reported), TTFT, generation time, total, plus span-type breakdown | M | Breakdown components sum to total within 1 ms for 1,000 synthetic spans | `F` | v0.5 |
| PR-M06-04 | Percentiles p50/p95/p99 computed with a documented method and reported with sample counts | M | Percentile implementation matches reference values on 3 fixed distributions; response never omits `sampleCount` | `U` | v0.5 |
| PR-M06-05 | Aggregation windows: 1h, 24h, 7d, 30d, custom range | M | Window boundaries are inclusive/exclusive as documented, verified with edge timestamps | `I` | v0.5 |
| PR-M06-06 | Cost attribution dimensions: model, provider, span type, project, session, user, prompt version, release | M | Each dimension's breakdown sums to the window total within float tolerance | `F` | v0.5 |
| PR-M06-07 | Unknown-value rendering | M | A window with 40% unknown-cost spans returns `totalCostUsd` for the known 60% plus `unknownCostSpans` and `coverage: 0.6`; UI shows *unknown* not 0 | `U`,`E` | v0.5 |
| PR-M06-08 | Suspect-value flagging (negative durations, implausible token counts) | S | Flagged values remain queryable but are excluded from aggregates and counted in `excludedSuspect` | `U` | v0.9 |
| PR-M06-09 | No fabricated derived metric | M | Static check: no code path returns a numeric default for a missing measurement; enforced by a lint rule/allow-list test on the metrics module | `S`,`R` | v1.0 |

**Failure modes.** Unknown model → excluded from cost totals with count; missing
usage → tokens `null` and cost `null` (not 0); clock skew producing negative
latency → clamped at 0 and flagged.

---

### M07 — Evaluation framework

**Purpose.** Turn "is it good?" into reproducible numbers with named evaluators,
explicit versions, and a hard separation between deterministic and model-graded
judgement.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M07-01 | Evaluator registry with stable id + semantic version; a version is immutable once used by a run | M | Attempting to re-publish `exact-match@1.2.0` with different logic → 409 `code: evaluator_version_immutable` | `I` | v0.3 ✅ (guard built: `POST /v1/metrics/versions`) |
| PR-M07-02 | Deterministic evaluator suite: exact-match, contains, regex, JSON-schema, numeric-range, latency-budget, cost-budget | M | Golden tests: same input → byte-identical output and reason string across 100 repetitions | `C`,`F` | v0.1 ✅  |
| PR-M07-03 | Retrieval evaluators: context precision, context recall, groundedness (judge-based) | M | Deterministic ones pass reference-value tests on hand-labelled fixtures | `U` | v0.3 ✅ (precision + recall; groundedness via `judge.groundedness`) |
| PR-M07-04 | Model-graded evaluator ("judge") records model id, prompt version, temperature/params, and parsing rules | M | Stored judge score carries all four; two judges with different rubrics are distinguishable in reports | `I` | v0.3 ✅  |
| PR-M07-05 | Judge calibration harness: agreement with a fixed human-labelled corpus, reported as κ or accuracy with sample size | M | Harness runs in CI; a judge drifting below the agreed threshold (κ < 0.60) fails a nightly job and is labelled *uncalibrated* in the UI | `Q` | v0.7 |
| PR-M07-06 | Evaluator failure is recorded, never fatal | M | A throwing evaluator yields a failed score with `reason: evaluator error …`; run completes | `U` | v0.1 ✅  |
| PR-M07-07 | Deterministic-only runs execute with zero model credentials present | M | In an environment with no API keys, a deterministic run completes successfully | `E` | v0.3 ✅  |
| PR-M07-08 | Online evaluation of live traces (continuous scoring), separate from offline dataset runs | M | A rule "score N% of live traces with evaluator X" produces scores linked to real trace ids | `I` | v0.7 |
| PR-M07-09 | Custom evaluator plugin interface (in-process, versioned, sandboxed to no network by default) | S | A user-supplied evaluator runs from a file path without modifying TraceLab source | `I` | v0.7 |
| PR-M07-10 | Per-case pass criteria: case passes when the configured aggregation of its evaluator scores ≥ threshold | M | Threshold and aggregation are stored on the run and re-derivable after the fact | `U` | v0.3 ✅  |
| PR-M07-11 | Evaluator provenance in every score: `evaluatorId`, `version`, `kind` | M | Querying scores returns provenance for 100% of rows (schema-level NOT NULL constraint) | `S` | v0.3 ✅  |
| PR-M07-12 | Human annotation produces `source: human` scores with reviewer identity | M | An annotation is distinguishable from an evaluator score in every aggregation and report | `I` | v0.7 |

**Failure modes.** Judge transport error → score recorded as failed with reason,
case marked failed (not skipped silently); unparseable judge reply → score 0 with
raw reply attached and a `parse_failed` flag; evaluator version missing →
rejected.

**Excluded.** Training evaluators/classifiers; automatic prompt optimisation.

**As built in v0.3.0.** The metric catalog is `evaluation/metrics.py`: thirteen
deterministic metrics with `requiresLevel`, `requiresExpected` and a default
threshold, plus `judge.correctness` as the only `model_graded` entry, so the catalog
is the one list the run engine validates against, the API publishes
(`GET /v1/metrics`) and coverage is computed from. `METRIC_VERSION` is stored on
every score row. Three deviations from the table above, recorded rather than
smoothed over:

* **PR-M07-01** — the guard is built. `POST /v1/metrics/versions` pins the SHA-256 of
  a metric's declaration plus `inspect.getsource(spec.evaluate)` in
  `evaluator_versions`, and re-pinning a published `metricId@version` with different
  code answers `409 evaluator_version_immutable` naming both hashes. v0.3.0 ships one
  catalog version (`1.0.0`), so the 409 is proven by a test that mutates the registry
  in process; the refusal itself is enforced by the stored row, not by convention.
* **PR-M07-03** — `retrieval.context_precision` and `retrieval.context_recall` are
  implemented and covered by hand-labelled fixtures in
  `tests/unit/test_retrieval_and_pinning.py`; the demo agent's `bad_retrieval` fault
  proves they catch a target that retrieves the wrong document. Both need a captured
  case `context` (target `config.response.contextPath`) and an item `expectedContext`;
  when either is missing they report *unavailable with a reason* instead of 0.0.
  Groundedness ships as `judge.groundedness`, a model-graded metric with full
  provenance.
* **PR-M07-05/08/09/12** — calibration, online scoring, plugins and human
  annotation remain v0.7. The judge from PR-M07-04 is complete: provenance records
  provider, model, temperature, prompt version, rubric hash and parsing rule, and a
  missing key yields *unavailable*, never a zero.

---

### M08 — Dataset and dataset-version management

**Purpose.** Make the inputs to evaluation as rigorous as the outputs: versioned,
immutable, importable, auditable.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M08-01 | Dataset CRUD with items carrying `input`, optional `expected`, `metadata`, stable item id | M | Creating, listing, updating head, deleting a dataset all have integration tests | `I` | v0.3 ✅  |
| PR-M08-02 | Immutable versions with content digest; head edits create a new version | M | Editing an itemproduces v2 with a different digest; v1 remains queryable and unchanged | `I` | v0.3 ✅  |
| PR-M08-03 | Experiments and runs reference a `DatasetVersion`, never a head pointer | M | API rejects a run creation that passes a dataset head instead of a version | `S`,`I` | v0.3 ✅  |
| PR-M08-04 | JSONL and CSV import/export with schema validation and row-level error reporting | M | Round-trip export→import produces a byte-identical version digest | `E` | v0.3 ✅  |
| PR-M08-05 | Import scale: 100,000 items within 5 minutes on the reference container | S | Benchmark meets budget with row errors reported per line | `P` | v0.3 ✅ (100,000 items in 77 s, budget 300 s) |
| PR-M08-06 | Splits (e.g. `dev`, `holdout`) defined on a version, deterministic assignment by seed | M | Re-creating a split with the same seed assigns identical item ids | `F` | v0.3 ✅ |
| PR-M08-07 | Promote a production trace into a dataset item with provenance link | S | Promoted item stores `sourceTraceId` and the resulting version digest changes | `I` | v0.3 ✅ |
| PR-M08-08 | Duplicate detection on import (content hash) with a report | C | A file containing 10% duplicates reports them and does not silently double the dataset | `U` | v0.3 ✅ |
| PR-M08-09 | Dataset lineage: which runs used which version, and which version promoted which traces | S | Lineage query returns the full chain for a given item | `I` | v0.3 ✅ |
| PR-M08-10 | Deletion of a version is blocked while referenced by a retained run | M | Deleting a referenced version → 409 with the referencing run ids named | `I` | v0.3 ✅  |

**Failure modes.** Partial import → transaction rolled back, per-line errors
returned; encoding issues → rejected with row numbers; oversized item → field
truncated with marker and a warning row.

**As built in v0.3.0.** `datasets/service.py` parses JSONL and CSV into a canonical
form (`json.dumps(sort_keys=True, separators=(",", ":"))`), which is what the digest
is computed over — so an export re-imports to the same digest and mints no new
version, and PR-M08-04's round-trip property is a test rather than an intention. A
file with any bad line is refused whole, with `line` and `field` on every issue and
at most 50 issues before `truncated: true`. Blank JSONL lines are skipped while line
numbers are preserved, so an error message points at the user's file. Splits
(PR-M08-06), trace promotion (PR-M08-07), duplicate detection (PR-M08-08), lineage
(PR-M08-09) and the 100k-item benchmark of PR-M08-05 are built in this release
(`scripts/bench_import.py`: 100,000 items in 77 s of a 300 s budget, every line number
and the digest verified).

Splits map `int(sha256("seed:" + content_hash)[:8], 16)` onto cumulative weight edges,
so PR-M08-06's criterion — same seed, same items — holds by construction and is a
test. The names are a closed set (`dev`, `test`, `holdout`, `train`); a typo is a 400
with `path: "split"`, not a fifth split nothing filters on, and `POST /v1/runs` accepts
`split` to run one slice. PR-M08-08 is deliberately **report-only**: the import report
names every repeated `contentHash` with its line numbers and each copy keeps its
original `lineNo`, because silently deduplicating would renumber the user's file.
Promotion (PR-M08-07) writes a new version tagged `promoted` with `sourceTraceId` on
every item and is all-or-nothing, and lineage (PR-M08-09) returns per version the runs
that used it and the items promoted into it.

---

### M09 — Experiment management

**Purpose.** Make evaluation comparable and replayable: the same dataset version,
different configurations, every variable recorded.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M09-01 | Experiment groups runs sharing a dataset version and metric set; runs differ only along declared axes (prompt version, config version, model) | M | Creating a run with an undeclared differing axis is rejected or explicitly marked `exploratory` | `I` | v0.3 |
| PR-M09-02 | Every run records: prompt version, config version, model registry snapshot, evaluator versions, seed, code revision, operator | M | All seven fields non-null on a completed run (schema constraint) | `S` | v0.3 |
| PR-M09-03 | Replay produces identical scores for deterministic evaluators | M | Replaying a stored run reproduces per-case scores exactly (byte-identical after canonicalisation) | `Q` | v0.3 |
| PR-M09-04 | Non-replayable runs are marked with a reason (e.g. judge model deprecated, content unavailable) | M | A run whose judge model is retired shows `replayable: false, reason: model_unavailable` | `I` | v0.7 |
| PR-M09-05 | Concurrency control with a documented default and per-run override | M | 200-case run at concurrency 8 finishes within the budget without duplicate case ids | `P` | v0.3 |
| PR-M09-06 | Cost estimate before execution, and a hard cost cap that stops the run | M | A run exceeding its cap stops with `status: capped`, remaining cases unexecuted and counted | `I` | v0.7 |
| PR-M09-07 | Cancellation leaves a coherent, explicitly partial run | M | Cancelling mid-run marks `status: cancelled`, `executedCases: N/Total`; no case is half-written | `I` | v0.3 |
| PR-M09-08 | Comparison matrix across ≥2 runs at case granularity | M | Matrix cells show per-evaluator score deltas; missing cases render `absent`, not 0 | `I` | v0.3 |
| PR-M09-09 | Export of run results as JSONL/CSV for external analysis | M | Export round-trips into a dataframe-shaped JSONL with all scores and metadata | `E` | v0.3 |
| PR-M09-10 | Experiment-level rollup: pass rate, mean score, cost, latency percentiles, with denominators | M | Rollup matches independent recomputation on fixtures | `U` | v0.3 |

**Failure modes.** Target function throwing → case failed with error text, run
continues; cap exceeded → capped status, never silent truncation; duplicate case
ids → run rejected at creation.

---

### M10 — Prompt and configuration versioning

**Purpose.** Close the loop between "what we changed" and "what changed in the
results" by versioning prompts and non-prompt configuration as first-class,
immutable artifacts.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M10-01 | Prompts as versioned artifacts: name, template with typed variables, content digest | M | Publishing twice with identical content yields the same digest and no new version | `U` | v0.7 |
| PR-M10-02 | Immutable versions; edits create a new version | M | Updating content creates v+1; historical version renders unchanged | `I` | v0.7 |
| PR-M10-03 | Line-level diff between any two versions | S | Diff output is deterministic and matches a golden fixture | `U` | v0.7 |
| PR-M10-04 | ConfigSets version non-prompt parameters (temperature, max tokens, model choice, retrieval settings) | M | A run referencing a config version records its digest and values | `I` | v0.7 |
| PR-M10-05 | Traces can be tagged with the prompt/config version that served them; dashboard filters and aggregates by version | M | Live traces tagged `promptVersion: support-agent@7` aggregate separately from `@8` | `I` | v0.7 |
| PR-M10-06 | Runs referencing a prompt version keep resolving after that prompt is archived | M | Archiving a prompt does not break historical run rendering | `I` | v0.7 |
| PR-M10-07 | Variable-schema validation: missing/extra variables in a run are rejected with the variable named | M | A template variable absent from the dataset item fails fast with `code: missing_variable` | `I` | v0.7 |

**Excluded.** Rendering prompts at request time as a hosted service (TraceLab
stores and versions them; your app still renders them); prompt optimisation.

---

### M11 — Regression detection

**Purpose.** Answer "did this change make it worse?" with a verdict that CI can
act on and humans can audit — including an honest *inconclusive*.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M11-01 | Baseline concept: a run (or aggregate) per dataset × metric set, stored server-side | M | Setting a baseline is an explicit, audited action; fetching it requires no local files | `I` | v0.7 |
| PR-M11-02 | Deltas computed for pass rate, mean score, per-evaluator mean, cost, and latency percentiles | M | All five deltas reported with denominators and sample counts | `U` | v0.7 |
| PR-M11-03 | Per-case regression list (passed → failed) and fixed list (failed → passed) | M | Fixtures prove both lists are exact, stable-sorted by case id | `U` | v0.1 ✅ |
| PR-M11-04 | Per-evaluator drift detection independent of run average | M | One metric degrading while the average holds → gate fails and names the evaluator | `U` | v0.1 ✅ |
| PR-M11-05 | Configurable budgets: allowed pass-rate drop, allowed score drop, allowed per-evaluator drop | M | Each budget independently provable by fixture | `U` | v0.1 ✅ |
| PR-M11-06 | Asymmetric verdict: improvements never fail a gate | M | A run strictly better on every metric → `ok: true` | `U` | v0.1 ✅ |
| PR-M11-07 | Statistical guard: below a minimum sample size the verdict is `inconclusive`, not `pass` | M | A 3-case run yields `inconclusive` with the minimum named | `U` | v0.7 |
| PR-M11-08 | Flaky-case detection: cases that flip across repeated executions are flagged and excluded, with their count reported | S | With a deliberately flaky target, the gate reports `flakyCases: [ids]` and does not fail on them alone | `I` | v0.7 |
| PR-M11-09 | Verdict is deterministic given identical inputs and recorded config | M | Running the gate twice on the same stored runs yields identical verdict and identical report bytes | `F` | v0.7 |
| PR-M11-10 | Machine-readable report (JSON) with a documented schema | M | Schema validated in CI; consumers can rely on field stability | `S` | v0.7 |
| PR-M11-11 | Human-readable report naming regressed cases, evaluators and budgets violated | M | Text report contains all regressed ids and the numeric distance to the budget | `U` | v0.1 ✅ |

**Excluded.** Automatic rollback of deployments (TraceLab reports, your pipeline
decides); significance testing beyond the documented minimum-sample and
flakiness guards (deferred to a research spike, not silently approximated).

---

### M12 — Alert management

**Purpose.** Detect operational and quality problems without a human polling a
dashboard, and page with evidence rather than a number.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M12-01 | Declarative rules over: error rate, p95 latency, cost per window, ingest absence, score average, score coverage, evaluator failure rate | M | Each rule type has a fixture that fires and a fixture that does not | `I` | post-1.0 |
| PR-M12-02 | Evaluation windows with explicit semantics (tumbling, e.g. 5m/1h/24h) and minimum sample guards | M | Window boundary tests prove no double-counting; insufficient samples suppress firing with a logged reason | `I` | post-1.0 |
| PR-M12-03 | Deduplication and cooldown: at most one notification per rule per window; suppression recorded | M | A sustained incident produces exactly one notification per window and a suppression count | `I` | post-1.0 |
| PR-M12-04 | Destinations: generic webhook (HMAC-signed) and email; delivery retried with backoff | M | Webhook receiver verifies signature and rejects replays by timestamp+nonce; 5xx retried up to N times | `I`,`R` | post-1.0 |
| PR-M12-05 | Every alert event links to ≥1 evidence artifact (query, trace set, run, or report) | M | Alert payload validation rejects an event without evidence references | `U` | post-1.0 |
| PR-M12-06 | Test-fire from UI/API without creating a real incident | S | Test fire returns delivery result and is marked `test: true` | `I` | post-1.0 |
| PR-M12-07 | Silence/hush with expiry, recorded (not deleted) | S | Silenced rule produces no delivery but a persisted `suppressed` record | `I` | post-1.0 |
| PR-M12-08 | Rule versioning and audit trail for changes | S | Editing a rule creates a version and an audit event naming the actor | `I` | post-1.0 |
| PR-M12-09 | Alerting is optional: a deployment with no rules makes no outbound calls | M | With zero rules configured, no egress attempted (network spy test) | `U` | post-1.0 |

**Excluded.** On-call schedules, escalation policies, SMS/voice paging (integrate
with your existing pager via webhook).

---

### M13 — Evidence-based failure diagnosis

**Purpose.** The differentiator: move from "here is a chart" to "here is what
broke, when, in which component, and here are the artifacts that prove it".

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M13-01 | Deterministic analysers: error clustering, cost outlier, latency outlier, quality-drop attribution, retrieval miss, tool-failure concentration, prompt-version correlation | M | Each analyser has a seeded fixture where it must find the known injected cause and a control where it must stay silent | `I` | v0.6 |
| PR-M13-02 | Every finding carries ≥1 `EvidenceRef` that resolves to a stored artifact | M | Validator rejects a diagnosis containing an unresolvable reference; 100% of findings in fixtures resolve | `U` | v0.6 |
| PR-M13-03 | Findings are ranked by strength of evidence, with the metric that justifies the rank exposed | M | Rank order matches expected order in fixtures; rank reason is human-readable | `U` | v0.6 |
| PR-M13-04 | Insufficient-evidence path returns `inconclusive` with what is missing, never a plausible guess | M | With <minimum samples, analyzers return `inconclusive` and enumerate the missing measurements | `U` | v0.6 |
| PR-M13-05 | Optional AI narrative that may only cite stored artifact ids; validator rejects invented ids | S | A model reply containing a fabricated trace id is rejected and the deterministic findings are shown alone | `I` | v0.6 |
| PR-M13-06 | Diagnosis is reproducible for a fixed window and input set | M | Re-running on the same window yields the same findings, ordering and evidence ids | `F` | v0.6 |
| PR-M13-07 | Diagnosis export as a shareable report (markdown/JSON) with immutable evidence links | S | Exported report links resolve for as long as retention holds; export is recorded in audit | `E` | v0.6 |
| PR-M13-08 | Explicit disclaimer when AI assistance was used, and it never alters measured values | M | Report shows an `ai_assisted: true` marker; numeric fields are byte-identical to the deterministic run | `U` | v0.6 |

**Excluded.** Automatic remediation; root-cause claims beyond correlational
evidence (the product states correlation, never causality, without an
intervention experiment).

---

### M14 — CI evaluation integration

**Purpose.** Make quality a build gate, not a meeting topic.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M14-01 | CLI: `tracelab eval run`, `tracelab gate`, `tracelab dataset pull`, `tracelab report` | M | All four verbs documented with `--help` and covered by CLI integration tests | `I` | v0.7 |
| PR-M14-02 | Exit codes: `0` pass, `1` regression, `2` error/inconclusive-by-policy — documented and stable | M | Fixture runs produce each code; codes are asserted in tests | `U` | v0.7 |
| PR-M14-03 | Baseline fetched from the server (or an explicit local cache) with offline fallback | M | With network blocked but cache present, the gate runs and states `baseline: cached@<digest>` | `E` | v0.7 |
| PR-M14-04 | Machine-readable report written to a path for artifact upload | M | Report validates against the published JSON schema | `S` | v0.7 |
| PR-M14-05 | GitHub Actions template that posts a PR comment naming regressed cases, evaluators and evidence links | S | Template workflow runs in this repository and produces the comment on a seeded regression | `E` | v0.7 |
| PR-M14-06 | Cost and duration caps for CI runs to prevent runaway spend | M | Exceeding either cap stops the run with `status: capped` and exit code 2 | `I` | v0.7 |
| PR-M14-07 | Determinism check: same commit + same dataset version + deterministic evaluators → identical verdict | M | Two consecutive CI runs on the same commit produce identical reports | `Q` | v0.7 |
| PR-M14-08 | Works with any CI provider (plain CLI + exit codes; no CI-specific requirement) | M | A shell script with only `tracelab gate` gates correctly outside GitHub Actions | `E` | v0.7 |

---

### M15 — Dashboard and trace explorer

**Purpose.** Make the data legible: find a trace, understand a failure, compare
versions, and see what changed — with honest rendering of unknowns.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M15-01 | Overview: traffic, error rate, latency percentiles, spend, quality signals — each with denominator and coverage | M | Every card exposes `sampleCount`; a card with unknown-only data renders *unknown* with a reason | `E` | v0.1 ✅ (partial) → v0.4 |
| PR-M15-02 | Trace list with filters (search, status, model, tags, session, user, prompt version, cost/latency ranges) and shareable URL state | M | Filter state round-trips through the URL; reloading restores the identical view | `E` | v0.4 |
| PR-M15-03 | Trace detail: span tree/waterfall with correct nesting, per-span cost/tokens/latency, error surfacing | M | Depth-64 fixture renders with correct indentation and ordering; error spans visually distinct | `I`,`M` | v0.1 ✅ |
| PR-M15-04 | Payload viewer with redaction indicators and truncation markers | M | Redacted fields render as `[REDACTED]` with an explanatory affordance; truncated payloads show the marker | `E` | v0.3 |
| PR-M15-05 | Session and user views aggregating cost, latency and scores | M | Session view matches the sum of its traces | `I` | v0.4 |
| PR-M15-06 | Experiment comparison view with per-case matrix and drift highlights | M | Matrix renders absent cases as *absent*, never 0 | `E` | v0.4 |
| PR-M15-07 | Dataset, prompt, config and alert management screens | M | Full CRUD parity with the API for each resource, proven by Playwright flows | `E` | v0.3–v0.8 |
| PR-M15-08 | Accessibility: WCAG 2.2 AA for core flows | M | Automated axe scan clean on core pages; keyboard-only traversal of trace detail documented | `M`,`E` | v1.0 |
| PR-M15-09 | Performance: any trace reachable by id in < 2 s p95 on the reference dataset (1M spans) | M | Benchmark against a seeded 1M-span database meets the budget | `P` | v1.0 |
| PR-M15-10 | Explicit empty, error and partial states on every view | M | Snapshot tests for empty, error, degraded-mode and demo states; no view renders a misleading zero | `E` | v0.4 |
| PR-M15-11 | Demo mode with clearly labelled sample data when no API is configured | M | Demo banner present in every demo-mode view; data never presented as real | `E` | v0.1 ✅ |

---

### M16 — Authentication, workspaces and API keys

**Purpose.** Isolation and least privilege sized for teams — not an enterprise
IAM suite.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M16-01 | Zero-config single-user local mode for self-hosting | M | Fresh `docker compose up` is usable without creating an account | `E` | v0.1 ✅ |
| PR-M16-02 | Workspace → project hierarchy with hard isolation in the data layer | M | Cross-project read/write attempts return 404/403 across every endpoint (matrix test over all routes) | `I`,`R` | v0.8 |
| PR-M16-03 | Roles: `owner`, `admin`, `member`, `viewer` with a published permission matrix | M | Every route × role cell asserted; no route is unprotected or over-permissive | `I`,`S` | v0.8 |
| PR-M16-04 | API keys: hashed at rest, prefix-identifiable, project-scoped, expiring, last-used timestamp | M | Database inspection shows no plaintext key; a revoked key fails immediately | `R`,`I` | v0.8 |
| PR-M16-05 | Key rotation without downtime (overlapping validity window) | S | Rotating issues a new key and lets the old one expire within a configured window | `I` | v0.8 |
| PR-M16-06 | Session auth for the dashboard with CSRF protection and secure cookie flags | M | Cookie flags asserted; CSRF token required on mutations | `R`,`I` | v0.8 |
| PR-M16-07 | Optional OIDC login for self-hosters who want SSO | C | Configuration-only OIDC integration tested against a local identity provider | `E` | v0.8 |
| PR-M16-08 | Every authenticated request is attributable to a principal for audit | M | All mutating endpoints record principal id in the audit log | `I` | v0.8 |

**Excluded (per "avoid enterprise complexity"):** SCIM provisioning, per-field
permissions, approval workflows, multi-region tenancy, SAML until post-1.0.

---

### M17 — Audit and system activity logs

**Purpose.** Answer "who changed what, when" for incident review, research
integrity and auditors.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M17-01 | Append-only audit events for: auth, key lifecycle, dataset/prompt/config mutations, runs, baselines, gate verdicts, alert rule changes, data export/deletion | M | Each listed action type has a test proving exactly one event with actor, target, before/after digest | `I` | v0.2 |
| PR-M17-02 | Audit writes are atomic with the mutation they describe | M | Induced audit failure rolls back the mutation (transaction test) | `I` | v0.2 |
| PR-M17-03 | No API surface can modify or delete an audit event | M | All mutating methods on audit routes return 405; DB permissions deny UPDATE/DELETE | `R`,`I` | v0.2 |
| PR-M17-04 | Queryable by actor, target, action, time window | S | Filter tests for each dimension | `I` | v0.2 |
| PR-M17-05 | Exportable as JSONL for external retention | S | Export produces a valid, complete file with a checksum | `E` | v0.8 |
| PR-M17-06 | Secrets are never written to audit payloads | M | Redaction corpus run over audit payloads; zero credential matches | `Q` | v0.2 |

---

### M18 — Deployment and health monitoring

**Purpose.** Operators must be able to tell, in one request, whether TraceLab is
healthy, degraded, and on which version.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M18-01 | `/health` (liveness) and `/ready` (dependency readiness) with documented semantics | M | `/ready` returns 503 when the database is unreachable while `/health` stays 200 | `I` | v0.2 |
| PR-M18-02 | Version and build metadata endpoint (version, commit, migration level, store kind) | M | Fields match the running build; committed sha asserted in a release test | `I` | v0.2 |
| PR-M18-03 | Self-metrics: ingest rate, reject reasons, queue depth, store latency, query latency | S | Metrics exposed in Prometheus format and asserted in an integration test | `I` | v0.9 |
| PR-M18-04 | Degraded-mode signalling in the UI when the API is unreachable or slow | M | UI shows an explicit degraded banner and does not cache stale values as if live | `E` | v0.9 |
| PR-M18-05 | Migration safety: forward-only, idempotent, checked at boot | M | Running migrations twice is a no-op; boot fails loudly on a schema newer than the binary | `I` | v0.9 |
| PR-M18-06 | Backup and restore drill documented and rehearsed | M | Restore into a fresh database reproduces all traces, scores and audit events; drill result attached to release | `D` | v0.9 |
| PR-M18-07 | Storage-growth visibility and retention tooling | S | Dashboard reports bytes/day and projected growth; retention job with dry-run verified | `I` | v0.9 |
| PR-M18-08 | Air-gapped operation: no outbound network required for any core flow | M | With egress blocked, ingest, query, evaluate and gate all succeed | `D` | v1.0 |

---

### M19 — Target evaluation

**Purpose.** Evaluate a **system under test** — an agent, a chain, a tool-using
assistant, a whole HTTP service — rather than only the traces it happens to
export. The target is the unit of evaluation. TraceLab measures what the target
actually reveals, states the observability level that evidence supports, and
refuses to claim more.

This module is the product's spine: without a target registry and a metric
catalog, "evaluate" means "evaluate whatever instrumentation you already have".
With them, a team can point TraceLab at a running system and get an honest report
before any instrumentation exists.

**Responsibilities.**

1. **Target registry** — identity, versions, declared architecture, probes.
2. **Connectors** — the documented ways to call a target (generic HTTP,
   OpenAI-compatible chat, Python callable through the SDK).
3. **Black-box and instrumented runs** — one execution model that degrades
   gracefully from L0 to L2 instead of failing.
4. **Architecture map** — declared components, and the subset actually observed.
5. **Metric catalog** — versioned definitions that declare what they need.
6. **Fault localisation** — ranked, evidence-linked hypotheses, bounded by level.

**Non-responsibilities.** Hosting or proxying the target (that would make
TraceLab a gateway, §12.1); storing the target's provider keys (only *references*
to environment variables); judging the target's business value; auto-remediating
anything.

**Related modules.** M02/M03/M04 supply L1/L2 evidence; M07 supplies evaluation
semantics; M08 supplies the golden datasets; M13 owns the general diagnosis
engine that M19 feeds with target-specific signals; M11/M14 consume the results
for the regression gate.

| ID | Requirement | Pri | Acceptance criterion | Verify | Rel |
| --- | --- | --- | --- | --- | --- |
| PR-M19-01 | Register a target with name, connector kind, endpoint/config, credential and declared architecture | M | Create/read/update round-trip; the stored row contains no secret value, only an env-var name; a target with no credential works for unauthenticated endpoints | `S`,`I` | v0.3 ✅  |
| PR-M19-02 | Targets are versioned; runs pin a target version | M | Editing the connector or declared architecture creates version *n+1*; an existing run still resolves version *n* and reports it | `I` | v0.3 ✅  |
| PR-M19-03 | Probe a target without creating a run | M | Probe of an unreachable endpoint records `transport_error` and returns 200 with a failed probe; a declared level is never trusted over the observed one | `U`,`I` | v0.3 ✅  |
| PR-M19-04 | Connector contract is documented and validated | M | A response missing the documented envelope produces a case error with a named class, never an exception; a conforming fixture round-trips | `C` | v0.3 ✅  |
| PR-M19-05 | Generic HTTP JSON connector: method, path, headers, body template, response path mapping | M | Two targets with different request shapes evaluate the same dataset; the template is validated before the first call, not during the run | `I` | v0.3 ✅  |
| PR-M19-06 | OpenAI-compatible connector usable against any gateway (chat completions) | S | The same dataset runs against a mock provider and a live-compatible gateway fixture without code change | `C` | v0.3 ✅  |
| PR-M19-07 | Connector credentials resolve by reference at call time | M | A named-but-unset secret fails loudly, names the variable, and never sends an unauthenticated request | `U` | v0.3 ✅  |
| PR-M19-08 | Connector timeouts, bounded concurrency and retry only on idempotent failures | M | A 20-case run against a 3 s-per-case target completes within the configured budget; a timeout is recorded as a case error, not a run failure | `P`,`I` | v0.3 ✅  |
| PR-M19-09 | Black-box run: dataset version × target version × metric set | M | Per-case output, latency, status and configured metrics are persisted and readable; the report claims L0 only | `E` | v0.3 ✅  |
| PR-M19-10 | Instrumented run: metadata and spans raise the observable level | M | A target returning `toolCalls`/`usage`/`steps`, or emitting OTel spans, unlocks the metrics that declare L1/L2; the run level is the **weakest** case level | `I` | v0.3 ✅ (L1) / v0.4 (OTel spans)  |
| PR-M19-11 | No claim beyond the evidence: unavailable metrics carry a reason | M | For every metric that cannot run, the stored score has `value = NULL` plus a non-empty reason; no path returns `0` or a pass for an unmeasured metric; enforced by a database constraint and a test on real run output | `U`,`E` | v0.3 ✅  |
| PR-M19-12 | Deterministic re-run | M | The same dataset version, target version, metric set and configuration reproduce byte-identical deterministic scores and the same case order | `F` | v0.3 ✅  |
| PR-M19-13 | Case-level evidence is self-contained | M | Input, expected, output, error class, latency and per-metric outcome are all returned in one case read; no second request is needed to judge a failure | `I` | v0.3 ✅  |
| PR-M19-14 | Declared architecture map: components and edges, versioned with the target | M | Declaring planner→retriever→generator renders as a graph with stable ids; a target version keeps its map after edits | `I` | v0.3 ✅ (data + API) / v0.4 (rendered graph)  |
| PR-M19-15 | Observed versus declared is rendered explicitly | M | A declared component with no evidence renders as *declared, unverified*; a component with span or tool-call evidence renders as *observed*; never silently upgraded | `U`,`E` | v0.4 |
| PR-M19-16 | Map-to-metric linkage | M | Each component lists the metrics it unlocks at each level; a metric requiring an unobserved component is unavailable with that reason, and the UI/API says which component would unlock it | `I` | v0.5 |
| PR-M19-17 | Metric catalog is versioned data, not code constants | M | Each metric declares `requiresLevel`, `requiresExpected`, determinism class and default threshold; the catalog version is stored on every run | `S`,`U` | v0.3 ✅ (catalog in code, version per score)  |
| PR-M19-18 | Deterministic metric suite covers status, output, structure, budget and behaviour | M | `status_ok`, error-class, exact/contains/regex, JSON validity, numeric range, latency budget, token budget, expected-tool-called and step-count metrics all pass their fixtures | `U` | v0.3 ✅  |
| PR-M19-19 | Coverage reporting per metric | M | Every run reports measured / passed / failed / unavailable counts per metric plus the distinct reasons, and the mean score is computed over measured cases only | `E` | v0.3 ✅  |
| PR-M19-20 | Judge metrics carry provenance and are never mixed into deterministic scores | M | A judge score records model id, prompt version, parameters and parsing rules; a report labels it `model_graded`, and deleting the judge leaves deterministic results unchanged | `I` | v0.3 ✅  |
| PR-M19-21 | Findings are ranked hypotheses with resolvable evidence | M | Each finding carries ≥1 evidence reference that resolves to a stored artifact; an unresolvable reference is rejected at write time | `U`,`I` | v0.6 |
| PR-M19-22 | Localisation is bounded by the observability level | M | At L0 only endpoint, credentials, contract and visible behaviour may be named; naming an internal component requires L1/L2 evidence, proven by a negative fixture | `U` | v0.6 |
| PR-M19-23 | `inconclusive` is a first-class outcome | M | With no matching rule a case yields `inconclusive` plus the reason, never a guess; identical inputs produce identical findings and ordering | `F`,`U` | v0.6 |
| PR-M19-24 | Fault-injection benchmark proves localisation | M | Seeded defects (omitted tool call, wrong retrieval, refusal, latency regression, truncated output) are localised to the correct component or reported `inconclusive`; the control run produces no finding | `I`,`Q` | v0.7 |
| PR-M19-25 | Cross-run localisation states systematic versus case-specific | M | A metric failing on every measured case is attributed to target behaviour; failing on one while others pass is attributed to that case's input or expectation; the wording and the component differ in the report | `I` | v0.7 |
| PR-M19-26 | Multi-turn target contract | M | A connector receives an ordered conversation and the run evaluates per turn and per conversation; a single-turn dataset evaluates unchanged | `I` | v0.8 |

**Failure modes and required reporting.**

| Failure | Required behaviour |
| --- | --- |
| Target unreachable | Case error `transport_error`; run completes; no metric is scored 0 for connectivity, and the report names the class |
| Target returns 5xx | Case error `server_error`, evidence keeps status and body preview (redacted); findings point at the target, not the dataset |
| Credential rejected (401/403) | Case error `auth_failed`; finding is `target.auth`, explicitly *not* a quality signal; the run is not counted as a regression |
| Non-JSON or empty body | Case error `invalid_json` / `empty_response`; a body preview is retained for evidence |
| Response lacks the envelope | Case error `contract_mismatch` at L0; the run says which field was missing |
| Only some cases expose metadata | Run level = weakest case level; the metric that needed more is unavailable **for those cases only**, with per-case counts |
| Metric needs a missing expectation | Metric unavailable with "this case has no expectation", never a pass |
| Target too slow | `latency_budget` fails on measured latency; timeout is a separate class and never scored as a quality failure |

**Explicitly excluded.** Proxying or holding the target's provider keys; running
the target's own unit tests; auto-instrumenting arbitrary libraries without
opt-in; claiming L2 when only HTTP responses were seen; correcting the target's
architecture map from guesses.

**As built in v0.3.0.** The registry, both connectors, the probe, the run engine,
scoring and coverage reporting ship; the map rendering, localisation and fault
benchmark (PR-M19-14…16, 21…26) do not. Six decisions are worth recording because
they change what the text above means:

1. **Credentials are two kinds, not one.** PR-M19-01 said *references only*; the
   shipped model is discriminated by `kind`: `encrypted` (AES-GCM, key from
   `TRACELAB_SECRET_KEY`, write-only in the API, never in traces or probe output)
   and `env_ref` (a variable name, no secret in the database). The reference-only
   wording is superseded; a deployment with no key configured answers
   `503 credential_key_unavailable` rather than degrading to plaintext.
2. **`tools.expected` needs the level.** A target that reveals no tool calls is
   indistinguishable from one that called none, so `run_cases.level` is stored per
   case: at L0 the metric is *unavailable with that reason*, at L1 an empty list is
   evidence and scores 0. Without that column the metric had to either lie or
   abstain always — it caught neither a dropped tool call nor a blind target.
3. **Stopping is decided per case, not per submit.** The pool queues every case
   immediately, so cancellation and the cost cap are re-read before each attempt;
   cases that never ran are `skipped`/`cancelled`, not failed.
4. **Counters move in SQL.** `UPDATE … SET n = n + 1`: read-modify-write in Python
   lost increments under PostgreSQL's READ COMMITTED while SQLite's
   `BEGIN IMMEDIATE` hid the bug. The same class of bug is why the closing
   transaction may not open a second session on SQLite.
5. **PR-M19-12 (deterministic re-run)** is verified by a test that runs the same
   dataset version against the same target version twice and compares every score
   and the case order.
6. **Model judge transports** are OpenAI-compatible chat completions and Anthropic
   Messages, with one parsing rule (`^SCORE:\s*([0-9]+(?:\.[0-9]+)?)\s*$`). A reply
   that does not parse is stored as 0 with `parseFailed` and the raw reply in
   provenance — never silently retried into a better sample.

---

## 9. Non-functional requirements

Non-functional requirements are binding and testable. Targets are stated against
the **reference deployment**: 2 vCPU / 4 GB container, PostgreSQL 16, 100 GB
SSD, single node unless stated otherwise.

### 9.1 Performance

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-PERF-01 | Ingest latency | p95 ≤ 150 ms, p99 ≤ 400 ms for a 50-trace batch | `P` |
| NFR-PERF-02 | Ingest throughput | ≥ 5,000 spans/s sustained 60 s on reference hardware | `P` |
| NFR-PERF-03 | Trace list query | p95 ≤ 300 ms over 1M spans | `P` |
| NFR-PERF-04 | Trace detail render (API + first paint) | p95 ≤ 500 ms / ≤ 2 s | `P` |
| NFR-PERF-05 | Deterministic eval throughput | ≥ 200 cases/s for non-model evaluators | `P` |
| NFR-PERF-06 | SDK overhead | ≤ 1 ms p95 per span at metadata capture; ≤ 3 ms at full capture | `P` |
| NFR-PERF-07 | Dashboard bundle | First-load JS ≤ 250 KB gzipped on core routes | `P` |

### 9.2 Scale

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-SCALE-01 | Sustained volume | 10M spans/day on reference hardware with retention job running | `P`,`D` |
| NFR-SCALE-02 | Projects per workspace | ≥ 100 | `I` |
| NFR-SCALE-03 | Dataset size | ≥ 100,000 items per version | `P` |
| NFR-SCALE-04 | Span depth | ≥ 64 levels | `I` |
| NFR-SCALE-05 | Concurrent experiment runs | ≥ 5 with independent caps | `P` |

### 9.3 Reliability and data integrity

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-REL-01 | No silent data loss | Every dropped batch is counted and logged with a reason code | `I`,`F` |
| NFR-REL-02 | Idempotency | Any batch may be retried any number of times with identical effect | `I`,`F` |
| NFR-REL-03 | Write atomicity | A batch is persisted entirely or not at all | `I` |
| NFR-REL-04 | Crash safety | Kill -9 during ingest loses ≤ 1 in-flight batch per client, counted | `D` |
| NFR-REL-05 | Availability (self-host target) | 99.5% monthly, excluding operator-declared maintenance | `D`,`M` |
| NFR-REL-06 | Graceful degradation | Query outage shows degraded UI; ingest keeps buffering | `E` |

### 9.4 Determinism and reproducibility

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-DET-01 | Deterministic evaluators are pure | Same input → byte-identical output across runs, processes and machines | `F`,`C` |
| NFR-DET-02 | Stable ordering everywhere | Lists are sorted by a documented total order; no unordered iteration in output paths | `U`,`R` |
| NFR-DET-03 | Canonical serialisation | Hashing and digests use sorted-key canonical JSON | `U` |
| NFR-DET-04 | Explicit time source | Service time is injectable; no hidden `now()` in computations | `R`,`U` |
| NFR-DET-05 | Seeded randomness | Any sampling or split is seeded and the seed is recorded | `I` |
| NFR-DET-06 | Replayable runs | Stored runs replay to identical deterministic results, or are marked non-replayable with a reason | `Q` |

### 9.5 Security

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-SEC-01 | Authn on every non-public endpoint | Zero unauthenticated mutating routes; asserted by route-matrix test | `I`,`S` |
| NFR-SEC-02 | Authz isolation | Cross-project access denied on 100% of routes | `I`,`R` |
| NFR-SEC-03 | Secret handling | No plaintext credentials at rest; keys hashed; constant-time comparison | `R` |
| NFR-SEC-04 | Redaction | Shared credential corpus: 100% of positive cases redacted, 0 false positives on the negative corpus | `Q` |
| NFR-SEC-05 | Injection resistance | All queries parameterised; no string-built SQL | `S`,`F` |
| NFR-SEC-06 | Dependency policy | No critical CVEs at release; high CVEs triaged within 7 days; lockfile committed | `S`,`D` |
| NFR-SEC-07 | Supply chain | Releases built by CI from a tagged commit; provenance documented; npm/PyPI tokens scoped | `R` |
| NFR-SEC-08 | HTTP hardening | Security headers, strict CORS by default in production, secure cookies, CSRF on mutations | `I`,`R` |
| NFR-SEC-09 | Payload limits | Request size, span count, depth and string length capped before parsing | `I`,`F` |
| NFR-SEC-10 | Vulnerability disclosure | Private reporting path, 72 h acknowledgement, 30-day fix target for criticals | `M` |

### 9.6 Privacy and data governance

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-PRIV-01 | Data minimisation | Default capture level is `metadata`-safe; full payloads are opt-in | `I` |
| NFR-PRIV-02 | Retention policy | Per-project retention with a job and dry-run; deletions audited | `I`,`D` |
| NFR-PRIV-03 | Right to erasure | Delete by trace id, session id or user id, with cascade and audit record | `I` |
| NFR-PRIV-04 | Export | Full project export as JSONL for portability | `E` |
| NFR-PRIV-05 | Residency | Self-hosting means data never leaves the operator's infrastructure; no telemetry egress by default | `D`,`R` |
| NFR-PRIV-06 | PII assistance | Detectable PII patterns flagged (not silently removed) with configurable redaction | `Q` |

### 9.7 Portability and self-hostability

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-PORT-01 | Single dependency | Postgres is the only required external service | `E` |
| NFR-PORT-02 | One-command local stack | `docker compose up` yields a working system | `D` |
| NFR-PORT-03 | Air-gap | Full loop works with egress blocked | `D` |
| NFR-PORT-04 | No licence gating | All features available self-hosted under MIT | `R` |
| NFR-PORT-05 | Container hygiene | Non-root users, pinned base images, healthchecks | `R` |

### 9.8 Operability

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-OPS-01 | Migrations | Forward-only, idempotent, checked at boot | `I` |
| NFR-OPS-02 | Backup/restore | Documented and drilled; restore verified | `D` |
| NFR-OPS-03 | Self-observability | Health, readiness, metrics, structured logs with request ids | `I` |
| NFR-OPS-04 | Upgrade path | Documented minor-to-minor upgrade with rollback notes | `M`,`D` |
| NFR-OPS-05 | Resource guidance | Published sizing table for ingest volume and retention | `M` |

### 9.9 API stability

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-API-01 | Versioned surface | Path-versioned (`/v1`); breaking changes require `/v2` | `S` |
| NFR-API-02 | Additive-only within a major | New optional fields may appear; unknown fields must not break clients | `I`,`C` |
| NFR-API-03 | Deprecation policy | ≥ 90 days notice, documented in CHANGELOG, `Deprecation`/`Sunset` headers | `M` |
| NFR-API-04 | Uniform error envelope | `{error, code, message, issues?}` on every error path | `I` |
| NFR-API-05 | Published schemas | Wire and report schemas published and contract-tested | `C` |

### 9.10 Accessibility, internationalisation, developer experience, QA

| ID | Requirement | Target | Verify |
| --- | --- | --- | --- |
| NFR-A11Y-01 | WCAG 2.2 AA on core flows | Automated axe clean; keyboard-only traversal documented | `M`,`E` |
| NFR-A11Y-02 | Semantic structure | Headings, labels, focus states, contrast ≥ 4.5:1 | `M` |
| NFR-I18N-01 | UTF-8 end-to-end | Non-Latin payloads, emoji and RTL text round-trip unmodified | `I`,`F` |
| NFR-I18N-02 | Time handling | UTC storage, localised display, explicit timezone label | `U` |
| NFR-I18N-03 | Locale handling | Locale-aware numbers/dates in the UI; never locale-dependent in storage | `U` |
| NFR-DX-01 | Time to first trace | ≤ 5 minutes from clone to visible trace following the README | `M` |
| NFR-DX-02 | Error messages | Every user-facing error names the cause and the next action | `M`,`R` |
| NFR-DX-03 | Docs coverage | Every public API and CLI verb documented with a runnable example | `S` |
| NFR-CI-01 | Test gates | 100% of acceptance criteria automated except `M`/`D`; ≥ 85% line coverage on core/evaluators | `S` |
| NFR-CI-02 | Contract tests | Provider fixtures and wire schemas validated on every PR | `C` |
| NFR-CI-03 | CI matrix | Node 20 & 22; Python 3.9–3.13 for the SDK | `S` |
| NFR-CI-04 | Fuzz targets | Ingest, redaction and wire parsing fuzzed on a nightly job | `F` |

---

## 10. User journeys

Each journey states the trigger, the path, the system behaviour, failure
paths, and the requirement IDs that must be true for it to work.

### UJ-01 — First trace in five minutes (P1)

**Trigger.** A developer hears about TraceLab and wants to see their own app's
data before committing.
**Path.** Clone → `docker compose up` → `pip install tracelab` → add 5 lines →
run a request → open dashboard.
**System behaviour.** No account required; project `default` exists; trace
appears in under 2 s of the request completing; cost shown if the model is
registered, otherwise *unknown* with a registration hint.
**Failure paths.** API unreachable → SDK buffers and the UI explains the pending
state; unknown model → explicit *unregistered* chip with a one-click register
form; port conflict → actionable error naming the port.
**Must be true.** PR-M01-01, PR-M01-03, PR-M03-04, PR-M04-01, PR-M05-03,
PR-M15-01, NFR-DX-01, NFR-PORT-02.

### UJ-02 — Debug a user complaint by session (P3)

**Trigger.** Support forwards "the assistant gave nonsense at 14:32".
**Path.** Search by `userId`/`sessionId` → open session → pick failing trace →
read the span tree → inspect the retrieval results and the generation input.
**System behaviour.** Session view aggregates cost/latency/scores; span tree
shows retrieval-before-generation; payload viewer shows exactly what the model
received, with secrets redacted and truncation marked.
**Failure paths.** Payload not captured (capture level) → UI states
`payload not captured (capture level: metadata)` rather than an empty box.
**Must be true.** PR-M02-09, PR-M04-06, PR-M15-04, PR-M15-05, PR-M04-05.

### UJ-03 — Gate a pull request on evaluation (P2)

**Trigger.** A prompt change is opened as a PR.
**Path.** CI runs `tracelab gate` against the dataset version and the stored
baseline → comment appears with deltas → merge allowed only if the gate passes.
**System behaviour.** Exit code 0/1/2; report names regressed cases, regressed
evaluators, and the distance to the budget; evidence links resolve to stored runs.
**Failure paths.** Sample too small → `inconclusive` and a policy decision
(block or warn) stated in the comment; baseline missing → explicit error telling
the operator to set one, never a silent pass.
**Must be true.** PR-M11-01…PR-M11-11, PR-M14-01…PR-M14-05, NFR-DET-01.

### UJ-04 — Reproduce a published experiment (P4)

**Trigger.** A reviewer disputes a reported improvement.
**Path.** Open experiment → click "replay" → compare scores.
**System behaviour.** The run records dataset version, prompt version, config
version, model snapshot, evaluator versions, seed and code revision; replay
reproduces deterministic scores exactly; model-graded scores are re-run only if
the judge is available, else marked non-replayable with the reason.
**Must be true.** PR-M08-03, PR-M09-02, PR-M09-03, PR-M09-04, NFR-DET-06.

### UJ-05 — Agent incident with alerting (P5)

**Trigger.** Agent error rate crosses 5% in production.
**Path.** Alert fires to a webhook with evidence link → on-call opens the linked
trace set → filters by the failing tool → finds the MCP tool erroring → rollback.
**System behaviour.** Exactly one notification per window (no storm); the alert
payload contains a resolvable query plus the top failing components; the trace set
is filtered and pre-sorted by failure.
**Failure paths.** Insufficient samples → alert suppressed with a logged reason;
webhook unreachable → retried with backoff and a delivery status visible.
**Must be true.** PR-M12-01…PR-M12-05, PR-M02-04, PR-M13-01.

### UJ-06 — Diagnose a cost spike (P3/P5)

**Trigger.** Daily spend triples overnight.
**Path.** Open spend metric → break down by model, span type and prompt version →
drill into the offending traces → act.
**System behaviour.** Cost is attributed to specific dimensions that sum to the
total; unknown-cost spans are excluded and counted; the drill-down preserves the
filter set.
**Must be true.** PR-M06-02, PR-M06-06, PR-M06-07, PR-M15-02.

### UJ-07 — Turn a bad production trace into a regression test (P2)

**Trigger.** A user reports a wrong answer that no test covers.
**Path.** Open the trace → "promote to dataset" → attach expected output → run
the experiment → set the new run as baseline.
**System behaviour.** Promoted item retains provenance; the new dataset version is
immutable; the run compares against the previous baseline; the case is added to
the CI gate immediately.
**Must be true.** PR-M08-07, PR-M08-02, PR-M11-01, PR-M09-01.

### UJ-08 — Calibrate and trust a judge (P4)

**Trigger.** A team wants to use a model-graded metric in a gate.
**Path.** Run the judge over the labelled corpus → read agreement (κ) → decide
whether to gate on it.
**System behaviour.** The calibration harness reports agreement with sample size;
below threshold the metric is marked *uncalibrated* and excluded from gate
verdicts by default.
**Must be true.** PR-M07-04, PR-M07-05, PR-M11-07.

### UJ-09 — Self-host and recover (operator)

**Trigger.** The database volume is lost.
**Path.** Restore from `pg_dump` into a fresh database → boot → verify.
**System behaviour.** Traces, scores, experiments, audit events and API keys are
restored; boot reports schema level; the drill result is attached to the release.
**Must be true.** NFR-OPS-02, PR-M18-06, PR-M17-01.

### UJ-10 — Investigate a multimodal/MCP failure (P5)

**Trigger.** An agent stops processing PDF invoices.
**Path.** Filter traces by MCP server + tool → open the failing span → inspect the
content parts metadata (mime, size) → see the tool's redacted arguments and error.
**System behaviour.** Multimodal parts are typed with size/mime; oversized parts
show truncation markers; MCP identity is on the span; error text is preserved.
**Must be true.** PR-M02-03, PR-M02-04, PR-M04-09, PR-M13-01.

---

## 11. MVP boundaries

**MVP definition: `v0.3.0`** (ADR-0026) — the smallest release in which a new user
can point TraceLab at a **system under test**, upload a **golden dataset**, run it
and read an honest, reproducible report. `v0.2.0` is the Python foundation that
makes that possible and is **not** the MVP; `v0.1.0` was the bootstrap alpha
(TypeScript-only, no dataset versioning, no server-side baselines, no Python).

### 11.1 In the MVP

| Module | Included in MVP | Deliberately deferred |
| --- | --- | --- |
| M01 Python SDK | Nothing required for the MVP — black-box targets need no SDK | Whole module moves to v0.4.0 with telemetry |
| M02 Instrumentation | — | Entire module (v0.4.0) |
| M03 Ingestion | — (targets are called, not instrumented, at L0) | Entire module (v0.4.0) |
| M04 Trace engine | — | Entire module (v0.4.0) |
| M06 Metrics | Target-side latency per case | Percentiles, spend attribution |
| M07 Evaluation | Deterministic suite, thresholds, runner, provenance markers | Judge calibration harness, online evaluation, plugins |
| M08 Datasets | CRUD, immutable versions, JSONL import, digests | Splits, dedupe, trace→dataset promotion |
| M09 Experiments | Runs pinned to dataset + target versions | Grouping, replay matrix, flaky detection |
| M11 Regression | Baseline storage and the report model | Statistical guard, scheduled gate (v0.7.0) |
| M12 Alerting | — | Entire module, **after 1.0** (ADR-0029) |
| M13 Diagnosis | — | Entire module (v0.6.0) |
| M14 CI | — | Whole CLI and exit codes (v0.7.0) |
| M15 Dashboard | Run detail and case detail with explicit unknown states | Comparison, sessions, alerts screens |
| M16 Auth | Single-user local mode, one organisation, one key | Users, roles, project-scoped keys (v0.8.0) |
| M17 Audit | Mutation audit record from v0.2.0 | Export, retention policy |
| M18 Deployment | Health/ready/version, Compose stack, migrations | Self-metrics, retention tooling, backup drill |
| M19 Target evaluation | Target registry and versions, probe, generic HTTP connector, black-box runs (L0), deterministic metric catalog, coverage, unavailable-with-reason, deterministic re-run, self-contained case evidence | Instrumented runs and L1/L2 (v0.4.0), architecture map (v0.4.0), map-to-metric linkage (v0.5.0), fault localisation (v0.6.0), fault-injection benchmark (v0.7.0), multi-turn (v0.8.0) |

### 11.2 MVP definition of done

The MVP ships only when **all** of the following are true:

1. A new user registers a target and completes the first evaluation in ≤ 5
   minutes on a clean machine, recorded (`M`).
2. A stored run re-runs to identical deterministic scores and identical case
   order (`F`).
3. Dataset version immutability holds: editing creates a new digest, an old run
   still resolves its version (`I`).
4. Every metric that could not run is stored as `value = NULL` **with** a reason;
   no path returns `0` or a pass for an unmeasured metric (`U`,`E`).
5. Cross-project isolation is proven by a route matrix test (`I`).
6. `openapi.json` regenerates with no diff and matches API_DESIGN for the shipped
   routes (`S`).
7. CI is green on Node 20/22 and Python 3.9–3.13; coverage ≥ 85% on the shipped
   backend modules (`S`).
8. Deployment to a container host (API + Postgres) is documented and exercised
   (`D`).

### 11.3 MVP non-goals (explicit)

Instrumented runs and spans, the architecture map, fault localisation,
multi-turn, alerting, incidents, AI-assisted narration, prompt management, SSO,
audit export, sampling policies, OTLP ingestion, online evaluation.

---

## 12. Out-of-scope functionality

### 12.1 Permanent boundaries (product identity)

| Not building | Why |
| --- | --- |
| **AI gateway / proxy** | Holding provider keys makes TraceLab a single point of failure and a security liability; it also breaks provider independence. Observe from inside the process instead |
| **Prompt IDE / playground as the primary surface** | Focus is measurement, not authoring; a minimal replay-for-comparison exists but authoring stays in the user's repo |
| **Training / fine-tuning** | Different lifecycle, different data governance; TraceLab supplies the evidence, not the model |
| **Model routing / load balancing** | A runtime decision layer; conflicts with provider independence |
| **Opaque AI summaries as the primary answer** | Violates evidence-based diagnosis; AI is a narration layer over deterministic findings only |
| **Per-seat SaaS pricing model inside the OSS core** | Self-hostability and feature parity are promises, not tiers |

### 12.2 Deferred beyond v1.0.0

| Deferred | Rationale |
| --- | --- |
| **Alerts, alert events and incidents (M12)** | Moved after 1.0 by ADR-0029: thresholds must be measured against the v0.7.0 fault-injection benchmark before they are allowed to page a human. The interim path is a scheduled `tracelab gate` run plus documented Prometheus rules the operator owns |
| SAML/SCIM, approval workflows, per-field permissions | Enterprise complexity explicitly excluded from the initial release |
| On-call scheduling, paging, escalation | Integrate with existing pager via webhook |
| Statistical significance testing beyond min-sample and flakiness guards | Needs a defensible design; refuses to approximate |
| Anomaly detection via ML on metrics | Risk of fabricated confidence; deterministic thresholds first |
| Live tail over websockets | Real-time UX with infra cost; after stability |
| Mobile app | Not needed for the core job |
| Multi-region replication | Self-hosters can use their database's own replication |

---

## 13. Competitive differentiation

> Positioning is qualitative and based on publicly documented product shapes at
> the time of writing (2026-12). Verify before using any of this externally.

The space splits into three groups: **open-source tracing platforms**
(Langfuse, Arize Phoenix, OpenLLMetry-style instrumentation), **closed eval/trace
suites** (LangSmith, Braintrust, W&B Weave/Weights & Biases), and **LLM-aware
APM/gateways** (Helicone and similar proxy-first tools). Each solves part of the
problem well.

### 13.1 Where TraceLab is deliberately different

| # | Differentiation | Why it matters | Nearest alternatives |
| --- | --- | --- | --- |
| D1 | **Evidence-linked diagnosis as a first-class module** (M13) — every finding resolves to stored artifacts, and "inconclusive" is a valid, rendered outcome | Teams do not need another chart; they need to know what broke and to be able to prove it | Most tools offer dashboards and let humans correlate; few enforce artifact links |
| D2 | **Truth rules as product law** (MT-1…MT-7): `null ≠ 0`, denominators mandatory, no composite without formula | Removes the most common source of bad decisions in LLM ops: confident numbers built on absent data | Widely under-specified across the market |
| D3 | **Determinism and replayability as a gate requirement**, not a feature flag — experiments must replay or be marked non-replayable | Makes eval results defensible in review, publishable in research, and usable in CI | Eval suites emphasise comparison; replay guarantees are rarer |
| D4 | **Provider, framework and protocol independence including MCP and OTel GenAI** with no runtime proxy | Adopt without re-architecting; MCP coverage is a gap in most observability tools | Proxy-based tools invert this trade-off by design |
| D5 | **Asymmetric regression gate with per-evaluator drift and honest `inconclusive`** | Prevents both false-green (average hides one broken metric) and false-red (tiny samples) | Gates usually compare one aggregate number |
| D6 | **MIT, single-Postgres, air-gap-capable, zero egress** | Procurement, data residency and cost predictability | OSS competitors exist; air-gap + no-egress guarantees vary |
| D7 | **Optional AI everywhere, required AI nowhere** | A team can run the whole loop with no model credentials — auditable and cheap | Many products assume an LLM judge is the eval |

### 13.2 Where TraceLab will not compete

- **Prompt authoring UX.** If prompt engineering is your primary workflow, a
  dedicated prompt IDE is the better tool; TraceLab versions prompts to *attribute
  results*, not to author them.
- **Proxy/gateway cost savings.** Tools that sit in the request path can cache and
  route; TraceLab deliberately stays out of the data path.
- **Breadth of generic APM.** TraceLab will not replace your metrics/tracing
  backend for HTTP and database spans; it complements them.
- **Managed enterprise compliance programmes.** Certifications, DPAs and SLAs for
  a hosted offering are out of scope for the OSS core.

### 13.3 Honest weaknesses (to be managed, not hidden)

| Weakness | Mitigation |
| --- | --- |
| Smaller ecosystem than established tools | Ship adapters + OTel bridge early; document "bring your own instrumentation" |
| No managed cloud at launch | One-command Compose + Vercel dashboard path; hosting guide |
| Judge quality is the user's responsibility | Calibration harness with published thresholds; deterministic-first defaults |
| Feature breadth below incumbent suites | Depth on the loop (evidence → gate → reproduce) rather than breadth |

---

## 14. Milestones v0.1.0 → v1.0.0

The **schedule and exit criteria are authoritative in [ROADMAP.md](../ROADMAP.md)**;
this section is the requirements-side summary and must agree with it. Each
milestone names the modules it advances, so a requirement's `Rel` value in §8 can
be traced to exactly one release.

| Milestone | Theme | Modules advanced | Exit criteria |
| --- | --- | --- | --- |
| **v0.1.0** ✅ | Bootstrap alpha: the loop exists in one stack | M02–M07, M11, M15, M18 (partial) | met — verified in [BASELINE.md](BASELINE.md) §1 |
| **v0.2.0** | Python core: a deployable, migrated, tested service | M17, M18, M16 (local mode only) | 8 items — foundation, **not** the MVP |
| **v0.3.0** | Targets and golden datasets — **the MVP** | **M19**, M08, M07, M09, M11, M15 | 8 items |
| **v0.4.0** | Deep tracing and the architecture map | M01, M02, M03, M04, M19, M08, M15 | 7 items |
| **v0.5.0** | The metric catalog | M19, M06, M05, M07 | 6 items |
| **v0.6.0** | Errors and fault localisation | M13, M19 | 6 items |
| **v0.7.0** | Fault-injection benchmark and regression gate | M19, M11, M14, M07, M10, M09 | 7 items |
| **v0.8.0** | Multi-turn, safety and access control | M19, M16, M17, M15 | 6 items |
| **v0.9.0** | Hardening: nothing new, everything proven | non-functional §9, M18 | 7 items |
| **v1.0.0** | Release: the contract is frozen | all except M12 | 6 items |
| **post-1.0** | Alerts and incidents (M12), then Deferred §12.2 | M12 | see ADR-0029 |

Two consequences worth stating plainly:

1. **The product's centre of gravity moved.** v0.1.0 proved a tracing loop; the
   line to 1.0 is built around **target evaluation** (M19) — evaluating a system
   under test at whatever observability level it supports — with tracing as the
   detail layer that raises the level.
2. **Nothing was deleted to make room.** Requirements for alerts and incidents
   keep their IDs and their acceptance criteria; only their `Rel` became
   `post-1.0` (ADR-0029).

---

## 15. Requirements traceability

Requirement counts per module, the release span each module covers, and status
against the shipped `v0.1.0`. Status is a claim about the repository at that tag,
not about intent.

**Counting rules**, so the totals can be re-derived:

- *Requirements* is the number of `PR-Mxx-yy` rows in §8 (the tables are the only
  source; a row added there without a row here is a bug).
- *Target release* is the span of that module's `Rel` values, `v0.1 ✅` meaning
  "already observed at v0.1.0".
- Module status is 🟢 when every shipped requirement of the module is met and
  nothing in the module's own acceptance criteria is known broken, 🟡 when some
  behaviour exists but the module's goals are not met, ⛔ when nothing exists.

| Module | Requirements | Target release | Status at v0.1.0 |
| --- | --- | --- | --- |
| M01 Python SDK | 13 | v0.4 | ⛔ Not started |
| M02 Instrumentation | 11 | v0.4 | 🟡 Partial (span lifecycle, redaction, sessions) |
| M03 Ingestion API | 12 | v0.1 → v0.9 | 🟢 Core shipped (auth, idempotency, validation) |
| M04 Trace engine | 12 | v0.1 → v0.9 | 🟡 Partial (trees, status, rollups, pagination) |
| M05 Model registry | 9 | v0.1 → v0.5 | 🟡 Partial (price book, unknown handling, aliases) |
| M06 Metrics | 9 | v0.1 → v1.0 | 🟡 Partial (tokens, cost, percentiles) |
| M07 Evaluation | 12 | v0.1 → v0.7 | 🟡 Partial (deterministic suite, judge, runner) |
| M08 Datasets | 10 | v0.3 → v0.4 | ⛔ Not started (in-code cases only) |
| M09 Experiments | 10 | v0.3 → v0.7 | 🟡 Partial (runner produces runs; no grouping/replay) |
| M10 Prompt/config versions | 7 | v0.7 | ⛔ Not started |
| M11 Regression | 11 | v0.1 → v0.7 | 🟢 Core shipped (budgets, per-evaluator drift, report) |
| M12 Alerting | 9 | **post-1.0** | ⛔ Deferred by ADR-0029 |
| M13 Diagnosis | 8 | v0.6 | ⛔ Not started |
| M14 CI integration | 8 | v0.7 | 🟡 Partial (library API; no CLI) |
| M15 Dashboard | 11 | v0.1 → v1.0 | 🟡 Partial (overview, trace list/detail, eval history) |
| M16 Auth/workspaces/keys | 8 | v0.1 → v0.8 | 🟡 Partial (single shared key, local mode) |
| M17 Audit logs | 6 | v0.2 → v0.8 | ⛔ Not started |
| M18 Deployment/health | 8 | v0.2 → v1.0 | 🟡 Partial (health endpoint, Compose stack) |
| **M19 Target evaluation** | **26** | **v0.3 → v0.8** | ⛔ Not started — the MVP module |
| **Total** | **200** | | **2 core-shipped, 10 partial, 7 not started — 23 of 200 requirements (11.5%) at least partly met** |

The 23 are the requirements whose `Rel` is `v0.1 ✅` (21) or `v0.1 ✅ (partial)`
(2); the other 177 name a later milestone. A module can be 🟡 while its shipped
requirements are met, because the module's *goals* are not: `M15 Dashboard` shows
traces correctly but has no target, map or diagnosis surface.

### 15.1 Milestone mapping from the 1.0.0 schedule

The 1.0.0 specification numbered releases v0.2–v0.5; the schedule in
[ROADMAP.md](../ROADMAP.md) has nine milestones. The mapping used to re-base every
`Rel` value above is fixed here so a reader can follow an old thread:

| 1.0.0 value | 1.1.0 value | Why |
| --- | --- | --- |
| `v0.2` | `v0.3` | the MVP moved one release later (ADR-0026) |
| `v0.3` | per module: `v0.4` (SDK/instrumentation), `v0.5` (metrics), `v0.3` (datasets/experiments), `v0.7` (gate/CI/prompts) | the new schedule splits instrumentation, metrics and gating into separate milestones |
| `v0.4` | per module: `v0.6` (diagnosis), `v0.8` (auth/audit), `v0.9` (hardening), `v0.7` (benchmark) | previously one "operate it" release; now split by theme |
| `v0.5` | per module: `v0.6`, `v0.8`, `v0.9` | same |
| `v0.4`–`v0.5` in **M12** | `post-1.0` | ADR-0029 |

---

## 16. Product success metrics

### North star

**Weekly gated evaluations:** the number of pull requests or deployments per week
whose merge decision was produced by a TraceLab gate verdict. It measures the
loop closing, not vanity traffic.

### Adoption funnel

| Stage | Metric | Target by v1.0.0 |
| --- | --- | --- |
| Reach | GitHub stars / PyPI+npm downloads per month | track, no target |
| Activation | % of new installs that ingest ≥ 100 traces in week 1 | ≥ 60% |
| Loop | % of active installs that run ≥ 1 experiment | ≥ 40% |
| Gate | % of active installs running a gate in CI | ≥ 25% |
| Retention | % of installs active in week 4 | ≥ 50% |

### Product-quality guardrails (must not degrade)

| Metric | Target | Why |
| --- | --- | --- |
| Gate false-positive rate (regression flagged on an unchanged run) | ≤ 1% | False red destroys trust in CI |
| Gate false-negative rate on seeded regressions | ≤ 2% | False green is worse |
| Judge calibration on the reference corpus | κ ≥ 0.60, published | Prevents gating on noise |
| Alert precision (alerts that led to action) | ≥ 70% | Alert fatigue |
| Unknown-value correctness | 100% of unknown metrics render as unknown | Truth rules |
| Ingest drop rate (self-reported by SDKs) | ≤ 0.01% with zero unexplained drops | Data trust |
| Time to first trace (median, documented path) | ≤ 5 min | Activation |
| p95 trace detail load (1M spans) | ≤ 2 s | Usability |

---

## 17. Risks and open questions

### 17.1 Risk register

| ID | Risk | Likelihood | Impact | Mitigation | Signal to watch |
| --- | --- | --- | --- | --- | --- |
| R1 | Scope creep: 19 modules overwhelm a small team | High | High | Milestone exit criteria are the only scope authority; the MVP (v0.3.0) touches 7 of 19 modules and excludes M01–M04 entirely | Milestone slippage without criteria change |
| R2 | Python ↔ TypeScript divergence | High | High | Shared schema, shared redaction corpus, blocking parity test in CI | Parity fixture failures |
| R3 | Judge unreliability poisons gate trust | Medium | High | Calibration harness + `uncalibrated` labelling + deterministic-first defaults | κ drops below 0.60 |
| R4 | Storage cost explosion from full payload capture | Medium | Medium | Metadata-safe default, capture levels, retention, truncation caps | Bytes/day per 1k traces |
| R5 | Multimodal/MCP payloads turn into a blob store | Medium | Medium | References + metadata by default, size caps, no binary inline | Average span size |
| R6 | Alert fatigue (M12) | Medium | High | Min-sample guards, cooldown, mandatory evidence, precision metric | Alert→action ratio |
| R7 | Performance collapse on large projects | Medium | High | Perf budgets in CI from v0.3; 1M-span benchmark; index review | p95 query time |
| R8 | Security incident via telemetry (secrets/PII in prompts) | Low | Critical | Client-side redaction, capture levels, audit, disclosure policy | Redaction corpus escapes |
| R9 | Self-host complexity drives abandonment | Medium | High | Compose-first, single Postgres, air-gap drill, ≤ 5 min activation | Activation rate |
| R10 | `PostgresStore` proves inadequate at scale | Low | Medium | Benchmarks from v0.3; documented indices; partitioning option in v0.5 | Ingest p95 at 10M spans/day |
| R11 | Competition ships evidence-linked diagnosis first | Medium | Medium | Depth over breadth; ship M13 in v0.4–v0.5 | Market scan each milestone |
| R12 | Inconclusive verdicts annoy users into disabling gates | Medium | Medium | Clear messaging with the minimum sample required and a suggested fix | % gates set to warn-only |

### 17.2 Open questions (decisions required)

| # | Question | Options | Recommendation | Blocks |
| --- | --- | --- | --- | --- |
| Q1 | Is a hosted/managed offering in scope at all? | none / later / parallel | None before v1.0.0 | Roadmap, NFR-PRIV-05 |
| Q2 | Python SDK priority: async-first or sync-first? | async-first / sync-first | Sync-first with full async support (asyncio apps are common but sync quickstarts drive activation) | M01 design |
| Q3 | Default capture level | `metadata` / `summary` / `full` | `summary` (no raw prompts unless opted in) | NFR-PRIV-01, M02 |
| Q4 | Judge calibration threshold | κ ≥ 0.6 / accuracy ≥ 0.8 / user-set | κ ≥ 0.60 default, user-overridable | PR-M07-05 |
| Q5 | Statistics beyond min-sample guards | now / post-1.0 | Post-1.0 (refuse to approximate) | PR-M11-07 |
| Q6 | OTel: ingest only, or also export? | ingest / both | Ingest in v0.3; export evaluated post-1.0 | PR-M02-11 |
| Q7 | Multi-tenancy timing | v0.4 / post-1.0 | v0.4 (needed for teams, but keep RBAC minimal) | M16 |
| Q8 | Retention default | 30d / 90d / unlimited | 30 days with a visible growth projection | NFR-PRIV-02 |
| Q9 | Which CI provider to template first | GitHub / GitLab / generic | GitHub Actions template, generic CLI always | PR-M14-05 |
| Q10 | Data residency requirements from design partners | none / EU / per-tenant | Unconstrained by design (self-host); confirm with partners | NFR-PRIV-05 |

---

## 18. Appendix A — wire format, error taxonomy, glossary

### A.1 Wire format (normative sketch)

The shipped zod schemas are authoritative; this is the shape they encode.

```json
{
  "traces": [
    {
      "id": "trc_01h...",
      "projectId": "production",
      "name": "support-agent",
      "timestamp": "2026-12-27T09:00:00.000Z",
      "sessionId": "sess_9f2a",
      "userId": "user_1042",
      "tags": ["prod", "support"],
      "environment": "production",
      "release": "a41f9c2",
      "promptVersion": "support-agent@7",
      "configVersion": "cfg_default@3",
      "input": { "question": "..." },
      "output": "...",
      "metadata": { "channel": "web-chat" },
      "spans": [
        {
          "id": "spn_01h...",
          "traceId": "trc_01h...",
          "parentId": null,
          "name": "draft-answer",
          "type": "llm",
          "startTime": "2026-12-27T09:00:00.120Z",
          "endTime": "2026-12-27T09:00:01.360Z",
          "status": "ok",
          "level": 1,
          "model": "gpt-4o-mini",
          "provider": "openai",
          "usage": { "input": 1840, "output": 210, "cacheRead": 0, "total": 2050 },
          "costUsd": 0.000402,
          "priceBookVersion": "2026-12-01",
          "ttftMs": 240,
          "attributes": { "temperature": 0.2 }
        }
      ]
    }
  ]
}
```

Invariants enforced at ingest: `usage.total` derived when absent; `costUsd: null`
when the model is unregistered; `durationMs` never negative; `level` ≤ 64;
`parentId` must not create a cycle; unknown top-level fields preserved under
`attributes.unmapped`.

Scores travel separately:

```json
{
  "scores": [
    {
      "traceId": "trc_01h...",
      "spanId": "spn_01h...",
      "name": "groundedness",
      "value": 0.88,
      "dataType": "numeric",
      "source": "evaluator",
      "evaluatorId": "ev_groundedness",
      "evaluatorVersion": "1.1.0",
      "comment": "All claims supported by retrieved policy."
    }
  ]
}
```

### A.2 Error taxonomy (normative codes)

Every error response uses `{ error, code, message, issues? }`. Codes are stable.

| Code | HTTP | Meaning | Client action |
| --- | --- | --- | --- |
| `invalid_payload` | 400 | Schema violation; `issues[]` names field paths | Fix payload, do not retry |
| `payload_too_large` | 413 | Exceeds trace/span/size limits | Split the batch |
| `unauthorized` | 401 | Missing or invalid credential | Refresh key |
| `forbidden` | 403 | Authenticated but not permitted for this resource | Use a key scoped to the project |
| `project_mismatch` | 403 | Key's project ≠ payload project | Fix configuration |
| `not_found` | 404 | Unknown resource or outside your tenancy | Verify id |
| `identity_conflict` | 409 | Attempt to change an immutable identity | New id instead |
| `cyclic_parent` | 400 | Span parent chain contains a cycle | Fix instrumentation |
| `max_depth_exceeded` | 400 | Span depth > 64 | Restructure or flatten |
| `evaluator_version_immutable` | 409 | Attempt to republish a used evaluator version | Publish a new version |
| `dataset_version_referenced` | 409 | Deleting a version in use by a retained run | Retain or detach |
| `missing_variable` | 400 | Prompt template variable absent from the case | Fix dataset item |
| `alias_conflict` | 409 | Model alias already bound | Choose another alias |
| `rate_limited` | 429 | Quota exceeded; `Retry-After` present | Back off |
| `store_unavailable` | 503 | Database unreachable; no partial writes | Retry with backoff |
| `inconclusive_insufficient_sample` | 200 (report field) | Gate cannot decide; minimum named | Add cases |
| `model_unavailable` | 200 (report field) | Replay blocked because the judge model is retired | Mark non-replayable |
| `audit_immutable` | 405 | Attempt to modify or delete an audit event | None; expected |
| `internal_error` | 500 | Unexpected; message intentionally generic | Report with request id |

### A.3 Glossary

| Term | Definition |
| --- | --- |
| **Trace** | One end-to-end request through an AI application |
| **Span** | A unit of work inside a trace (generation, tool, retrieval, agent, chain, event) |
| **Generation** | An `llm`-typed span carrying model, usage and cost |
| **Score** | A measurement on `0..1`, higher better, with source and evaluator provenance |
| **Evaluator** | Versioned scoring function; deterministic, model-graded or statistical |
| **Judge** | A model-graded evaluator; must record model, prompt version and params |
| **Dataset version** | Immutable, content-addressed snapshot of evaluation inputs |
| **Experiment** | Set of runs over one dataset version along declared axes |
| **Run** | One configuration executed over one dataset version, fully recorded |
| **Baseline** | The stored reference a gate compares a run against |
| **Gate** | Pass/regression/inconclusive verdict produced from a run vs baseline |
| **Inconclusive** | A first-class outcome when evidence is insufficient to decide |
| **Coverage** | Share of events with a measured value for a metric (denominator discipline) |
| **EvidenceRef** | Pointer `{type, id, field?}` to a stored artifact; must resolve |
| **Capture level** | `metadata` → `summary` → `full`; how much payload is transmitted |
| **Price-book version** | The dated price table used to compute a stored cost |
| **Replayable** | A run whose recorded inputs and versions allow identical re-execution |

---

*End of specification. Amendments require a version bump here plus a CHANGELOG
entry. Implementation status lives in the milestone issues and in
[ROADMAP.md](../ROADMAP.md).*
