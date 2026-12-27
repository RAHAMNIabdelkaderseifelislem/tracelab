# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| 0.x     | Yes       |
| 1.x     | Yes       |

## Reporting a vulnerability

Please **do not** open a public issue for security problems.

Use GitHub's private vulnerability reporting:
<https://github.com/RAHAMNIabdelkaderseifelislem/tracelab/security/advisories/new>

Include the affected version, reproduction steps and impact. We aim to
acknowledge within 72 hours and ship a fix within 30 days for critical issues.

## Handling of secrets

TraceLab never requires provider keys to be stored on the server for
observation — SDKs run inside your process and ship redacted telemetry.

When self-hosting:

- All write endpoints require `TRACELAB_API_KEY`.
- Attributes whose keys match the built-in secret patterns are redacted
  client-side before transmission.
- Never commit `.env` files; only `.env.example` is tracked.
- Rotate the API key immediately if it is ever exposed.
