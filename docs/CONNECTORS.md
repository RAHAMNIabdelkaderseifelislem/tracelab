# Connector contract (v0.3.0)

A **target** is something TraceLab calls: an agent, a chain, a tool-using
assistant, a whole HTTP service. A **connector** is the documented way to call
it. This document is the contract — the thing a target's author implements — and
it is enforced by `backend/src/tracelab_server/connectors/`, which validates a
target's configuration when it is registered rather than when a run is already
underway.

Three connectors ship in v0.3.0:

| Kind | What it speaks | Typical use |
| --- | --- | --- |
| `http_json` | any HTTP endpoint; request template + JSONPath response mapping | your own service, a framework's `/run` route |
| `openai_chat` | `POST {base}/chat/completions` | OpenAI, Azure, vLLM, Ollama, LM Studio, gateways |
| `sse_stream` | `text/event-stream` | streaming chat gateways, agent frameworks with `stream=True` |

## 1. The response envelope

Whatever the transport, a connector produces the same fields. Everything except
`output` is optional — and what is **absent** is what sets the observability
level, so "the target didn't tell me" and "the target told me nothing" are never
confused.

| Field | Meaning | Absent means |
| --- | --- | --- |
| `output` | the answer (string, object or list) | a `contract_mismatch` — every connector must map one |
| `outputText` | a text projection, for text metrics | derived from `output` |
| `toolCalls` | `[{"name": …, "arguments": …}]` | the target revealed no tool activity (L0 for that metric) |
| `usage` | `{"input": n, "output": n}` | token metrics are unavailable, with that reason |
| `costUsd` | cost as reported by the target | cost metrics are unavailable |
| `steps` | number of steps the target took | step-count metrics are unavailable |
| `spans` | span-like objects | the run cannot claim L2 |

**Observability level** is computed from what a reply revealed, never from what a
target's README declares:

- `L0` — HTTP status, latency and the mapped output only.
- `L1` — the reply revealed metadata: tool calls, usage, cost or steps.
- `L2` — spans were observed for the case's trace: either revealed inline
  (the `spans` field above) or delivered separately by an instrumented target
  continuing the `traceparent` TraceLab sent (§8). Spans are the strongest
  evidence there is, so they lift the case to L2 whatever the reply revealed;
  the reply's own level is still reported separately as `replyLevel`.

A run's level is the **weakest** level across its cases. One L0 case makes the
whole run L0, because a metric that only some cases could feed must not be
reported as if it covered them all. Levels are recomputed on read, so spans
delivered after the run finished still raise them.

## 2. Failure classes

A connector never raises through to the run engine: every failure is a
`ConnectorError` with one of these classes, stored on the case as `errorClass`
plus a message, and the run continues.

| Class | Cause | Counts as a quality signal? |
| --- | --- | --- |
| `transport_error` | connection refused, DNS failure, TLS failure | no |
| `timeout` | no answer inside the target's timeout | no |
| `auth_failed` | 401 / 403 | no — it is a configuration fault |
| `rate_limited` | 429 | no |
| `server_error` | 5xx | no |
| `client_error` | other 4xx | no |
| `invalid_json` | a body that is not JSON, with a redacted preview kept | no |
| `empty_response` | empty body, or a stream with no text and no envelope | no |
| `contract_mismatch` | a mapped field is absent, or a redirect where none is allowed | no |
| `ssrf_blocked` | the guard refused an address, a redirect or a scheme | no |
| `credential_unresolved` | the credential could not be decrypted, or its variable is unset | no |

The distinction is the point: a report that says "12 cases failed" is noise,
while "12 cases: `auth_failed`" is an instruction to fix the key.

## 3. `http_json`

```json
{
  "url": "https://agent.example.com/run",
  "method": "POST",
  "headers": {"x-tenant": "acme"},
  "body": {"query": "{{input}}", "meta": {"tag": "{{input.tag}}"}},
  "auth": {"type": "bearer"},
  "response": {
    "outputPath": "$.output",
    "textPath": "$.output.text",
    "toolCallsPath": "$.toolCalls",
    "usagePath": "$.usage",
    "costPath": "$.costUsd",
    "stepsPath": "$.steps",
    "spansPath": "$.spans",
    "contextPath": "$.retrieved"
  }
}
```

- `url`, `method`, `headers`, `body` and every response path are templated with
  `{{input}}`; `{{input.field.sub}}` reads into the case input. A path that does
  not exist in the input is a `contract_mismatch` naming the path, not a silently
  empty string.
- The template substitutes *values*, not text: `{"query": "{{input}}"}` sends the
  input's own JSON type. Interpolation inside a longer string JSON-encodes
  non-strings, so a nested object never becomes Python `repr`.
- `Host`, `content-length` and `transfer-encoding` may not be set by a template —
  `Host` belongs to the pinned connection (see §6).
- `contextPath` (optional) names the documents the agent retrieved for this case.
  Whatever it resolves to is stored on the case as `context` and is what the
  retrieval metrics score: `retrieval.context_precision` and
  `retrieval.context_recall` compare it against the item's `expectedContext`.
  Omit it and those metrics report **unavailable with a reason** naming
  `contextPath`; they do not quietly score 0.0, because a target that cannot show
  its context has not been measured for retrieval quality — it has been measured
  for nothing.
- Unknown keys anywhere in the config are a **400 at registration**, not a
  surprise on case 12.

## 4. `openai_chat`

```json
{
  "url": "https://api.openai.com/v1",
  "path": "/chat/completions",
  "model": "gpt-4o-mini",
  "messages": [
    {"role": "system", "content": "You are terse."},
    {"role": "user", "content": "{{input}}"}
  ],
  "params": {"temperature": 0.0, "max_tokens": 256},
  "auth": {"type": "bearer"}
}
```

Reads `$.choices[0].message.content`, `tool_calls` and `$.usage` by default.
`params` may carry any provider parameters (`top_p`, `seed`, `response_format`)
except `model`, `messages` and `stream`, which the connector owns.

Azure OpenAI needs `auth: {"type": "header", "header": "api-key", "prefix": ""}`.

## 5. `sse_stream`

```json
{
  "url": "https://gateway.example.com/v1/stream",
  "method": "POST",
  "body": {"prompt": "{{input}}"},
  "textPath": "$.delta.text",
  "doneMarker": "[DONE]",
  "response": {"usagePath": "$.usage"}
}
```

- `textPath` is applied to each event and the results are concatenated;
  `outputPath` names a final envelope and wins over the concatenation.
- Usage, cost, tool calls, steps and spans are read from the **last** event that
  carries them, which is where gateways put them.
- A stream that produces no text and no envelope is `empty_response` — silence is
  a failure to answer, and scoring it as a valid empty answer would be a lie
  about the target.
- Redirects are refused for a stream (the guard validates the target first, so the
  error names the reason) because re-pinning mid-stream is not something this
  connector will do silently.

## 6. Outbound request safety

Every call is subject to the SSRF guard in `core/ssrf.py`; `SECURITY_MODEL.md` §14
is the normative description. In brief:

- only `http`/`https`; no `user:pass@` in a URL;
- every resolved address is classified, and **one** private/loopback/link-local
  answer refuses the host;
- the connection is pinned to the address that was validated, with the operator's
  hostname in `Host` and in TLS SNI, so a second DNS answer cannot move it;
- redirects are re-validated hop by hop, maximum three;
- `TRACELAB_ALLOW_PRIVATE_TARGETS` and `TRACELAB_TARGET_ALLOWLIST` are the only
  ways to reach a private address, they are for local development, and link-local
  (where instance metadata lives) stays refused even then.

## 7. Writing your own connector

Implement `Connector` (`connectors/base.py`):

```python
class MyConnector(Connector):
    kind = "my_transport"

    def validate_config(self, config: dict[str, Any]) -> None:
        ...  # raise ConfigError(field, message) — runs at registration

    def call(self, config, request: ConnectorRequest) -> ConnectorResult:
        ...  # raise ConnectorError(error_class, message) — never anything else
```

Add it to `_CONNECTORS` in `connectors/__init__.py` and the wizard, the
validation and `/v1/connectors` all pick it up. The rule that keeps the contract
honest: `validate_config` must be able to refuse **everything** that `call` would
fail on, so a misconfigured target costs a 400 and not a wasted run.


## 8. Tracing headers (v0.4.0)

Every test request carries W3C `traceparent` (one trace id per case, reused
across attempts) plus `tracelab-run-id` and `tracelab-case-id`. All three are
**reserved**: a connector (or a target's configured headers) that tries to set
them is refused at registration, because rewriting `traceparent` would silently
detach the target's spans from the case.

An instrumented target continues that `traceparent` and emits spans to either
ingestion door — `POST /v1/ingest` (SDK shape) or
`POST /v1/ingest/otlp/v1/traces` (OTLP/HTTP, JSON or protobuf). Spans whose
trace id matches the case join it; each span should name its component with
`tracelab.component.id` so the architecture report can compare the observed
graph against the target's declared components. The full contract — levels,
attribute mapping, redaction, gap findings — is `docs/TRACING.md`.
