# API reference

> **Which API this documents.** The endpoints below are the **v0.1.0
> TypeScript** API (`apps/api`). The v0.2.0 Python backend has its own
> contract in `backend/` — generated OpenAPI at `/docs` and `/openapi.json`
> when it runs, described in `../API_DESIGN.md`. Both exist until v0.3.0;
> there is no compatibility shim between them (ADR-0018).

Base URL: `http://localhost:8787` in development.

All `/v1/*` write endpoints require a bearer token when `TRACELAB_API_KEY` is
set on the server:

```
Authorization: Bearer $TRACELAB_API_KEY
```

Keys are compared in constant time. If the server is started without a key it
logs a warning and runs in open development mode — never expose that to a
network.

Every write endpoint returns `202` with an `accepted` count. Invalid payloads
return `400` with field-level issues:

```json
{
  "error": "invalid_payload",
  "issues": [{ "path": "traces.0.timestamp", "message": "Expected an ISO-8601 date-time string" }]
}
```

## `GET /health`

No auth. Returns service status, version, store kind and whether auth is
required. Suitable for container healthchecks.

## `POST /v1/ingest`

Accepts up to 200 traces per request, each with up to 500 spans.

```json
{
  "traces": [
    {
      "id": "trc_01h...",
      "projectId": "production",
      "name": "support-agent",
      "timestamp": "2026-02-14T09:00:00.000Z",
      "tags": ["prod"],
      "input": { "question": "…" },
      "output": "…",
      "spans": [
        {
          "id": "spn_01h...",
          "traceId": "trc_01h...",
          "parentId": null,
          "name": "draft-answer",
          "type": "llm",
          "startTime": "2026-02-14T09:00:00.000Z",
          "endTime": "2026-02-14T09:00:01.240Z",
          "status": "ok",
          "model": "gpt-4o-mini",
          "usage": { "input": 1840, "output": 210, "total": 2050 },
          "costUsd": 0.000402
        }
      ]
    }
  ]
}
```

Ingest is idempotent by id: re-sending a trace merges spans rather than
duplicating them, so retries are safe.

## `POST /v1/scores`

Up to 500 scores per request.

```json
{
  "projectId": "production",
  "scores": [
    { "traceId": "trc_01h...", "name": "groundedness", "value": 0.88, "source": "evaluator" },
    { "traceId": "trc_01h...", "spanId": "spn_01h...", "name": "passed", "value": true }
  ]
}
```

`value` accepts a number or boolean; out-of-range numbers are clamped to
`0..1`. Booleans are stored as `1`/`0` with `dataType: "boolean"`.

## `GET /v1/traces`

| Query | Type | Notes |
| --- | --- | --- |
| `projectId` | string | Default `default` |
| `search` | string | Case-insensitive match on name or id |
| `status` | `ok` \| `error` | `error` = any span failed |
| `tags` | csv | All tags must match |
| `from`, `to` | ISO date | Timestamp bounds |
| `limit` | number | Default 50, max 200 |
| `cursor` | string | Opaque cursor from `nextCursor` |

```json
{
  "items": [
    {
      "id": "trc_01h...", "name": "support-agent", "timestamp": "2026-02-14T09:00:00.000Z",
      "spanCount": 5, "durationMs": 2280, "totalCostUsd": 0.000891, "totalTokens": 2050,
      "status": "ok", "models": ["gpt-4o-mini"], "tags": ["prod"],
      "sessionId": "sess_9f2a", "userId": "user_1042", "projectId": "production"
    }
  ],
  "nextCursor": "MjAyNi0wMi0xNFQwOTowMDowMC4wMDBafHRyY18wMWg"
}
```

## `GET /v1/traces/:id`

Returns `{ trace, scores }`, or `404` when the trace does not exist **in that
project** — traces are never readable across projects.

## `GET /v1/traces/:id/scores`

Returns `{ items: Score[] }` for one trace.

## `GET /v1/stats`

| Query | Type | Notes |
| --- | --- | --- |
| `projectId` | string | Default `default` |
| `windowHours` | number | Default 24 |

Returns trace/span counts, error rate, total cost and tokens, p50/p95 latency,
per-model usage and per-metric score averages.

## `POST /v1/eval-runs`

Stores a completed run (the payload produced by `runEval()`). Validated against
the same zod schema the runner uses.

## `GET /v1/eval-runs`

Returns `{ items: [{ id, name, status, startedAt, finishedAt, summary }] }`,
newest first (`limit`, default 20).

## `GET /v1/eval-runs/:id`

Returns the full run including every case result, or `404`.

## Errors

| Status | Meaning |
| --- | --- |
| `400` | Payload failed schema validation; see `issues` |
| `401` | Missing or invalid API key |
| `404` | Unknown route or resource |
| `500` | Unexpected server error (message is generic on purpose) |

## CORS

Allowed origin is set with `TRACELAB_CORS_ORIGIN` (default `*`). Preflight
`OPTIONS` requests are answered with `204`.