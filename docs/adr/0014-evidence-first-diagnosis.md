# ADR-0014: Evidence references are schema-first; AI narration is gated

**Status:** Accepted - **Date:** 2026-12-27

## Context

The product's differentiator is diagnosis you can verify (PP-5). LLMs are fluent
and can produce plausible causes for any symptom, which is precisely the failure
mode the observability industry already suffers from: confident explanations with
no grounding.

## Decision

Diagnosis is a **deterministic analyzer pipeline**. Each finding carries a
confidence, a sample size and a list of typed `EvidenceRef`s
(`{kind, id, field}`) stored in `diagnosis_evidence` with a foreign-key-like
discipline. Evidence is resolved at read time; unresolvable evidence degrades the
finding visibly (`degradedEvidence`, `confidence: null`).

Optional AI narration receives only structured findings and evidence, must cite
evidence ids, and is **discarded entirely** if it cites anything unknown or states
a number differing from the deterministic computation. The database enforces
`ai_narrative IS NULL OR ai_validated IS TRUE`.

## Consequences

**Positive**
- Every claim is clickable and auditable; the product can be wrong but cannot be
  unfalsifiable.
- The AI is additive: with no provider configured, diagnosis still works fully
  (PP-9, ADR-0024).
- Prompt injection has no raw payloads to attach to (SECURITY_MODEL section 9.4).

**Negative**
- Analyzers are hand-written heuristics, so coverage grows slowly and some real
  causes will be missed until an analyzer exists for them.
- The validation gate rejects some legitimate narratives (false negatives), which
  looks like the AI "not working" to users.
- Storing evidence refs costs rows and requires a resolution step on every read.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| LLM-first diagnosis over raw traces | Ungrounded, unauditable, and expensive per request |
| LLM narrative with no validation, labelled "AI suggestion" | Labels do not survive screenshots; a hallucinated cause will be repeated as fact |
| Deterministic only, no AI ever | Leaves value on the table for explanation and summarisation, and the product spec requires optional AI assistance (PP-9) |

## Revisit trigger

If a model reliably produces grounded narratives that pass the gate at very high
rates, the gate can be relaxed; it should never be removed.
