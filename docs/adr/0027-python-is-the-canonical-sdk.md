# ADR-0027 — Python is the canonical SDK; TypeScript mirrors it

**Status:** Accepted · **Date:** 2026-12-27
**Resolves:** ARCHITECTURE_REVIEW C3 / D-03 · **Amends:** PRODUCT_SPECIFICATION M01 and §9.4
**Relates to:** ADR-0001 (Python backend supersedes the TypeScript prototype)

## Context

Spec M01 defines the Python SDK as the thing that must be *"byte-compatible with
the TypeScript SDK"* — TypeScript is the reference, Python the port. That was
written for a product whose only implementation was TypeScript.

The mandated stack reverses the roles: Python/FastAPI is the backend, Python is
where LLM and agent code lives, and the evaluators, schemas and wire format will
be authored once, in Python. Keeping "Python matches TypeScript" makes the
canonical semantics live in the implementation that is being retired, and means
every wire change is designed in TS and re-proven in Python.

## Decision

**Python is canonical.** Concretely:

1. The wire schema, redaction rules, id format, capture levels and error
   taxonomy are defined in how the Python SDK behaves.
2. The TypeScript SDK is a **first-class client that mirrors Python**: it is
   supported, tested, published, and compared against Python by a shared golden
   corpus. Where they disagree, Python is right and TS gets a bug.
3. Parity is proven by a **shared fixture corpus** in `fixtures/parity/` —
   scenario scripts plus expected canonical JSON — executed by both SDKs in CI.
   A parity failure blocks the release (v0.4.0 exit criterion).
4. Spec M01's acceptance criteria are amended in that direction: the parity
   requirement stays `M`, only its arrow turns.
5. The v0.1.0 TypeScript SDK keeps working under its published version; it is the
   oracle for behaviour that Python must not regress, not the specification.

## Consequences

**Good**

- One implementation owns the semantics, so there is one place to change a wire
  field and one test corpus to update.
- Python-first matches where agent code actually is, so the SDK's ergonomics are
  designed against real usage before being mirrored.
- The TypeScript SDK is not deprecated: mirroring by fixture is a supported,
  tested relationship.

**Bad, and accepted**

- The TypeScript SDK now needs a change twice: accepted in Python, then ported.
- A Python-only release can leave TS behind between releases; the parity CI job
  makes the lag visible rather than silent.
- Two SDKs remain to maintain. This is the price of supporting both ecosystems;
  the fixture corpus keeps the cost bounded.

**Revisit trigger**

If the TypeScript SDK's user base disappears, retire it with a deprecation
notice — do not silently let parity rot.

## Alternatives considered

- **TypeScript canonical (spec as written).** Rejected: it pins product semantics
  to the implementation being retired.
- **Both auto-generated from a shared IDL.** Rejected for v1: a schema IDL adds a
  build step and a third language of truth before the semantics are stable.
- **Drop the TypeScript SDK.** Rejected: it is the front door for Node users and
  is already published.
