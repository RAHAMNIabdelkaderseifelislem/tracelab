# ADR-0021: No ML-based PII detection in v1

**Status:** Accepted - **Date:** 2026-12-27

## Context

Telemetry contains sensitive text. ML-based PII classifiers (Presidio and similar)
promise better recall than regex for names, addresses and free-form identifiers.
They are also non-deterministic, model-dependent, language-biased and impossible
to test to a zero-miss bar.

## Decision

Redaction is **deterministic and corpus-tested**: pattern and key-name based, with
Luhn validation for card numbers to avoid mangling order ids. An optional stricter
mode adds entity-shaped masking for emails, phone numbers and national ids. No ML
classifier ships in v1.

## Consequences

**Positive**
- Redaction is reproducible and auditable: the same input always yields the same
  output, which is required for replay (PP-4) and for score comparability.
- The corpus test can assert **zero misses on a committed fixture set**, a promise
  an ML classifier cannot make.
- No model download, no runtime dependency, works air-gapped.

**Negative**
- Free-form PII (a name in prose, a street address) is **not** detected. This is a
  real limitation and must be documented prominently rather than glossed over.
- False positives on identifier-shaped strings will occasionally redact something
  useful.
- Users needing stronger guarantees must combine `metadata` capture level with
  their own scrubbing.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Ship Presidio alongside regex | Non-deterministic, heavy, and creates a false sense of coverage |
| Optional ML plugin in v1 | The plugin sandbox does not exist yet; the security surface is large |
| No redaction, document only | Contradicts PP-7 (security and privacy by design) |

## Revisit trigger

Post-1.0, offer an **optional** classifier plugin behind a capability flag, with
the deterministic path remaining the default and the documented baseline.
