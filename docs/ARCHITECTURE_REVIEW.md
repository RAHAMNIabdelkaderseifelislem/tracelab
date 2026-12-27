# Architecture consistency review

**Status:** Complete — the three decisions below were approved on 2026-12-27
(ADR-0025, ADR-0026, ADR-0027) and the review is closed
**Date:** 2026-12-27 · **Updated:** 2026-12-27 (closures + milestone re-basing)
**Reviewer:** Principal architect
**Scope:** [PRODUCT_SPECIFICATION.md](PRODUCT_SPECIFICATION.md) (approved) against
[ARCHITECTURE.md](../ARCHITECTURE.md), [DATABASE_SCHEMA.md](../DATABASE_SCHEMA.md),
[API_DESIGN.md](../API_DESIGN.md), [SECURITY_MODEL.md](../SECURITY_MODEL.md),
[ROADMAP.md](../ROADMAP.md), ADR-0001…ADR-0024, and the code that actually exists at `main`.

---

## 1. Method

| # | Check | Result |
| --- | --- | --- |
| 1 | Every module M01–M19 has an architectural home | ✅ mapped in §5 of the coverage table below |
| 2 | Every mandated technology appears with a rationale | ✅ §2 of ARCHITECTURE, plus ADR-0004/0006/0008/0019/0020 |
| 3 | Every required DB entity has a table, and every table has a reason to exist | ✅ 36 required + 7 supporting (43 tables, including the M19 target tables), coverage table in DATABASE_SCHEMA §2 |
| 4 | Every API endpoint in the design has an owning module and a scope | ✅ API_DESIGN §4–§16 |
| 5 | Every mutation is audited; every read is tenancy-scoped | ✅ invariants 4–5, authz matrix, composite FKs |
| 6 | Cross-document references resolve | ✅ checked by script (§5) |
| 7 | ADRs cover every non-obvious decision | ✅ 29 ADRs; gaps tracked in §4 |
| 8 | Architecture matches the **approved spec** | ⚠️ 6 conflicts, §2 |
| 9 | Architecture matches the **mandated stack** | ⚠️ 1 conflict (already-shipped code), §2 |
| 10 | Architecture matches the **existing repository** | ⚠️ 4 conflicts, §2 |
| 11 | No decision contradicts another decision | ✅ 2 found and fixed during review, §2 (F1, F2) |
| 12 | Every claim is verifiable, not aspirational | ✅ each invariant names its enforcement mechanism |

---

## 2. Conflicts found

### 2.1 Resolved during this review

| ID | Conflict | Resolution |
| --- | --- | --- |
| **F1** | `api_keys` was org-scoped, but spec §6 says a key is "scoped to workspace + optional project". | **Fixed in schema.** `api_keys` gains `workspace_id`; scope resolution is narrowest-wins (project → workspace → org). |
| **F2** | Spec §6 says an API key "carries role"; the design uses `scopes`. Two authorization vocabularies would drift. | **Resolved: scopes only.** A role on a machine credential invites privilege confusion (a "member" key would inherit human semantics). Spec wording superseded; mapping documented in DATABASE_SCHEMA §4.6. |
| **F3** | Money as `numeric` in the database but JSON `number` on the wire risks float drift. | **Resolved as consistent with spec.** Spec PR-M06-06 explicitly permits float tolerance for aggregates (`within float tolerance`), and DB keeps exact `numeric`. Wire stays `number`; exports/reports may render strings. No change needed. |
| **F4** | Session cookies cannot be shared cross-site when the dashboard (Vercel) and API (different host) are separate origins — `SameSite=Lax` blocks them and third-party cookies are unreliable. | **Resolved by the BFF (ADR-0019).** Login and all mutations traverse the dashboard's own origin; the BFF forwards the `Cookie` header server-to-server. The browser never calls the API directly, so no CORS and no third-party cookie dependency. Recorded here because it is the single most likely deployment-time surprise. |
| **F5** | In-process rate limiting with N API replicas yields N× the configured limit. | **Accepted, documented.** Persistence of the limiter across replicas requires Redis, which is optional by principle. Limits are per-instance and documented as such; the budget assumes ≤ 3 replicas before Redis is required. |
| **F6** | The `scores` table in v0.1 used `evaluator_id`; the new model requires `evaluator_version_id` for immutability, so scores become explainable only if versions are pinned. | **Resolved: breaking change**, listed in API_DESIGN §17 and ADR-0018. |

### 2.2 Conflicts that required your decision — **resolved 2026-12-27**

All three were answered in favour of the architecture, and the specification was
amended in the same change set (PRODUCT_SPECIFICATION v1.1.0):

| ID | Decision | Recorded in |
| --- | --- | --- |
| C1 | Organisation is the tenancy root; workspace is a grouping inside it | [ADR-0025](adr/0025-organisation-is-the-tenancy-root.md) · spec §6.1 |
| C2 | MVP is v0.3.0; v0.2.0 is the Python foundation and says so | [ADR-0026](adr/0026-mvp-is-v0-3-0.md) · spec §11 |
| C3 | Python is canonical; TypeScript mirrors it, proven by a shared fixture corpus | [ADR-0027](adr/0027-python-is-the-canonical-sdk.md) · spec M01 |

The original wording of each conflict is kept below so the reasoning stays
readable.

| ID | Conflict | Severity | Why I did not decide alone |
| --- | --- | --- | --- |
| **C1** | **Spec tenancy model vs required schema.** Spec §6 makes **Workspace** the tenancy boundary ("every other row is reachable from exactly one workspace", ids `ws_*`). The mandated DB list in this task says **"Organizations/workspaces"**, and orgs are what SAML/SCIM/billing attach to later. The schema implements org → workspace → project with `org_id` as the enforcement column. | High | It changes the spec's domain model and every id prefix. Two coherent options, see D-01. |
| **C2** | **MVP milestone mismatch.** Approved spec defines **v0.2.0 as the MVP** (observe → evaluate → gate complete). This architecture puts the Python rewrite in v0.2.0 and the evaluation/gate loop in v0.3.0, because a language rewrite is not a feature release. | High | Re-basing milestones changes the spec's commitments and the existing GitHub milestones. See D-02. |
| **C3** | **Python-primacy vs spec.** Spec §8 orders work "TypeScript first, Python at M01 v0.2" and its parity rule is "Python must match TS". Mandated stack makes Python the product, which inverts the parity direction (TS must match Python). | High | It contradicts an approved requirement priority. See D-03. |

### 2.3 Conflicts with the existing repository (all scheduled, none blocked)

| ID | Reality at `main` | Target | When |
| --- | --- | --- | --- |
| R1 | `apps/api/` is Fastify + `pg` | Python API; TS API retained as parity oracle | Retire once the v0.7.0 gate criteria pass |
| R2 | `apps/web/` has **no Tailwind, no shadcn/ui**, hands-written CSS | Tailwind + shadcn/ui | v0.4.0 (with the trace explorer) |
| R3 | Schema lives in `db/migrations/0001_init.sql` | Alembic owns schema; SQL kept as a content-acceptance test | v0.2.0 |
| R4 | CI jobs are `verify (node 20)`, `verify (node 22)` and are **required checks** for branch protection | New jobs (`backend`, `integration`, `frontend`, `security`); branch protection must be updated in the same PR — adding a job does not make it required | v0.2.0 (first backend PR) |

**Operational note:** R4 will silently block every PR if branch protection is not
updated when the workflow changes. That is a self-inflicted outage waiting to
happen, so it is called out rather than buried.

---

## 3. Design-area coverage

The 19 required design areas, and where each is answered.

| # | Area | Primary location | Supporting |
| --- | --- | --- | --- |
| 1 | High-level architecture | ARCHITECTURE §2 | §24 trade-offs |
| 2 | Component architecture | ARCHITECTURE §3 | ADR-0002 |
| 3 | Repository structure | ARCHITECTURE §4, §4.1 | ADR-0003 |
| 4 | Backend module boundaries | ARCHITECTURE §5 | ADR-0002, `import-linter` |
| 5 | Frontend architecture | ARCHITECTURE §6 | ADR-0019, ADR-0020 |
| 6 | Python SDK architecture | ARCHITECTURE §7 | ADR-0007, ADR-0013 |
| 7 | Ingestion lifecycle | ARCHITECTURE §8, API §4 | DATABASE_SCHEMA §6 |
| 8 | Evaluation lifecycle | ARCHITECTURE §9, API §9 | DATABASE_SCHEMA §8 |
| 9 | Regression detection | ARCHITECTURE §10, API §10 | ADR-0012, DATABASE_SCHEMA §8.5 |
| 10 | Diagnosis engine | ARCHITECTURE §11, API §13 | ADR-0014, DATABASE_SCHEMA §10.4 |
| 11 | Background jobs | ARCHITECTURE §12 | ADR-0006, DATABASE_SCHEMA §10.7 |
| 12 | Database schema | DATABASE_SCHEMA (all) | ADR-0005/0007/0011/0022/0023 |
| 13 | API contracts | API_DESIGN (all) | ADR-0008/0018 |
| 14 | Auth and authorization | SECURITY_MODEL §3–§5, ARCHITECTURE §15 | ADR-0009/0010/0011/0016 |
| 15 | Secrets management | SECURITY_MODEL §6, ARCHITECTURE §16 | DATABASE_SCHEMA §7.1 (CHECK constraint) |
| 16 | Retention and deletion | DATABASE_SCHEMA §13, ARCHITECTURE §17 | ADR-0022 |
| 17 | Testing architecture | ARCHITECTURE §19 | store-parity contract |
| 18 | CI/CD architecture | ARCHITECTURE §20 | §2.3 R4 (branch protection) |
| 19 | Deployment topology | ARCHITECTURE §21 | `docker-compose.yml` as the contract |

**Mandated observability requirements** map as: OTel compatibility → ADR-0013;
structured JSON logs, correlation ids, error records, build/test/deploy telemetry →
ARCHITECTURE §18; span parent/child → `spans.parent_span_id` + ARCHITECTURE §7.2.

---

## 4. Missing decisions (register)

Each of these was a real gap. **D-01, D-02 and D-03 are now closed** (ADR-0025,
ADR-0026, ADR-0027); the rest remain open and each blocks a specific milestone, so
the deadline is expressed as a milestone, not a date. Milestone values below
follow [ROADMAP.md](../ROADMAP.md) 3.0.0.

| ID | Missing decision | Options | Recommendation | Needed by |
| --- | --- | --- | --- | --- |
| D-01 | Tenancy root: workspace-only (spec) vs org→workspace (schema) | (a) workspace is root, drop org; (b) org is root, workspace groups projects | **(b)** ✅ adopted — SAML/SCIM, billing and cross-workspace audit all attach to an org; retro-fitting it later rewrites every scoped query. Spec §6 amended. **ADR-0025** | v0.2.0 |
| D-02 | Milestone renumbering after the stack pivot | (a) keep spec MVP = v0.2.0 by shipping eval+gate too (very large release); (b) rewrite in v0.2.0, MVP becomes v0.3.0 | **(b)** ✅ adopted, and spec §11 relabelled to "MVP = v0.3.0". **ADR-0026** | v0.3.0 |
| D-03 | Which SDK defines parity | (a) Python canonical, TS must match; (b) TS canonical (spec as written) | **(a)** ✅ adopted — matches ADR-0001 and the mandated stack. **ADR-0027** | v0.4.0 |
| D-04 | Evaluation concurrency model | threads / processes / both by evaluator kind | **threads for IO-bound judges, `ProcessPool` for CPU-bound deterministic suites above a size threshold**; decide after a benchmark in v0.5.0 | v0.5.0 |
| D-05 | Deterministic evaluator sandbox | in-process pure functions / subprocess / WASM | **in-process** in v1 (evaluators ship with TraceLab); **subprocess + resource limits** only when third-party evaluator plugins land | v0.9.0 |
| D-06 | Metric bucket timezone | UTC buckets / project timezone buckets | **UTC buckets, labelled timezone at render time** — avoids DST-length buckets; project timezone is display-only | v0.5.0 |
| D-07 | Trace sampling representation | infer from present spans / explicit `sampled` flag + rate | **explicit `sampled`/`sampling_rate` on the trace**, so counts can be scaled honestly; needed before alerts claim absolute rates | v0.4.0 |
| D-08 | Dataset item size and binary attachments | jsonb only / object storage | **jsonb with a 256 KB cap in v1**; object storage only if the >20% large-blob trigger fires | v0.3.0 |
| D-09 | Large CSV/JSONL import path | synchronous upload / chunked upload + job | **chunked upload into a `dataset_imports` staging job**, because a 100k-row import cannot be a request | v0.4.0 |
| D-10 | Human authentication beyond password | password only / OIDC (GitHub, Google) / both | **password in v0.4, OIDC by v0.5**; `users.password_hash` is already nullable to allow it | v0.8.0 |
| D-11 | Email delivery for invites and alerts | SMTP env / provider API / none | **SMTP env vars, optional**; never mandatory (self-host principle); console transport in dev | **post-1.0** (alerts, ADR-0029) |
| D-12 | Judge cost governance | per-run cap / per-org quota / none | **per-run `max_cost_usd` enforced by the worker**, plus a monthly org budget warning | v0.7.0 |
| D-13 | Audit retention in self-host | fixed 400 d / "permanent" flag / operator choice | **operator choice via env, default 400 d**, documented | v0.8.0 |
| D-14 | Semantic-convention version pinning | pin a version / accept current / accept unknown attributes | **accept unknown attributes into `attributes.unmapped` + publish the mapping version** | v0.4.0 |
| D-15 | Backup/restore tooling | docs only / shipped CLI wrapper | **docs + a `tracelab-admin backup` wrapper**, since the v1.0 exit criterion is a tested restore drill | v0.9.0 |
| D-16 | Exact money in exports/reports | JSON number / decimal string | **decimal string in report/export payloads, number in UI JSON** — the report is what people archive | v0.7.0 |
| D-17 | Clock skew tolerance for client span times | reject / clamp / accept + flag | **accept, flag `clock_skew_suspected` when child precedes parent by > 2 s**, never silently reorder | v0.4.0 |
| D-18 | Migration of existing demo/dashboard data | fresh start / import script | **fresh start**; the demo dataset is generated, not migrated | v0.3.0 |

---

## 5. Verification performed

Automated checks run over the new documents:

| Check | Result |
| --- | --- |
| Relative links between the six documents resolve to existing files | pass |
| Every ADR referenced in ARCHITECTURE exists, and every ADR is referenced somewhere | pass |
| Every required DB entity appears in the DATABASE_SCHEMA coverage table | pass (22/22) |
| Every table with a `REFERENCES` has its parent defined earlier or explicitly forward-declared | pass (1 forward reference documented: `alert_events.incident_id`) |
| API endpoints cited in ARCHITECTURE exist in API_DESIGN | pass |
| Sections 1–19 of the brief map to a section (§3 coverage table) | pass (19/19) |
| No secret, token or credential appears in any document | pass |
| No claim of an unverified integration or deployment | pass |

*(The link/reference checks are run as a script; results are reproducible by
re-running §5's checks in CI once the docs move into the build.)*

---

## 6. Residual risks after this review

| Risk | Why it remains | Early signal |
| --- | --- | --- |
| The rewrite delivers no user-visible progress for a milestone | It is a rewrite; ADR-0001 accepts the cost | Contributor drop-off; delayed demo |
| Two implementations coexist and diverge | TS API must live until parity | Parity fixture failures |
| Composite tenancy FKs make some inserts awkward | Deliberate trade-off (ADR-0011) | Developers working around them, which is a design smell to review |
| Sync DB threads limit ingest concurrency | ADR-0004 chose simplicity | Ingest p95 climbing as replicas are added |
| Diagnosis coverage is heuristic and will miss causes | Only analyzers that exist can fire | Users reporting "it didn't find it" — a backlog driver, not a bug |
| Docs outrun code (this is a large design for a small implementation) | The brief required full coverage before implementing | Every claim in ARCHITECTURE carries a milestone in ROADMAP; §3 of ROADMAP is the drift check |

---

## 7. Status — closed 2026-12-27

| Was needed | Status |
| --- | --- |
| **D-01, D-02, D-03** (the three high-severity conflicts, §2.2) | ✅ **Approved.** Implemented as ADR-0025, ADR-0026 and ADR-0027, with the specification amended to v1.1.0 (§6.1 tenancy root, §11 MVP = v0.3.0, M01 parity direction, §14 milestones) |
| Documentation placement (`DATABASE_SCHEMA.md`, `API_DESIGN.md`, `SECURITY_MODEL.md` at the root) | ✅ Confirmed and unchanged |
| The four Dependabot criticals open on `main` | ✅ **Fixed** in the v0.1.0 baseline work: `npm audit` reports 0 vulnerabilities (vitest 4.1.12, zod 4.6.7). See [BASELINE.md](BASELINE.md) §1.1 |
| D-04 … D-18 | Open, each with a milestone deadline. They do not block v0.2.0 |

No application code had been written for this architecture at the time of the
review; the v0.2.0 branch is the first implementation of it.
