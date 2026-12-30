"""A versioned reading of OpenTelemetry's GenAI attributes.

Why this module exists
----------------------
OTLP arrives with attribute keys that belong to OpenTelemetry's semantic
conventions, not to TraceLab. Something has to decide that
``gen_ai.usage.input_tokens`` is our ``usage.input``, and that decision has to be
*written down*, because it will change: the GenAI conventions are still moving.
So the mapping carries a version (``MAPPING_VERSION``), the version is stored on
every span it touched, and an attribute this version does not recognise is kept
verbatim and listed by name rather than dropped. An attribute we do not
understand today is data somebody will want tomorrow, and silently discarding it
is how a tracing backend becomes untrustworthy.

The rules, in the order they are applied
---------------------------------------
1. An explicit TraceLab key wins: ``tracelab.kind`` overrides any inference,
   because the caller knows what its span is and the conventions may not.
2. Failing that, ``gen_ai.operation.name`` decides the kind.
3. Failing that, ``openinference.span.kind`` (what LangChain/LangGraph
   instrumentors emit) decides it — the same seven words, spelled differently.
4. Failing that, a span carrying ``gen_ai.request.model`` is a model call; a span
   carrying ``gen_ai.tool.name`` is a tool call; anything else is a ``chain``.

Kind vocabulary
---------------
``agent``, ``llm`` (a model call), ``tool``, ``retriever`` (retrieval),
``memory``, ``guardrail``, ``handoff``, plus the older ``chain``, ``embedding``
and ``event``. The product words are *model* and *retrieval*; the wire words are
``llm`` and ``retriever``, because that is what the SDK, the TypeScript reference
and every stored row since v0.1 speak. Both are accepted on input — see
``ALIASES`` — and only the wire spelling is ever stored, so the vocabulary in the
database does not fork.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

#: Bump when a rule below changes meaning. Stored on every span it mapped, so a
#: report can say which reading produced a row.
MAPPING_VERSION: Final = "1.0.0"

#: The wire vocabulary. ``memory``, ``guardrail`` and ``handoff`` are new in
#: v0.4.0; the rest predate it.
SPAN_KINDS: Final = (
    "llm",
    "tool",
    "retriever",
    "agent",
    "chain",
    "embedding",
    "event",
    "memory",
    "guardrail",
    "handoff",
)

#: Product spelling -> wire spelling. Accepted on input, never stored.
ALIASES: Final[dict[str, str]] = {
    "model": "llm",
    "retrieval": "retriever",
    "retrieve": "retriever",
    "tool_call": "tool",
    "guard": "guardrail",
    "transfer": "handoff",
}

#: ``gen_ai.operation.name`` -> kind. Keys are lower-cased before lookup.
_KIND_BY_OPERATION: Final[dict[str, str]] = {
    "chat": "llm",
    "text_completion": "llm",
    "generate_content": "llm",
    "embeddings": "embedding",
    "execute_tool": "tool",
    "invoke_agent": "agent",
    "create_agent": "agent",
    "agent": "agent",
    "retrieval": "retriever",
    "retrieve": "retriever",
    "search": "retriever",
    "memory": "memory",
    "store_memory": "memory",
    "guardrail": "guardrail",
    "moderation": "guardrail",
    "handoff": "handoff",
    "transfer_to_agent": "handoff",
}

#: OpenInference's ``openinference.span.kind`` -> kind (upper case on the wire).
_KIND_BY_OPENINFERENCE: Final[dict[str, str]] = {
    "LLM": "llm",
    "CHAIN": "chain",
    "TOOL": "tool",
    "RETRIEVER": "retriever",
    "AGENT": "agent",
    "EMBEDDING": "embedding",
    "RERANKER": "retriever",
    "GUARDRAIL": "guardrail",
    "EVALUATOR": "chain",
}

#: Every key this version claims to understand. Anything else is preserved and
#: reported as unknown; the set is what makes "unknown" a fact rather than a guess.
RECOGNISED: Final[frozenset[str]] = frozenset(
    {
        # TraceLab's own keys: the escape hatch for kinds and graph identity.
        "tracelab.kind",
        "tracelab.component.id",
        "tracelab.component.name",
        "tracelab.context.documents",
        "tracelab.cost.usd",
        "tracelab.expected.context",
        # GenAI: operation, provider, model.
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.system",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.request.temperature",
        "gen_ai.request.max_tokens",
        "gen_ai.response.finish_reasons",
        "gen_ai.response.id",
        # GenAI: usage.
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "gen_ai.usage.total_tokens",
        "gen_ai.usage.cache_read.input_tokens",
        "gen_ai.usage.cache_creation.input_tokens",
        # GenAI: payloads and tools.
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.prompt",
        "gen_ai.completion",
        "gen_ai.tool.name",
        "gen_ai.tool.call.id",
        "gen_ai.tool.call.arguments",
        "gen_ai.tool.call.result",
        "gen_ai.agent.name",
        "gen_ai.agent.id",
        "gen_ai.conversation.id",
        # OpenTelemetry core: identity and errors.
        "session.id",
        "user.id",
        "enduser.id",
        "error.type",
        "openinference.span.kind",
    }
)


@dataclass(frozen=True)
class Mapping:
    """What one span's attributes said, in TraceLab's words.

    ``unknown`` is the point of the dataclass: it is the list of attribute names
    this version did not understand, kept so a UI can show them and a future
    version can learn them.
    """

    kind: str | None = None
    kind_source: str | None = None
    model: str | None = None
    provider: str | None = None
    input: Any | None = None
    output: Any | None = None
    usage: dict[str, int] | None = None
    cost_usd: float | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    component_id: str | None = None
    component_name: str | None = None
    context: list[str] = field(default_factory=list)
    session_id: str | None = None
    user_id: str | None = None
    error_type: str | None = None
    unknown: list[str] = field(default_factory=list)
    recognised: list[str] = field(default_factory=list)

    def to_meta(self) -> dict[str, Any]:
        """The record stored on the span, next to the untouched attributes."""
        meta: dict[str, Any] = {
            "mappingVersion": MAPPING_VERSION,
            "recognised": sorted(self.recognised),
            "unknown": sorted(self.unknown),
        }
        if self.kind_source is not None:
            meta["kindSource"] = self.kind_source
        if self.component_id is not None:
            meta["componentId"] = self.component_id
        return meta


def canonical_kind(value: str) -> str | None:
    """Normalise a kind (or an alias of one) to the wire vocabulary."""
    lowered = str(value).strip().lower()
    lowered = ALIASES.get(lowered, lowered)
    return lowered if lowered in SPAN_KINDS else None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if parsed >= 0 else None
    return None


def _documents(value: Any) -> list[str]:
    """A retrieval context as text lines.

    Accepts a list of strings, of ``{"text"|"content"|"pageContent": ...}``
    objects (what LangChain and most retrievers emit), or a single string. The
    result is text because the retrieval metrics compare text, and a shape the
    metrics cannot read is not a context.
    """
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list):
        return []
    documents: list[str] = []
    for item in value:
        if isinstance(item, str):
            documents.append(item)
        elif isinstance(item, dict):
            for key in ("text", "content", "pageContent", "page_content"):
                if isinstance(item.get(key), str):
                    documents.append(item[key])
                    break
    return documents


def map_attributes(attributes: dict[str, Any] | None) -> Mapping:
    """Read one span's attributes. Pure: no I/O, no clock, no settings.

    ``attributes`` is the flat map OTLP delivers. Nested values are left alone —
    a ``gen_ai.input.messages`` list of dicts stays that list, because the whole
    point of keeping the attribute is that nothing here gets to paraphrase it.
    """
    attrs = attributes or {}
    recognised: list[str] = []
    unknown: list[str] = []
    for key in attrs:
        (recognised if key in RECOGNISED else unknown).append(key)

    kind: str | None = None
    kind_source: str | None = None
    explicit = attrs.get("tracelab.kind")
    if isinstance(explicit, str):
        kind = canonical_kind(explicit)
        kind_source = "tracelab.kind" if kind else None
    if kind is None:
        operation = attrs.get("gen_ai.operation.name")
        if isinstance(operation, str):
            kind = _KIND_BY_OPERATION.get(operation.strip().lower())
            if kind is not None:
                kind_source = "gen_ai.operation.name"
    if kind is None:
        openinference = attrs.get("openinference.span.kind")
        if isinstance(openinference, str):
            kind = _KIND_BY_OPENINFERENCE.get(openinference.strip().upper())
            if kind is not None:
                kind_source = "openinference.span.kind"
    if kind is None:
        if attrs.get("gen_ai.request.model") or attrs.get("gen_ai.response.model"):
            kind, kind_source = "llm", "inferred.response.model"
        elif attrs.get("gen_ai.tool.name"):
            kind, kind_source = "tool", "inferred.tool.name"
        else:
            kind, kind_source = "chain", "default"

    usage: dict[str, int] = {}
    for key, field_name in (
        ("gen_ai.usage.input_tokens", "input"),
        ("gen_ai.usage.output_tokens", "output"),
        ("gen_ai.usage.cache_read.input_tokens", "cacheRead"),
        ("gen_ai.usage.cache_creation.input_tokens", "cacheWrite"),
        ("gen_ai.usage.total_tokens", "total"),
    ):
        parsed = _as_int(attrs.get(key))
        if parsed is not None:
            usage[field_name] = parsed

    model = attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model")
    provider = attrs.get("gen_ai.provider.name") or attrs.get("gen_ai.system")

    tool_calls: list[dict[str, Any]] = []
    tool_name = attrs.get("gen_ai.tool.name")
    if isinstance(tool_name, str) and tool_name:
        call: dict[str, Any] = {"name": tool_name}
        if attrs.get("gen_ai.tool.call.id") is not None:
            call["id"] = str(attrs["gen_ai.tool.call.id"])
        arguments = attrs.get("gen_ai.tool.call.arguments")
        if arguments is not None:
            call["arguments"] = arguments
        result = attrs.get("gen_ai.tool.call.result")
        if result is not None:
            call["result"] = result
        tool_calls.append(call)

    component_id = attrs.get("tracelab.component.id")
    if not isinstance(component_id, str) or not component_id:
        # GenAI agents name themselves; when they do, that name is the best
        # identity a graph builder has for a node.
        candidate = attrs.get("gen_ai.agent.id") or attrs.get("gen_ai.agent.name")
        component_id = candidate if isinstance(candidate, str) and candidate else None
    component_name = attrs.get("tracelab.component.name")
    if not isinstance(component_name, str) or not component_name:
        candidate = attrs.get("gen_ai.agent.name")
        component_name = candidate if isinstance(candidate, str) and candidate else None

    session_id = attrs.get("gen_ai.conversation.id") or attrs.get("session.id")
    user_id = attrs.get("user.id") or attrs.get("enduser.id")
    error_type = attrs.get("error.type")

    return Mapping(
        kind=kind,
        kind_source=kind_source,
        model=model if isinstance(model, str) else None,
        provider=provider if isinstance(provider, str) else None,
        input=attrs.get("gen_ai.input.messages", attrs.get("gen_ai.prompt")),
        output=attrs.get("gen_ai.output.messages", attrs.get("gen_ai.completion")),
        usage=usage or None,
        cost_usd=_as_float(attrs.get("tracelab.cost.usd")),
        tool_calls=tool_calls,
        component_id=component_id,
        component_name=component_name,
        context=_documents(attrs.get("tracelab.context.documents")),
        session_id=session_id if isinstance(session_id, str) else None,
        user_id=user_id if isinstance(user_id, str) else None,
        error_type=error_type if isinstance(error_type, str) else None,
        unknown=unknown,
        recognised=recognised,
    )


def component_id_of(attributes: dict[str, Any] | None) -> str | None:
    """The graph identity a span's attributes declare, if any.

    Used by the ingest path for *every* door, not only OTLP: the SDK can send
    ``tracelab.component.id`` too, and a graph that only understands one of the two
    would describe half the product.
    """
    return map_attributes(attributes).component_id
