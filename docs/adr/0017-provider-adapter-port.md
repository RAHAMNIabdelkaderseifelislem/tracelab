# ADR-0017: One LLMProvider port; a fake provider is mandatory

**Status:** Accepted - **Date:** 2026-12-27

## Context

Judges, replay and narration need to call models. Available targets: OpenAI,
Anthropic, Azure, OpenRouter, Groq, Together, Ollama, vLLM, LM Studio. Every one
shares the same HTTP shape in at least two dialects, and every vendor SDK wants to
own types, retries and error handling in the domain.

Provider independence is a product principle (PP-1), and free-tier APIs plus local
inference are explicit requirements, so the abstraction must assume no paid
provider exists.

## Decision

One synchronous port:

```python
class LLMProvider(Protocol):
    name: str
    def complete(self, request: CompletionRequest) -> CompletionResult: ...
    def capabilities(self) -> ProviderCapabilities: ...   # streaming, json_mode, seeds, max_ctx
```

Adapters: `openai` (and therefore every openai-compatible endpoint via
`base_url`), `anthropic`, `ollama`, `vllm` (openai-compatible specialisation),
`fake`. The `fake` adapter is **mandatory** and deterministic: it returns queued
responses for tests and charges zero cost. Domain code never imports a vendor SDK;
adapters are the only place that does.

Requests and results record `provider`, `model`, `model_version`, `params_hash`,
`prompt_hash`, token counts and cost-attribution inputs.

## Consequences

**Positive**
- Adding a provider is one file plus fixtures; no domain changes.
- The entire test suite and CI run with zero network and zero API keys.
- Free-tier and local inference are first-class rather than an afterthought.
- Cost accounting is uniform because every adapter reports usage the same way.

**Negative**
- The lowest common denominator shapes the interface: streaming, tool calling and
  structured output differ per provider, so capabilities must be queried rather
  than assumed (which callers will forget).
- An openai-compatible adapter becomes a de-facto standard that hides real
  behavioural differences between vendors.
- Adapter changes are hard to test against every real provider in CI; contract
  tests run against recorded fixtures, so drift is caught late.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| Use LiteLLM or an equivalent router library | A large dependency that owns the abstraction and its own upgrade treadmill; also entangles cost tables and retries |
| Vendor SDKs directly in services | Locks the domain to one vendor and breaks self-hosting with local models |
| Raw HTTP in each service | Duplicates retry, timeout and error-normalisation logic |

## Revisit trigger

If a second consumer needs the same adapters outside this process (for example an
extracted evaluation service), promote the port to an internal HTTP contract
without changing callers.
