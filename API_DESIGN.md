# API design

**Status:** Accepted for implementation planning · **Version:** 1.1.0 · **Date:** 2026-12-27
**Base URL:** `https://<host>/v1` · **Contract:** OpenAPI 3.1, generated from Pydantic v2 models
**Companions:** [ARCHITECTURE.md](ARCHITECTURE.md) §14 · [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) · [SECURITY_MODEL.md](SECURITY_MODEL.md)

> The OpenAPI document is a **generated artifact**, never hand-edited. It is the
> single source of truth for the TypeScript client, both SDKs, and contract tests.
> CI fails if the committed `openapi.json` differs from a fresh generation.

---

## 1. Conventions

| Topic | Decision | Rationale |
| --- | --- | --- |
| Versioning | Path prefix `/v1`. Breaking change ⇒ `/v2`; additive change stays in `/v1` | Explicit, cacheable, trivially routable |
| Format | JSON only, UTC ISO-8601 with `Z` or offset | Ambiguity in time is a support ticket |
| Field naming | `camelCase` in JSON, `snake_case` in Python/DB, converted at the boundary | JS clients get what they expect; Python stays idiomatic |
| Unknown values | `null` — never `0`, never `""`. Documented per field | PP-10 (no fabricated metrics) is enforced in the contract |
| Pagination | Cursor: `?limit=…&cursor=…` → `{items, nextCursor}` | Offset pagination degrades and duplicates rows under concurrent writes |
| Filtering | Explicit query params; repeated params for multi-value (`?tag=a&tag=b`) | Discoverable in OpenAPI |
| Sorting | `?sort=timestamp:desc` with a documented allowlist | Prevents unindexed sort explosions |
| Idempotency | Client-supplied ids for telemetry; `Idempotency-Key` header for expensive mutations | Retries are normal; double-charging a judge budget is not |
| Errors | Uniform envelope with a stable `code` (§2) | Clients branch on codes, not on prose |
| Request ids | `X-Request-Id` accepted or minted; echoed on every response | Ties HTTP, logs, audit and traces together |
| Auth | `Authorization: Bearer <api-key>` for machine clients; session cookie for the dashboard | Two very different lifetimes |
| Content limits | 2 MB body, 500 traces or 2 000 spans per ingest request | Bounded memory in the hot path |
| Rate limits | 429 + `Retry-After` + `X-RateLimit-*` headers | Backpressure the SDK understands |
| Deprecation | `Deprecation` + `Sunset` headers, ≥ 90 days notice, documented in CHANGELOG | Self-hosters upgrade lazily |

### 1.1 Response envelope

Reads return the resource or a page. Collection endpoints always return:

```json
{ "items": [ … ], "nextCursor": "MjAyNi0xMi0yN1QxMDowMDowMFp8dHJjXzAxag" }
```

`nextCursor` is `null` on the last page. It is opaque, base64url, and encodes
`(timestamp, id)` so pagination is stable under concurrent inserts.

---

## 2. Error taxonomy

Every error response has the same shape:

```json
{
  "error": "validation_failed",
  "code": "invalid_payload",
  "message": "2 of 500 spans were rejected",
  "requestId": "01JGF3ZK8Q9V2M4T6B8N0P1R2S",
  "issues": [
    { "path": "spans[3].endTime", "code": "time_order", "message": "endTime precedes startTime" }
  ]
}
```

Codes are stable and exhaustive (spec Appendix A.2); this table assigns HTTP
status and the client action:

| Code | HTTP | Meaning | Client action |
| --- | --- | --- | --- |
| `invalid_payload` | 400 | Schema violation | Fix; do not retry |
| `payload_too_large` | 413 | Body/item limit exceeded | Split the batch |
| `database_busy` | 503 | A transient database condition (SQLite's single writer, a Postgres restart) | Retry after `Retry-After` (1 s); the SDK already retries once |
| `unauthorized` | 401 | Missing/invalid credential | Refresh or fix key |
| `forbidden` | 403 | Authenticated but not permitted | Use a differently scoped key |
| `project_mismatch` | 403 | Key doesn't cover the payload project | Fix configuration |
| `not_found` | 404 | Unknown or outside tenancy | Verify id (never reveals existence across orgs) |
| `identity_conflict` | 409 | Immutable identity changed | New id |
| `cyclic_parent` | 400 | Span parent cycle | Fix instrumentation |
| `max_depth_exceeded` | 400 | Depth > 64 | Flatten |
| `evaluator_version_immutable` | 409 | Attempt to mutate a published version | Publish new version |
| `dataset_version_referenced` | 409 | Version in use by a retained run | Detach or retain |
| `missing_variable` | 400 | Template variable absent | Fix dataset item |
| `alias_conflict` | 409 | Alias already bound | Choose another |
| `rate_limited` | 429 | Quota | Back off per `Retry-After` |
| `store_unavailable` | 503 | DB unreachable; nothing written | Retry with backoff |
| `audit_immutable` | 405 | Attempt to modify audit | None; expected |
| `model_unavailable` | 200 (field) | Replay blocked: model retired | Mark non-replayable |
| `inconclusive_insufficient_sample` | 200 (field) | Gate cannot decide | Add cases |
| `internal_error` | 500 | Unexpected; generic message only | Report with `requestId` |

---

## 3. Authentication surface

| Endpoint | Method | Auth | Purpose |
| --- | --- | --- | --- |
| `/v1/auth/login` | POST | none (rate-limited) | Email + password → session cookie |
| `/v1/auth/logout` | POST | session | Revoke current session |
| `/v1/auth/session` | GET | session | Current user, orgs, roles |
| `/v1/auth/password/reset` | POST | none | Request reset token (always 202, no user enumeration) |
| `/v1/auth/password/reset/confirm` | POST | token | Set new password |

```http
POST /v1/auth/login
{ "email": "dev@example.com", "password": "…" }

HTTP/1.1 200 OK
Set-Cookie: tl_session=<opaque>; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=43200
{ "user": { "id": "usr_…", "email": "dev@example.com", "name": "Dev" },
  "orgs": [ { "id": "org_…", "role": "owner", "workspaces": [ … ] } ] }
```

Session tokens are opaque (not JWTs) and hashed at rest, so revocation is real and
immediate. Trade-off accepted: every authenticated request costs one indexed
lookup — measured in the performance budget, currently ~0.2 ms.

---

## 4. Ingestion

All write endpoints are `POST`, idempotent by client-generated id, and return
counts rather than bodies (the SDK does not read them).

### 4.1 `POST /v1/ingest/traces`

Scope: `ingest:write`. Body ≤ 2 MB.

```json
{
  "traces": [{
    "id": "trc_01JGF3ZK8Q9V2M4T6B8N0P1R2S",
    "projectId": "prj_01H…",
    "environment": "production",
    "name": "support-agent",
    "timestamp": "2026-12-27T09:00:00.000Z",
    "sessionId": "sess_9f2a",
    "userRef": "usr_hash_7c1f",
    "release": "a41f9c2",
    "tags": ["prod","support"],
    "input": { "question": "…" },
    "output": "…",
    "metadata": { "channel": "web" },
    "spans": [{
      "id": "spn_01JGF3ZK8Q…",
      "parentId": null,
      "name": "draft-answer",
      "type": "llm",
      "startTime": "2026-12-27T09:00:00.120Z",
      "endTime": "2026-12-27T09:00:01.360Z",
      "status": "ok",
      "model": "gpt-4o-mini",
      "provider": "openai",
      "usage": { "input": 1840, "output": 210, "cacheRead": 0 },
      "attributes": { "temperature": 0.2 },
      "modelCall": { "finishReason": "stop", "ttftMs": 240 }
    }]
  }]
}
```

Response `202` — partial success is the contract, never all-or-nothing:

```json
{
  "accepted": 1,
  "rejected": [
    { "traceId": "trc_…", "spanId": "spn_…", "code": "max_depth_exceeded",
      "message": "span depth 71 exceeds 64" }
  ],
  "dropped": { "spans": 0, "events": 0 },
  "requestId": "01JGF…"
}
```

`totalTokens` and `costUsd` are **computed server-side** from the price book —
clients cannot assert a cost. Unknown model ⇒ `costUsd: null` in every read.

### 4.2 `POST /v1/ingest/events`

Scope `ingest:write`. Point-in-time events attached to a trace (optionally a span).

### 4.3 `POST /v1/scores`

Scope `scores:write`. Used by SDK calls to `score()` and by external evaluators.

```json
{ "scores": [{
  "id": "scr_01J…", "traceId": "trc_…", "spanId": "spn_…",
  "name": "groundedness", "value": 0.88, "dataType": "numeric",
  "source": "evaluator", "evaluatorVersionId": "evv_…", "comment": "…"
}]}
```

`value` outside `0..1` ⇒ `400 invalid_payload` (the scale is not negotiable).

#### v0.2.0 ingest rules worth stating

- **A batch must be unambiguous.** Two traces with the same id, or two spans with
  the same id, inside one request ⇒ `400 invalid_payload` naming the second
  occurrence (`traces.1.id`). The reference kept the last copy silently; a client
  that batched a retry with a changed payload replaced data with no signal. The
  same id in *two* requests is an idempotent replay and is still accepted.
- **A body over 8 MiB is refused with `413 payload_too_large`** before parsing,
  declared length or chunked (`TRACELAB_MAX_REQUEST_BYTES`). Batch ceilings
  (200 traces, 500 spans per trace, 500 scores) bound the parsed side.
- **Payloads are redacted on ingest.** The same fields the SDK redacts are
  re-scrubbed server-side; a raw client cannot store a provider key, a bearer
  token or a card number.

### 4.4 `POST /v1/ingest/otlp/v1/traces`

Scope `ingest:write`. Accepts OTLP/HTTP JSON; maps GenAI semantic conventions to
spans. Mapping table is published and fixture-tested (`test_otlp_mapping.py`).

### 4.4b `POST /v1/jobs` and `GET /v1/jobs`

Background work, scoped to the caller's organisation. A job names its target in
`payload`; the target is resolved **inside the caller's org** before the job is
stored (`404` if it is not there — the same answer as any other unknown id, so a
foreign id is not a probe), and the worker re-checks the job's organisation
against the target's before writing.

```json
POST /v1/jobs  {"kind": "trace.reprice", "payload": {"traceId": "trc_…"}}
             → 202 {"id": "job_…", "kind": "trace.reprice", "status": "queued"}

GET  /v1/jobs
             → {"items": [{
                   "id": "job_…", "kind": "trace.reprice", "status": "succeeded",
                   "attempts": 1, "maxAttempts": 5,
                   "payload": {"traceId": "trc_…"},
                   "lastError": null, "createdAt": "…", "runAt": "…"
                 }]}
```

`payload` is echoed because a queue whose rows do not say what they acted on is
a black box with a status light: an operator could see `failed` and not know
which record. A job refused for tenancy reasons is failed **permanently** — a
retry cannot change an authorisation outcome.

### 4.5 `GET /v1/ingest/limits`

Returns effective batch limits and rate-limit state, so SDKs can self-tune
instead of discovering limits by being throttled.

---

## 5. Traces and spans

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/traces` | GET | `read` | Filters: `projectId`, `search`, `tag[]`, `status`, `from`, `to`, `release`, `sessionId`, `sort`, `limit`, `cursor` |
| `/v1/traces/{traceId}` | GET | `read` | Full trace with span tree, scores, model calls |
| `/v1/traces/{traceId}/spans` | GET | `read` | Spans only (lazy waterfall) |
| `/v1/traces/{traceId}/scores` | GET | `read` | |
| `/v1/traces/{traceId}/bookmark` | PUT/DELETE | `read` | Idempotent |
| `/v1/sessions/{sessionId}` | GET | `read` | Multi-turn view |

`GET /v1/traces/{id}` — the single most important read:

```json
{
  "id": "trc_01J…", "projectId": "prj_…", "name": "support-agent",
  "timestamp": "2026-12-27T09:00:00.000Z", "status": "ok",
  "durationMs": 1360, "totalTokens": 2050, "totalCostUsd": 0.000402,
  "release": "a41f9c2", "promptVersion": { "id": "pv_…", "version": 7 },
  "input": { … }, "output": "…",
  "spans": [{ "id": "spn_…", "parentId": null, "type": "llm",
              "startTime": "…", "endTime": "…", "durationMs": 1240,
              "status": "ok", "level": 0,
              "modelCall": { "model": "gpt-4o-mini", "provider": "openai",
                             "inputTokens": 1840, "outputTokens": 210,
                             "costUsd": 0.000402, "priceBookVersion": "2026-12-01" },
              "attributes": { … }, "error": null }],
  "scores": [{ "name": "groundedness", "value": 0.88, "source": "evaluator" }],
  "degraded": []
}
```

`degraded` is a contract, not a decoration: it lists fields that could not be
materialised (`["cost:unknown_model:gpt-5-preview"]`). The UI renders "unknown"
rather than hiding the row. A dashboard that looks complete but is missing a
number is the failure mode this field exists to prevent.

Performance budget: p95 ≤ 400 ms for ≤ 500 spans; a larger trace returns the
first 500 spans plus `"truncated": {"spans": 1200, "returned": 500}`.

---

## 6. Metrics

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/metrics/summary` | GET | `read` | `windowHours` (default 24): counts, error rate, cost, tokens, p50/p95, coverage |
| `/v1/metrics/timeseries` | GET | `read` | `metric`, `from`, `to`, `granularity=hour|day`, `groupBy` |
| `/v1/metrics/models` | GET | `read` | Per-model calls, cost, latency |
| `/v1/metrics/evaluators` | GET | `read` | Per-evaluator mean + sample count over a window |

```json
{ "projectId": "prj_…", "windowHours": 24,
  "traceCount": 12840, "spanCount": 41120, "errorTraceCount": 74, "errorRate": 0.0058,
  "totalCostUsd": 14.2213, "totalTokens": 8123340,
  "p50LatencyMs": 820, "p95LatencyMs": 2410,
  "coverage": { "cost": 0.997, "latency": 1.0, "scores": { "groundedness": 0.61 } } }
```

`coverage` is mandatory in the response because every aggregate is a ratio over a
denominator that may be incomplete. Showing a mean without its coverage is how
dashboards lie (PP-10).

---

## 7. Targets, connectors and probes (M19, v0.3.0)

A **target** is the system under test. Everything else in this document measures
something *about* a target, so the registry comes first. The full behaviour is
specified in PRODUCT_SPECIFICATION §8 M19; this section fixes the shapes.

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/targets` | GET / POST | `read` / `admin` | List / register |
| `/v1/targets/{id}` | GET / PATCH / DELETE | `read` / `admin` | PATCH that changes the connector or architecture creates a **new version** |
| `/v1/targets/{id}/versions` | GET | `read` | Immutable history; each run pins one |
| `/v1/targets/{id}/probe` | POST | `write` | One reachability + level observation; never creates a run |
| `/v1/targets/{id}/probes` | GET | `read` | Probe history with observed levels |

```json
POST /v1/targets
{ "name": "support-agent",
  "connector": { "kind": "http_json",
                 "url": "https://agent.internal/run",
                 "method": "POST",
                 "requestTemplate": { "input": "{{case.input}}", "session": "{{run.id}}" },
                 "responseMapping": { "output": "$.answer", "toolCalls": "$.tools" },
                 "auth": { "secretRef": "SUPPORT_AGENT_TOKEN", "header": "authorization",
                           "scheme": "Bearer" } },
  "declaredArchitecture": { "components": [ { "id": "planner", "kind": "llm" },
                                            { "id": "lookup",  "kind": "tool" } ],
                            "edges": [ { "from": "planner", "to": "lookup" } ] } }

HTTP/1.1 201 Created
{ "id": "tgt_01J…", "version": 1, "observedLevel": null,
  "lastProbe": null, "createdAt": "…" }
```

Three rules the contract enforces, because they are the product's honesty:

1. **`auth.secretRef` is an environment-variable name, never a secret.** The API
   never accepts, stores or returns a credential value; `422 secret_ref_invalid`
   if it is not `UPPER_SNAKE`. A named-but-unset variable fails the call with
   `auth_failed` and names the variable — it never sends an unauthenticated
   request.
2. **`observedLevel` is `null` until a probe or a run observes one.** A declared
   level (`declaredLevel`) is stored for documentation and **never** used to gate
   a metric.
3. **A probe failure is a `200`.** The probe *recorded* an observation
   (`{ok: false, kind: "transport_error"}`); returning `5xx` would conflate "the
   target is down" with "TraceLab is broken".

Connector kinds, in delivery order: `http_json` (v0.3.0), `openai_chat` (v0.4.0),
`python_callable` via the SDK (v0.4.0). A connector that receives a response
without the documented envelope produces a case error `contract_mismatch`, never
an exception.

---

## 8. Datasets

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/datasets` | GET / POST | `read` / `admin` | List / create |
| `/v1/datasets/{id}` | GET / PATCH / DELETE | `read` / `admin` | Delete = soft; blocked if a version is referenced |
| `/v1/datasets/{id}/versions` | GET / POST | `read` / `admin` | POST with `{items}` creates an immutable version |
| `/v1/datasets/{id}/versions/{version}` | GET | `read` | |
| `/v1/datasets/{id}/versions/{version}/diff` | GET | `read` | `?against=3` — added/removed/changed items by `item_key` |
| `/v1/datasets/{id}/versions/{version}/items` | GET / POST | `read` / `admin` | Paginated; POST imports a batch (JSONL in v0.3.0, CSV in v0.4.0) |
| `/v1/datasets/{id}/promote` | POST | `admin` | Turn traces (by filter) into a new version |

```json
POST /v1/datasets/ds_01H…/versions
{ "changelog": "add 12 refund cases", "items": [
    { "key": "refund-001", "split": "test",
      "input": { "question": "…" }, "expected": "…", "metadata": { "source": "prod" } } ] }

HTTP/1.1 201 Created
{ "version": 4, "contentHash": "sha256:9f2a…", "rowCount": 132, "createdAt": "…" }
```

Identical content ⇒ `200` with the **existing** version and `"deduplicated": true`.
Publishing a duplicate version is a wasted experiment budget.

---

## 9. Evaluators

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/evaluators` | GET / POST | `read` / `admin` | Built-ins are seeded per org and marked `"system": true` |
| `/v1/evaluators/{id}` | GET / PATCH | `read` / `admin` | PATCH only changes name/description |
| `/v1/evaluators/{id}/versions` | GET / POST | `read` / `admin` | New config ⇒ new immutable version |
| `/v1/evaluators/{id}/calibration` | GET | `read` | κ / accuracy vs the reference corpus, with sample size |

Config changes never mutate past scores: they create a version. `409
evaluator_version_immutable` on any attempt to edit one.

---

## 10. Evaluation runs

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/eval/runs` | GET / POST | `read` / `run:create` | POST starts a run; `Idempotency-Key` supported |
| `/v1/eval/runs/{id}` | GET | `read` | Status, progress, summary, gate |
| `/v1/eval/runs/{id}/results` | GET | `read` | Paginated, `?status=fail` |
| `/v1/eval/runs/{id}/cancel` | POST | `run:create` | Cooperative |
| `/v1/eval/runs/{id}/retry` | POST | `run:create` | Creates a **new** run linked by `retriedFromId` |
| `/v1/eval/runs/{id}/report` | GET | `read` | Gate report (`report_version: 1`) — the CLI renders this |
| `/v1/eval/runs/{a}/compare/{b}` | GET | `read` | Per-case diff between two runs |

```json
POST /v1/eval/runs
{ "projectId": "prj_…", "name": "nightly",
  "datasetVersionId": "dsv_…",
  "targetVersionId": "tgv_…",          // a version of a registered target (§7)
  "promptVersionId": "pv_…",           // optional: the prompt the target ran on
  "metrics": ["status_ok", "exact_match", "latency_budget", "tool_call_present"],
  "evaluatorIds": ["ev_exact", "ev_groundedness"],
  "baselineRunId": "run_…" }

HTTP/1.1 202 Accepted
{ "id": "run_01J…", "status": "queued", "caseCount": 132, "createdAt": "…" }
```

The run records the **catalog version** it used and the **observability level** it
observed (the weakest level of any case); a metric whose `requiresLevel` exceeds
it is returned with `value: null` and a reason, never `0` and never a pass.

Run states: `queued → running → completed | completed_with_errors | failed |
cancelled`. Until the worker lands, an inline run returns `completed` directly —
the state names are part of the contract from the start so a client does not have
to change when execution moves off the request path. `completed_with_errors` exists because a judge provider outage must
not invalidate the deterministic results already collected; the summary carries
per-evaluator coverage so the gap is visible.

---

## 11. Regression gate

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/gates/evaluate` | POST | `run:create` | Evaluate a run (or ad-hoc snapshot) against a baseline without storing |
| `/v1/baselines` | GET / POST | `read` / `admin` | Named baselines, immutable snapshot |
| `/v1/baselines/{id}` | GET / DELETE | `read` / `admin` | |
| `/v1/gates/{runId}` | GET | `gate:read` | Stored verdict for a run |

```json
POST /v1/gates/evaluate
{ "runId": "run_01J…", "baselineId": "bl_…",
  "thresholds": { "passRateDrop": 0.05, "maxLatencyP95Ms": 3000, "judgeKappa": 0.6 } }

HTTP/1.1 200 OK
{
  "verdict": "regression",
  "reportVersion": 1,
  "reasons": [
    { "code": "pass_rate_drop", "severity": "blocking",
      "metric": "passRate", "baseline": 0.91, "current": 0.78, "delta": -0.13,
      "tolerance": 0.05, "sampleSize": 132 },
    { "code": "evaluator_drift", "severity": "warning",
      "evaluator": "groundedness", "baseline": 0.88, "current": 0.81,
      "sampleSize": 61, "statistically_insufficient": true }
  ],
  "coverage": { "evaluators": ["groundedness","exact_match"], "cases": 132 },
  "exitCode": 1
}
```

`verdict` is three-valued: `pass` (exit 0), `regression` (exit 1), `inconclusive`
(exit 2). `inconclusive` carries `minimumSampleRequired` and is never silently
coerced to `pass` (ADR-0012).

---

## 12. Experiments

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/experiments` | GET / POST | `read` / `admin` | |
| `/v1/experiments/{id}` | GET / PATCH | `read` / `admin` | |
| `/v1/experiments/{id}/variants` | GET / POST | `read` / `admin` | One `isControl` per experiment (DB-enforced) |
| `/v1/experiments/{id}/variants/{label}/runs` | POST | `run:create` | Attach or start a run |
| `/v1/experiments/{id}/matrix` | GET | `read` | Variant × evaluator comparison grid |

---

## 13. Prompts and config versions

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/prompts` | GET / POST | `read` / `admin` | |
| `/v1/prompts/{id}/versions` | GET / POST | `read` / `admin` | Immutable |
| `/v1/prompts/{id}/versions/{v}` | GET | `read` | |
| `/v1/prompts/{id}/aliases/{alias}` | PUT | `admin` | Move `production` → a version |
| `/v1/prompts/{id}/render` | POST | `read` | Render with variables; returns `409 missing_variable` if incomplete |
| `/v1/configs` `/v1/configs/{name}/versions` | GET / POST | `read` / `admin` | Model/temperature/tools snapshots |

Rendering is a server endpoint so that "what exactly was sent to the model?" is
answerable identically in the UI, the CLI and a run.

---

## 14. Alerts, incidents, diagnoses

> **Alerts and incidents are post-1.0** (ADR-0029). The alert/incident endpoints
> below are designed and reserved; no release before 1.0 serves them.
> **Diagnoses shipped at v0.6.0**, run-scoped (the queued window-scoped design
> sketched here earlier is superseded by what shipped).

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/alerts` | GET / POST | `read` / `admin` | Rule CRUD |
| `/v1/alerts/{id}` | GET / PATCH / DELETE | `read` / `admin` | |
| `/v1/alerts/{id}/events` | GET | `read` | Fired/resolved/suppressed |
| `/v1/alerts/{id}/test` | POST | `admin` | Evaluate against current data; **no** notification sent |
| `/v1/incidents` | GET / POST | `read` / `admin` | |
| `/v1/incidents/{id}` | GET / PATCH | `read` / `admin` | Status transitions |
| `/v1/runs/{runId}/diagnosis` | GET | `read` | Every failed case diagnosed + cluster roll-up; stored snapshot or live-computed (`stored` flag) |
| `/v1/runs/{runId}/diagnosis` | POST | `read` | Snapshot deterministic diagnoses for the run |
| `/v1/runs/{runId}/cases/{caseId}/diagnosis` | GET | `read` | One case, including the honest `passing` verdict |
| `/v1/runs/{runId}/cases/{caseId}/diagnose` | POST | `read` | Model attribution for one case; optional `judge` config |
| `/v1/runs/{runId}/cases/{caseId}/replay` | POST | `read` | Re-execute one case as a new single-case run (202) |

```json
GET /v1/runs/evr_…/cases/rca_…/diagnosis
{ "caseId": "rca_…", "verdict": "diagnosed", "localisation": "internal",
  "level": "L2", "replyLevel": "L1", "stored": true,
  "findings": [{
    "kind": "tool_exception", "cluster": "execution", "confidence": "high",
    "source": "deterministic",
    "summary": "Tool 'lookup_order' raised inside its span. (RuntimeError: …)",
    "suspects": [{ "component": "order-agent", "role": "tool", "spanIds": ["…"] }],
    "evidence": [{ "type": "span", "id": "…" }],
    "suggestedCheck": "Reproduce the tool call with the recorded arguments directly." }],
  "modelFindings": [], "rejectedClaims": [],
  "attribution": { "status": "not_run", "reason": null, "provenance": null },
  "missingEvidence": [] }
```

Evidence is resolved at **write** time, not read time: a finding is stored
only when every reference resolves to a stored row of that case (a span of
its trace, one of its scores, or the case row itself). A model claim citing
a span id that was not shown to it is rejected whole and recorded under
`rejectedClaims` — so a `GET` never carries a dangling reference, and
`inconclusive` (with `missingEvidence` saying what was lacking) is a
first-class verdict rather than an error. See `docs/FAILURE_TAXONOMY.md` for
the kind vocabulary and `docs/RELEASE-0.6.0.md` for the stage contract.

---

## 15. Administration

| Endpoint | Method | Scope | Notes |
| --- | --- | --- | --- |
| `/v1/orgs` `/v1/orgs/{id}` | GET / POST / PATCH | `admin` | |
| `/v1/orgs/{id}/members` | GET / POST / PATCH / DELETE | `admin` | Role changes audited |
| `/v1/orgs/{id}/workspaces` | GET / POST | `admin` | |
| `/v1/projects` `/v1/projects/{id}` | GET / POST / PATCH / DELETE | `read` / `admin` | Create returns the seeded default environment |
| `/v1/projects/{id}/environments` | GET / POST | `read` / `admin` | |
| `/v1/keys` | GET / POST | `admin` | POST returns the secret **once** |
| `/v1/keys/{id}` | DELETE | `admin` | Revoke (soft) |
| `/v1/keys/{id}/rotate` | POST | `admin` | Creates a replacement, optionally schedules revoke |
| `/v1/audit` | GET | `admin` | Filters: `actor`, `action`, `resource`, `from`, `to` |
| `/v1/retention` | GET / PUT | `admin` | Per-resource policies |
| `/v1/deployments` | GET / POST | `read` / `deploy:write` | CI posts deployments here |
| `/v1/provider-configs` | GET / POST / PATCH / DELETE | `admin` | `secret_ref` only, never a value |

```json
POST /v1/keys
{ "name": "ci-gate", "projectId": "prj_…", "scopes": ["gate:read","run:create"],
  "expiresAt": "2027-03-01T00:00:00Z" }

HTTP/1.1 201 Created
{ "id": "key_…", "prefix": "tl_live_01JGF3",
  "secret": "tl_live_01JGF3ZK8Q9V2M4T6B8N0P1R2S.A7f…",   // shown once, never retrievable
  "scopes": ["gate:read","run:create"], "createdAt": "…" }
```

---

## 16. Operational endpoints

| Endpoint | Method | Auth | Purpose |
| --- | --- | --- | --- |
| `/healthz` | GET | none | Liveness: process up (no DB) |
| `/readyz` | GET | none | Readiness: DB reachable, migrations at head |
| `/version` | GET | none | Build sha, version, schema revision |
| `/metrics` | GET | optional bearer | Prometheus exposition (disabled by default) |
| `/v1/meta/capabilities` | GET | `read` | Semantic conventions, limits, price-book version, evaluator catalogue |

`/readyz` deliberately fails when the schema revision differs from the code's
expected head — a half-migrated API serving traffic produces wrong answers rather
than errors, which is worse.

---

## 17. Webhooks (outbound)

| Event | Payload summary |
| --- | --- |
| `alert.fired` / `alert.resolved` — **post-1.0** (ADR-0029) | rule, value, threshold, window, evidence refs |
| `run.completed` | run id, summary, verdict, gate report URL |
| `diagnosis.completed` | diagnosis id, verdict, top finding |
| `retention.completed` | project, rows deleted, window |

Deliveries are signed: `X-Tracelab-Signature: t=<unix>,v1=<hex hmac-sha256>` over
`<t>.<body>` with a per-endpoint secret, 5-minute tolerance, 3 retries with
exponential backoff, and a `webhook_deliver` job per attempt. Target URLs must be
public http(s); private ranges are rejected at save time (`SSRF`, SECURITY_MODEL §9).

---

## 18. Compatibility with the v0.1.0 TypeScript API

| Existing endpoint | New endpoint | Breaking change |
| --- | --- | --- |
| `POST /v1/ingest` | `POST /v1/ingest/traces` | Path change; response gains `rejected[]`/`dropped` |
| `GET /v1/traces` | same | Response is `{items,nextCursor}` (was an array) |
| `GET /v1/traces/:id` | same | Adds `degraded`, `promptVersion`, `modelCall` |
| `GET /v1/stats` | `GET /v1/metrics/summary` | Renamed; adds `coverage` |
| `POST /v1/scores` | same | `evaluatorId` → `evaluatorVersionId` |
| `POST/GET /v1/eval-runs` | `/v1/eval/runs` | Path and envelope change |

The TypeScript SDK and dashboard move together in the same release; the old API
stays published as a reference implementation until the Python port reaches
parity (ROADMAP §3). No third party depends on the v0.1 contract, so no
compatibility shim is built — recorded as ADR-0018.

---

## 19. Contract tooling

| Concern | Tool | Gate |
| --- | --- | --- |
| Schema generation | FastAPI → `openapi.json`, committed | CI diff fails on drift |
| TS client | `openapi-typescript` → `apps/web/lib/api-types.ts` | Regenerated in the same PR |
| Python client | `openapi-python-client` (optional, later) | — |
| Contract tests | `schemathesis` against integration stack | Property-based: no 5xx for valid shapes |
| Mock server | `prism` from `openapi.json` | Frontend work unblocked before backend |
| Docs | Scalar/Redoc page generated from the spec | Published with each release |

---

## 14. v0.3.0 endpoints (targets, credentials, connectors)

Implemented in `backend/src/tracelab_server/api/routes/{credentials,targets}.py`.
All require a bearer API key; all are project-scoped (the key's project) and
`projectId` may be passed to be *checked*, never to be switched.

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/credentials` | 201 | `{name, kind, value \| envVar}`; the value is write-only |
| `GET` | `/v1/credentials` | 200 | `{items: [{id, name, kind, envVar, fingerprint, …}]}` — no value, ever |
| `DELETE` | `/v1/credentials/{id}` | 200 | revokes; the row stays so old runs still resolve history |
| `POST` | `/v1/credentials/{id}/verify` | 200 | `{ok, reason, message}` — can this be resolved right now? never echoes the value |
| `GET` | `/v1/connectors` | 200 | what this server can call, for the wizard |
| `POST` | `/v1/targets` | 201 | validated by the connector; `X-Tracelab-Target-Version: 1` |
| `GET` | `/v1/targets` | 200 | `?projectId=` checked against the key |
| `GET` | `/v1/targets/{id}` | 200 | `?version=n` pins a read; returns `versions[]` with digests |
| `PATCH` | `/v1/targets/{id}` | 200 | new version when the callable shape changes; `newVersionCreated` says which |
| `POST` | `/v1/targets/{id}/probe` | 200 | `{input}`; a failed probe is 200 with `ok: false` |

### Error codes added in v0.3.0

| Code | Status | When |
| --- | --- | --- |
| `invalid_payload` | 400 | connector config invalid (path is `config.<field>`), unknown credential, bad env-var name |
| `not_found` | 404 | unknown target or credential *in your project* |
| `credential_key_unavailable` | 503 | `TRACELAB_SECRET_KEY` unset or malformed — refusing the write beats storing plaintext |
| `database_busy` | 503 | unchanged from v0.2.0; still `Retry-After: 1` |

A probe failure is **not** an HTTP error: `200 {ok: false, errorClass, message}`.
The classes are the connector vocabulary in `docs/CONNECTORS.md` §2, so a client
can distinguish "your key is wrong" (`auth_failed`) from "your target is down"
(`transport_error`) from "TraceLab refused that address" (`ssrf_blocked`).

## 15. v0.3.0 endpoints (datasets, runs, scoring)

Added with the evaluation spine. The v0.3.0 sections appear after §19 because they
were appended as the code landed; §10 describes the *intended* evaluation API, and
where the two differ, this section is what the build actually answers.

### Datasets and versions

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/datasets` | 201 | `{name, format: jsonl\|csv, content}`; parses, validates, creates v1 |
| `GET` | `/v1/datasets` | 200 | `{items: [{id, name, currentVersion, itemCount, digest, …}]}` |
| `GET` | `/v1/datasets/{id}` | 200 | the dataset plus its version list, newest last |
| `POST` | `/v1/datasets/{id}/versions` | 201 | `{format, content}`; `created: false` when the digest is unchanged |
| `GET` | `/v1/datasets/{id}/versions/{n}` | 200 | `?includeItems=true` adds `items[]` with `lineNo` |
| `GET` | `/v1/datasets/{id}/versions/{n}/export` | 200 | `?format=jsonl\|csv`; JSONL is `application/x-ndjson` |
| `DELETE` | `/v1/datasets/{id}/versions/{n}` | 200 | 409 `conflict` while a run pins it |

A rejected import answers `400 invalid_dataset_file` with `issues[]`, each carrying
`line`, `field` and `message`, capped at 50 with `truncated: true`. **Nothing is
written** — the whole file is refused, because a half-imported dataset is worse than
none. The canonical form is `json.dumps(sort_keys=True, separators=(",", ":"))`;
the digest is SHA-256 over it, which is what makes export → import a fixed point.

### Runs

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/v1/metrics` | 200 | the metric catalog: `id`, `version`, `kind`, `requiresLevel`, `requiresExpected`, `requiresModelKey`, `defaultThreshold`, `params` |
| `POST` | `/v1/runs` | 202 | `{datasetVersionId, targetVersionId, metrics[], metricParams?, judge?, concurrency?, retries?, costCapUsd?, confirmSideEffects?}` |
| `GET` | `/v1/runs` | 200 | newest first; `?status=`, `?targetId=`, `?limit=` |
| `GET` | `/v1/runs/{id}` | 200 | includes `coverage` (per metric: measured / passed / failed / unavailable + reasons + measured-only mean) |
| `POST` | `/v1/runs/{id}/cancel` | 200 | sets `cancelRequestedAt`; 403 if the run already finished |
| `GET` | `/v1/runs/{id}/cases` | 200 | self-contained: input, expected, output, tool calls, usage, latency, error class and every score |

`POST /v1/runs` returns **202 before any target call happens**: the run row and one
`run_cases` row per dataset item are committed first, then execution starts on a
thread. A client polls `GET /v1/runs/{id}` and watches `completedCases` climb, which
is why progress is a counter and not a spinner.

Refusals at creation, before anything runs:

| Code | Status | When |
| --- | --- | --- |
| `confirmation_required` | 400 | target environment is not `sandbox` and `confirmSideEffects` is not `true`; the body repeats the side-effect warning and names the environment |
| `judge_not_configured` | 400 | a `model_graded` metric was asked for and its key variable is unset; the message names the variable |
| `invalid_payload` | 400 | unknown metric (`issues[].path: "metrics"`), unknown dataset/target version in this project, empty dataset |

A `202` body carrying a `warning` means the run was confirmed and is still worth
reading twice: `confirmedSideEffects: true` is recorded on the run, so a report can
say which results came from a target with real consequences.

### Score shape

Every score row is one of two kinds and never both:

```json
{"metric": "tools.expected", "version": "1.0.0", "kind": "deterministic",
 "value": null, "passed": null, "threshold": 1.0,
 "reason": null,
 "unavailableReason": "this case has no expectedTools",
 "provenance": {}}
```

`value: null` **if and only if** `unavailableReason` is set (a database check
constraint enforces it). `0.0` means measured and failed. A model-graded row carries
`provenance: {provider, model, temperature, promptVersion, rubricHash, parsingRule}`,
plus `parseFailed` and `rawReply` when the reply did not match the rule.

### Dataset splits, duplicates, promote and lineage

Added with the release-blocker pass. Splits are assigned at import (or re-assigned
explicitly), promote rewrites failing production traces into a new dataset version,
and lineage answers "which runs used this version, and where did its items come from".

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/datasets/{id}/versions/{n}/splits` | 200 | `{seed?, weights: {dev?, test?, holdout?, train?}}`; assigns every item, returns `summary` |
| `GET` | `/v1/datasets/{id}/versions/{n}/splits` | 200 | `{seed, config, summary: {dev: n, …}, assigned: bool}` |
| `GET` | `/v1/datasets/{id}/versions/{n}/duplicates` | 200 | `{duplicateGroups: [{contentHash, lineNos[]}], duplicateCount, uniqueCount}` |
| `POST` | `/v1/datasets/{id}/promote` | 201 | `{datasetVersionId, traceIds[], name?}`; writes a new version, `report` says what moved |
| `GET` | `/v1/datasets/{id}/lineage` | 200 | per version: `runs[]` (id, status, createdAt) and `promotedItems` |

**Split names are a closed set**: `dev`, `test`, `holdout`, `train`. A name outside it
is `400 invalid_payload` with `issues[].path: "split"` — a typo must not silently
create a fifth split that no filter will ever match. Weights are positive floats
normalised to cumulative edges; an item's bucket is
`int(sha256(f"{seed}:{content_hash}")[:8], 16) / 0xFFFFFFFF`, so assignment depends on
the item's content and the seed, never on row order: re-importing the same file with
the same seed reproduces the same split, and a new seed reshuffles it deterministically.

**Import never drops duplicates silently.** `dataset_versions.report.duplicates` names
each repeated `contentHash` with the line numbers that share it, and every duplicate
stays in the version with its original `lineNo`. Removing copies is a caller decision,
not a side effect of parsing.

`POST /v1/runs` now takes an optional `split`: the engine selects only the items in
that split, and `400 invalid_payload` (`path: "split"`) is returned when the name is
unknown or when the version has no split assignment.

**Promote** reads the named traces from this project, turns each one's input into a
dataset item and its graded output into `expectedOutput`, and appends a new dataset
version tagged `promoted`. Each promoted item keeps `sourceTraceId` and the trace's
`lineNo`, so `GET /v1/datasets/{id}/lineage` can show the provenance chain without a
join table. An unknown or cross-project trace id is `400 invalid_payload` and
**nothing is written** — promotion is all-or-nothing for the same reason import is.

### Metric versions (re-publish guard)

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/metrics/versions` | 201 | `{metricIds?: string[]}`; pins the current spec of each catalog metric, returns `{versions: [{metric, version, created, alreadyPinned}]}` |
| `GET` | `/v1/metrics/versions` | 200 | the pinned set, newest first |

A row's `specHash` is SHA-256 over the metric's declaration plus
`inspect.getsource(spec.evaluate)` — the code that decides the score, not just its
name. Re-publishing an unchanged metric is idempotent (`created: false`,
`alreadyPinned: true`). Re-publishing the same `metricId@version` with different code
is **`409 evaluator_version_immutable`**, with `conflicts[]` naming `metric`,
`version`, `pinnedHash` and `currentHash`.

That refusal is the point: historical scores cite `metricId@version`, so changing what
a version computes would silently rewrite the meaning of every score already stored.
A changed metric has to ship as a new version. (v0.3.0 pins a single catalog version,
`1.0.0`; no test can currently be invalidated by an in-place edit, which is exactly
why the guard is enforced in the schema-backed store rather than by convention.)

## 16. v0.4.0 endpoints (tracing, spans, architecture)

Added with instrumented tracing (L1/L2). The ingestion door is described in
`docs/TRACING.md`; what follows is the shape of the API around it.

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/ingest/otlp/v1/traces` | 200 | OTLP/HTTP, `application/json` or `application/x-protobuf`, `Content-Encoding: gzip` accepted. Empty object on success; `partialSuccess` when spans were refused |
| `GET` | `/v1/runs/{id}/architecture` | 200 | declared vs observed; `?history=N` (default 10, max 50) bounds the earlier runs consulted |

`POST /v1/ingest/otlp/v1/traces` answers with OTLP's own vocabulary rather than
ours, because its client is an exporter: `200` with `{}` for full success,
`partialSuccess: {rejectedSpans, errorMessage}` when part of the batch could not be
read, `400` for a body that is not OTLP, `415` for a media type it does not accept.

### Case-level evidence

Every test request now carries a W3C `traceparent` plus `tracelab-run-id` and
`tracelab-case-id`. Those three headers are **reserved**: a target configuration
that tries to set them is refused at registration, because a target that rewrote
`traceparent` would silently stop its own spans from joining the case.

`GET /v1/runs/{id}/cases` reports the two levels separately rather than blending
them:

```json
{"level": "L2", "replyLevel": "L0", "traceId": "4bf92f35…", "spanCount": 3}
```

`level` is what a reader should use — spans are the strongest evidence there is.
`replyLevel` is what the HTTP reply itself revealed. A case at `L2`/`L0` is an
instrumented target that answers in prose; a case at `L0`/`L0` is a black box, and
the run's `level` is the weakest case's, so a run never claims more than its least
observable case.

`GET /v1/runs/{id}` recomputes that level on read (and returns an `evidence` block
with the span count), so spans delivered after the run finished still raise it.

### The architecture report

```json
{
  "runId": "evr_…", "targetId": "tgt_…", "targetVersion": 3,
  "declared": {"components": [{"id": "retriever", "kind": "retriever", "observed": true, "spanCount": 2}],
               "edges": [{"from": "router", "to": "retriever", "observed": true, "count": 2}]},
  "observed": {"components": [{"id": "router", "kind": "agent", "spanCount": 6, "inferred": false}],
               "edges": [{"from": "router", "to": "retriever", "count": 2}]},
  "gaps": {"missing": [], "neverExercised": [], "unexpected": [], "unobservedEdges": []},
  "summary": {"declaredComponents": 3, "observedComponents": 3, "missing": 0,
              "neverExercised": 0, "unexpected": 0, "complete": true}
}
```

The three findings are deliberately distinct. **missing** — declared, and not
observed in this run *or any earlier one*: the declaration may be fiction, or an
instrumentor is broken. **never exercised** — declared, observed in an earlier run
of the same target, absent here: the component exists and this run did not reach
it, which is a coverage hole rather than a lie. **unexpected** — observed, not
declared: the map is out of date. A declared edge that never fired is reported the
same way.

A target that declares nothing cannot be `complete`, however tidy its observed
graph looks: there is nothing to check it against, and calling that a match is the
opposite of the truth.

Each component row (declared and observed) also carries `unlocks` (v0.5.0): the
catalog metrics whose *evidence* a component of that kind produces — retrieval
metrics for a retriever, tool metrics for a tool/agent, `cost.budget` for an
llm/agent — derived from the kind-level evidence mapping in
`evaluation/metrics.py`. And in a run's coverage report, when a metric is
unavailable and its producing component was declared but unobserved in that run,
the unavailability reason names it (`declared component(s) retriever unobserved
in this run`), so "needs documents" becomes "the retriever produced none".

### Implementation invariants for ingest-shaped routes

Three rules, each bought with a production-shaped failure on SQLite (one write
lock for the whole file, so a held transaction is a held API):

1. **An `async def` route never runs blocking database work.** SQLAlchemy sync
   calls on the event loop freeze every other request in the process for as
   long as the call waits — one contended write stalled the entire API, and
   each queued request then failed on the same lock. Reading the body may stay
   async; storing goes to the threadpool (`run_in_threadpool`).
2. **An ingest door owns its transaction.** It must not borrow the
   request-scoped session: if the client disconnects mid-request (an exporter
   giving up is the normal case), that session can be torn down without the
   rollback that releases the write lock, and the lock then stays held for the
   session's lifetime — lost span batches, and `database_busy` 503s on unrelated
   reads. The door opens `session_scope()` itself and retries a busy lock a few
   times inside the request (`_store_with_retry` in `api/routes/ingest.py`;
   guarded by `tests/unit/test_ingest_transactions.py`).
3. **Never make a network call inside a write transaction.** A request-scoped
   session holds the write lock from its first write until commit, so a probe
   that called a target's URL mid-transaction blocked every other writer for
   the length of the call — and on a cancelled request, indefinitely. Commit
   before the network, reopen after.

Corollary for reads: on a single SQLite file a read should not request the
write lock at all, which is why sessions open with `BEGIN IMMEDIATE` only on
the write path (`SQLITE_BUSY_TIMEOUT_MS` and the slow-transaction log in
`db/session.py` make the remaining waits visible rather than mysterious).

## 20. v0.7.0 endpoints (baselines, run comparison, prompt/config registry)

The regression gate's surface. Everything is project-scoped under the
caller's API key, like the rest of the v0.3.0+ API. The gate CLI
(`tracelab gate`, exit codes 0/1/2/3, JSON/HTML reports) is documented
in `docs/GATE.md`; the benchmark that proves localisation lives in
`tools/benchmark/` with frozen results in `docs/benchmarks/`.

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/v1/baselines` | 201 | Promote a run: `{name, runId}`. `409` on duplicate name in the project, `404` on unknown run |
| `GET` | `/v1/baselines?{name}` | 200 | List; `?name=` is the gate's by-name resolution path |
| `GET` | `/v1/baselines/{id}` | 200 | |
| `DELETE` | `/v1/baselines/{id}` | 204 | Unpromote; the run itself is untouched |
| `GET` | `/v1/runs/{id}/comparison?baseline={runId}` | 200 | Metric deltas, case transitions, architecture diff, cross-run localisation (below). `404` on unknown runs |
| `POST` | `/v1/prompts` | 201 | Register a prompt name `{name, description?}`; `409` on duplicate name per project |
| `GET` | `/v1/prompts` · `/v1/prompts/{id}` | 200 | |
| `DELETE` | `/v1/prompts/{id}` | 204 | Cascades versions and aliases |
| `POST` | `/v1/prompts/{id}/versions` | 201 | Append an immutable body `{body, params?}`; numbers increase monotonically per prompt |
| `GET` | `/v1/prompts/{id}/versions` · `.../versions/{v}` | 200 | `404` on unknown version number |
| `PUT` | `/v1/prompts/{id}/aliases/{alias}` | 200 | Move the alias to `{version}` (the promotion act) |
| `GET` | `/v1/prompts/{id}/aliases/{alias}` | 200 | Resolve: the pinned version's wire shape plus the alias name |
| `POST` | `/v1/configs` | 201 | Append a payload version `{kind, name, payload}` (judge, gate, run knobs) |
| `GET` | `/v1/configs?{kind,name}` · `/v1/configs/{id}` | 200 | |
| `GET` | `/v1/configs/latest?kind=&name=` | 200 | Highest version of a `(kind, name)` stream; registered before `/{id}` so `latest` is never an id |

### The comparison document

`GET /v1/runs/{candidate}/comparison?baseline={run}` is computed live
from stored rows — a view, never a stored artefact — and is what
`docs/GATE.md`'s verdicts consume:

- **`metrics[]`** — per-metric baseline/candidate means, measured,
  passed and failed counts, `delta`, `higherIsBetter` (from the metric
  registry; every registered metric is normalised higher-is-better
  today) and a `direction` (`regression|improvement|unchanged|unavailable`).
- **`transitions`** — per dataset item, by outcome on both sides:
  `newlyFailing`, `fixed`, `stillFailing`, `stillPassing`, `other`,
  with counts and the candidate's failed metrics per case; items only
  on one side are listed separately (`addedItems`/`removedItems`).
- **`architecture`** — added/removed components and edges between the
  two runs' *observed* graphs, plus per-component span-count deltas.
- **`findings[]`** — cross-run localisation. A metric failing on ≥80%
  of measured candidate cases (≥2) against a baseline failing ≤20% is
  **systematic** → component `target`; newly failing cases no
  systematic metric explains are **case-specific** → component
  `dataset_item`. Different scopes, different components, different
  wording, by design.

### Baselines are pointers, not snapshots

The planned endpoint table above imagined frozen snapshots; as built
(migration `0011`), a baseline is a per-project unique *name pointing
at an immutable run row*. The run cannot change under the name (runs
are append-only results), so the pointer is as stable as a snapshot —
and `--baseline` accepts the name or the run id directly. The gate's
`--min-measured`/`--max-drop` thresholds live in the CLI, not stored
on the baseline.

### Registry: what shipped vs what was planned

As built (migration `0012`, roadmap M10): prompts are names, bodies
are immutable version rows, aliases are movable pointers, and
`(kind, name)` config streams version payloads. Consumers (judge,
gate) interpret bodies and payloads; the registry only guarantees the
bookkeeping. `POST /v1/prompts/{id}/render` shipped in v0.8.1 (#38) as a
read-class endpoint: it pins a version directly, via alias, or latest,
substitutes `{{variables}}` (dotted paths allowed), and returns
`409 missing_variable` naming every unsupplied placeholder. Still
deferred: content-hash dedup on versions (monotonic numbering instead).
System
prompts shipped in code (judge rubrics, diagnosis attribution) keep
their code-level version constants — provenance on scores already
records them; the registry mirrors operator prompts under change
control.

## 21. v0.8.0 endpoints (identity, audit, retention, multi-turn, adversarial)

As built (migrations `0014`–`0016`, ADR-0031/0032). Authentication runs
before validation; the role matrix (`api/rbac.py`) then refuses under-role
requests with 403 before any handler code. Reads need any authenticated
role; mutations default to annotator unless listed.

- **Auth/members/keys:** `POST /v1/auth/login` (public; email+password →
  session token, resolved to the org's first project or `projectSlug`),
  `POST /v1/auth/logout`, `GET /v1/auth/me`; `POST/GET /v1/members`,
  `PATCH/DELETE /v1/members/{member_id}` (admin);
  `POST/GET /v1/api-keys`, `POST /v1/api-keys/{key_id}/rotate`,
  `DELETE /v1/api-keys/{key_id}` (admin). Key plaintext is returned once;
  only SHA-256 hashes and prefixes are stored. HTTP-minted keys default
  to viewer.
- **Audit:** `GET /v1/audit` (admin), `GET /v1/audit/export?format=jsonl|csv`
  (admin, capped). One event per successful mutation, written in the
  handler's transaction; login records its own event.
- **Retention:** `GET/PUT /v1/retention/policy` (PUT admin),
  `POST /v1/retention/dry-run` (annotator; counts per table, deletes
  nothing), `POST /v1/retention/apply` (admin; children-first delete,
  itself audited). Null window = keep forever; in a dry run an explicit
  null pair means "no window this pass", not "stored policy".
- **Multi-turn runs:** run creation accepts `userSimulator`
  (`{strategy: scripted|llm, maxTurns?, stopPhrases?}`; LLM requires a
  configured judge), validated and stored on the run. Conversation-shaped
  inputs (`messages`, `userTurns`, `sessionId`, `userGoal`) are validated
  per line at creation (400 naming the line). Case wire gains `sessionId`,
  `turns` transcript; scores gain `turnIndex` (null = conversation-level).
- **MCP connector kind** (`mcp`): config `{url, tool?, arguments?,
  headers?, auth?, protocolVersion?}` — Streamable HTTP `tools/call`;
  `input.tool` overrides `config.tool` per case.
- **Adversarial:** `GET /v1/adversarial/packs`,
  `POST /v1/adversarial/packs/{pack}/materialize` (annotator; creates or
  appends dataset `adversarial:{pack}`, idempotent on content digest),
  `POST /v1/targets/{target_id}/authorize-adversarial` (admin,
  `confirm=true` required). Runs containing `adversarial`-tagged cases
  against unauthorised targets are refused 403 in run creation, before
  any target call.
