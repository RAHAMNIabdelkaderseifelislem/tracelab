# Alert rules and webhooks

Alert rules watch a project quantity over a trailing window and POST a
signed JSON payload to your webhook when the quantity crosses a
comparator + threshold pair (#7). Rules are created from **Settings →
Alerts** or the API (`POST /v1/alerts/rules`, admin role).

## Metric kinds

| `metricKind` | Quantity | Notes |
| --- | --- | --- |
| `error_rate` | failed ÷ (succeeded + failed) runs created in the window | No terminal runs → no measurement → no page |
| `p95_latency` | 95th percentile of span durations (ms) starting in the window | Nearest-rank percentile |
| `spend` | Sum of run `total_cost_usd` created in the window | USD |
| `score_avg` | Mean of conversation-level scores for `metricName` | Requires `metricName` |

Windows are aligned to the epoch (`windowMinutes` buckets), so every
evaluation inside the same bucket shares one delivery slot: evaluating
twice in a window pages **at most once**. The run engine evaluates rules
whenever a run finishes; `POST /v1/alerts/evaluate` runs a pass on
demand. A window with no measurement never fires — absence of data is
not silently a zero.

## Delivery

- `POST` with the JSON body, `Content-Type: application/json`
- `X-Tracelab-Signature: sha256=<hex HMAC-SHA256(secret, body)>`
- `X-Tracelab-Delivery-Id: ald_…` — stable across retries of this delivery
- `X-Tracelab-Event: alert.fired` (`alert.test` payloads carry
  `"type": "tracelab.alert.test"`)

Retries are bounded: up to 3 attempts with short backoff. Every outcome
(delivered/failed, attempts, last HTTP status) is recorded and visible
under **Settings → Alerts → Recent deliveries** or
`GET /v1/alerts/deliveries`.

Payload:

```json
{
  "type": "tracelab.alert.fired",
  "deliveryId": "ald_…",
  "projectId": "prj_…",
  "rule": {
    "id": "alr_…",
    "name": "error-rate-high",
    "metricKind": "error_rate",
    "metricName": null,
    "comparator": "gt",
    "threshold": 0.25,
    "windowMinutes": 60
  },
  "value": 0.5,
  "threshold": 0.25,
  "window": { "start": "…", "end": "…" },
  "firedAt": "…"
}
```

## Verifying signatures

The signing secret is shown **once**, in the create-rule response (or
when you rotate it via `PUT /v1/alerts/rules/{id}` with a new
`signingSecret`). It is sealed at rest server-side; there is no read
endpoint for it. Store it like any webhook secret.

Runnable verifier (Python, stdlib only):

```python
import hashlib
import hmac

def verify(secret: str, body: bytes, signature_header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)

# In your handler: read the raw body bytes (do not re-serialize parsed
# JSON — the signature covers the exact bytes TraceLab sent), then:
assert verify(SECRET, raw_body, request.headers["X-Tracelab-Signature"])
```

Always compare with a constant-time comparator, and reject deliveries
whose `X-Tracelab-Delivery-Id` you have already processed if your
handler is not naturally idempotent — retries reuse the same delivery
id, so dedupe on it.

## Test-fire

`POST /v1/alerts/rules/{id}/test` sends a labelled sample immediately,
with the quantity's current value (or `null` when unmeasured). Test
deliveries never consume the window's alert slot.

## URL policy

Webhook URLs pass the same SSRF guard as connector targets
(`TRACELAB_ALLOW_PRIVATE_TARGETS`, `TRACELAB_TARGET_ALLOWLIST`) both
when the rule is saved and again at delivery time. Delivery is pinned:
the POST dials exactly the addresses the guard validated (with the
configured name in `Host`/`SNI`) and never re-resolves the hostname, so
a rebinding resolver cannot steer a delivery to an address that was
never checked. Redirects are not followed. Localhost receivers
require the private-targets allowance, as with targets.
