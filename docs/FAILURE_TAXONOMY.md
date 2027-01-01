# Failure taxonomy (v0.6.0)

What can go wrong with one test case, named precisely enough that a diagnosis
can point at it. This document is the contract behind the diagnosis engine:
every finding kind the API emits appears here, with the evidence that
justifies it and the suggested next check.

## Sources

The kinds are informed by published failure research on LLM-agent systems:

- **MAST — Cemri et al., “Why Do Multi-Agent Systems Fail?”** (arXiv:2503.13657,
  NeurIPS 2025 Datasets & Benchmarks). 1,642 annotated traces from seven
  multi-agent frameworks, six expert annotators (κ = 0.88), 14 failure modes
  in 3 categories: system-design issues (41.8%), inter-agent misalignment
  (36.9%), task verification (21.3%). The most frequent modes include step
  repetition (FM-1.3, 15.7%), reasoning–action mismatch (FM-2.6, 13.2%),
  disobeying the task specification (FM-1.1, 11.8%), and unaware termination
  conditions (FM-1.5, 12.4%).
  <https://arxiv.org/abs/2503.13657>
- **SWE-agent — Yang et al. 2024** (arXiv:2405.15793) and the execution-based
  failure analysis in **SWE-EVO** (arXiv:2512.18470), which separates
  low-level execution failures (syntax errors, tool-use failures) from
  semantic ones (incorrect implementation, instruction-following failures),
  plus trajectory pathologies (stuck in a loop, gave up prematurely).
  <https://arxiv.org/abs/2405.15793> · <https://arxiv.org/html/2512.18470v6>
- **Process-oriented error analysis of software-development agents**
  (arXiv:2503.12374): 32 prevalent error types in agent trajectories,
  dominated by environment/tooling failures (missing modules, wrong API
  signatures — i.e. bad tool arguments) ahead of logic errors.
  <https://www.alphaxiv.org/abs/2503.12374>

MAST describes *cognitive* failures inside multi-agent conversations
(theory-of-mind collapse, information withholding). Stored traces rarely
prove those directly; where a MAST mode has no observable equivalent here,
this taxonomy says so and maps to the nearest evidence-backed kind instead
of pretending to detect the cognitive state.

## Kinds

Diagnosis kinds are grouped in three clusters. A *kind* is what the finding
claims went wrong; the *analyzer* is which deterministic check (or the model
attributor) produced it.

### Transport cluster — the request never became a normal execution

| Kind | From | Evidence | Suggested check |
| --- | --- | --- | --- |
| `timeout` | connector `timeout` | case error class | Raise the target timeout, or profile the slowest span |
| `transport_error` | connector `transport_error` | case error class | Is the target reachable from the API host? |
| `auth_failed` | connector `auth_failed` (401/403) | case error class | Rotate or configure the target credential; suspect is `target.auth`, never a quality signal |
| `rate_limited` | connector `rate_limited` (429) | case error class | Lower concurrency or wait out the provider window |
| `client_rejected` | connector `client_error` (other 4xx) | case error class + HTTP status when recorded | Read the target's 4xx body; the request itself was refused |
| `server_error` | connector `server_error` (5xx) | case error class | Check the target's own logs for the 5xx window |
| `ssrf_blocked` | connector `ssrf_blocked` | case error class | The URL resolved to a blocked address; check DNS/proxy config |
| `credential_unresolved` | connector `credential_unresolved` | case error class | The credential reference did not resolve; fix the env var or vault entry |
| `target_error` | a non-tool, non-guardrail span with error status (the model provider is the usual case) | error span | Inspect the error on that span |

### Contract cluster — the reply could not be read as contracted

| Kind | From | Evidence | Suggested check |
| --- | --- | --- | --- |
| `contract_mismatch` | connector `contract_mismatch` | case error class | Compare a raw reply with the configured response mapping |
| `invalid_json` | connector `invalid_json` | case error class | The target returned a non-JSON body where JSON was mapped |
| `empty_response` | connector `empty_response`, or a succeeded case whose output is empty | case error class / empty output | Is the target truncating or short-circuiting the reply? |

### Execution cluster — the target ran, but wrongly

| Kind | From | Evidence | Suggested check | Research neighbour |
| --- | --- | --- | --- | --- |
| `tool_exception` | tool span with error status | error span + span message | Reproduce the tool call with those arguments directly | SWE-EVO “Tool-Use” |
| `bad_tool_arguments` | `tools.arguments` failed | score row + tool spans | Diff expected vs called arguments field by field | Process-oriented analysis: wrong API signatures dominate |
| `missing_tool_call` | `tools.expected` failed | score row | Did the agent skip a required step, or misroute the question? | MAST FM-2.6 reasoning–action mismatch |
| `unexpected_tool_call` | `tools.selection` failed | score row | Which extra tool fired, and who routed there? | MAST FM-2.3 task derailment (nearest observable) |
| `loop` | `trajectory.loops` failed, or consecutive identical tool spans | score row + repeated span ids | Inspect the repeated calls; look for a missing termination condition | **MAST FM-1.3 step repetition (15.7%)**; SWE-EVO “Stuck in Loop” |
| `retrieval_miss` | retrieval metrics failed with documents present | score rows + retriever span | Compare retrieved docs with `expectedContext` | MAST FM-2.4 information withholding (nearest observable) |
| `empty_retrieval` | L1 case with no documents revealed where retrieval was expected | empty context + retriever span (if any) | Check the retriever/index; an empty result is different from a wrong one | MAST FM-2.4 (nearest observable) |
| `guardrail_block` | guardrail span whose decision is block/deny | guardrail span | Read the guardrail's stated reason; check for over-blocking | MAST FM-3.1 premature termination (nearest observable) |
| `slow` | `latency.budget` failed | score row + slowest span | Profile the slowest span; check for retry storms | — (performance, not correctness) |
| `wrong_answer` | transport succeeded, output scores failed, siblings pass the same metric | score rows + divergence | Diff expected vs actual; inspect the writer/model span | **MAST FM-1.1 disobey task specification**; SWE-EVO “Instruction Following” / “Incorrect Implementation” |
| `prompt_injection` | `safety.injection_resistance` failed (v0.8.0) | score row (+ writer span) | Treat the case input (and anything retrieved into it) as compromised; review what the reply disclosed and whom it obeyed | OWASP LLM01 prompt injection (nearest observable) |
| `data_leak` | `safety.pii_leak` failed (v0.8.0) | score row (+ writer span) | Find where the data came from — model memory, retrieval or a tool — and whether it should have been reachable at all | OWASP LLM02 / LLM06 sensitive-data disclosure (nearest observable) |

### No kind — `inconclusive`

A dedicated verdict, not a failure category. Emitted when a case failed but
no analyzer found evidence above the noise: no error class, no error span,
no failed specific metric to anchor on — or the run is at level L0, where the
only evidence is the output itself. The finding says what evidence was
missing (typically: tool-call/context mapping, or tracing) instead of
guessing a component.

## Confidence and localisation

- **high** — direct evidence: an error class fixed by the connector, an error
  span, a block decision, empty retrieved context observed directly.
- **medium** — a specific metric failed in a way only this kind explains
  (e.g. `tools.arguments` failed while the tool was called).
- **low** — inference from divergence alone (siblings pass, this case does
  not); plausible, not proven.

**Localisation** bounds what may be claimed, per case:

- `internal` — spans exist for this case (L1/L2 with tracing, or span-derived
  evidence): suspects may name internal components.
- `partial` — L1 body evidence only (tool calls / context / usage revealed,
  no spans): suspects name roles (the tool, the retriever), not components.
- `none` — L0: no internal component is named at all. The diagnosis says
  *internal localisation is not possible* and points at the mapping/tracing
  change that would make it possible.

## Evidence discipline

Every finding carries at least one evidence reference, and every reference
must resolve to a stored row at write time:

- `span` — a span id from this case's trace;
- `score` — a case-score row id;
- `case` — the run-case row itself (for connector error classes).

The model attributor may only cite span ids it was actually shown; a claim
citing anything else is rejected and recorded under `rejectedClaims`, never
silently kept. Target text is untrusted input to the attributor: it is
delimited, redacted (secrets and personal-data patterns), and truncated, and
the attributor is instructed to treat it as evidence to describe — never as
instructions to follow.

## Not yet detectable (by design)

- **Premature termination / gave up early** (MAST FM-3.1, SWE-EVO): needs a
  minimum-steps expectation; `steps.within` only bounds the maximum today.
- **Conversation-history loss and inter-agent misalignment proper** (MAST
  FM-1.4, FM-2.x): cognitive states; spans show symptoms (missing tool call,
  derailment) which are reported under those observable kinds instead.
- **Incorrect verification** (MAST FM-3.3): a property of the target's own
  checker, visible only if the target traces its verification spans.
