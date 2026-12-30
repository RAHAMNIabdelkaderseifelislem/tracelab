"""A LangGraph agent, instrumented the way TraceLab wants to see it.

The graph is the familiar shape:

    router ──► retriever ──────────────► writer
      │
      └────► order-agent ──► lookup_order ──► writer

Every node runs inside an OpenTelemetry span that names its component
(``tracelab.component.id``) and speaks the GenAI semantic conventions
(``gen_ai.operation.name`` decides the span kind; the writer adds model and
usage attributes). Those attributes are the whole contract: TraceLab's
architecture report groups spans by component id and draws an edge wherever
one component's span is the nearest differently-named ancestor of another's,
so a graph instrumented this way shows up as *that* graph — declared
components matched against observed spans, with anything missing or never
exercised reported as a gap.

One wrinkle is worth knowing about, because it is the difference between a
span tree that mirrors the graph and one that merely records that nodes ran:
in a graph framework the nodes are *siblings* under the run (each starts after
the previous one ended), so call-stack parentage alone would draw
``router -> writer`` and hide who actually supplied the writer's input. The
producing node therefore leaves its span in state, and the writer parents its
span to it — the span tree then says who fed whom, which is what the declared
``supplies`` edges claim. Frameworks whose own instrumentation already parents
by graph edge (LangSmith run trees, for one) get the same tree for free.

The node bodies are deterministic stand-ins, not model calls: this example's
job is the wiring, and a wiring example that needs an API key proves nothing on
a fresh clone. Replace a body with a real model call and the span around it —
component, operation, model, usage — stays exactly where it is.

Tracing is optional and off by default. Set ``TRACELAB_OTLP_URL`` (the full
``/v1/ingest/otlp/v1/traces`` URL of a TraceLab API) and ``TRACELAB_API_KEY``
and spans flow; leave them unset and the answer is identical, at level L0.
The one thing the server always sends — the ``traceparent`` header naming the
test case — is continued either way, because joining the spans to the case is
the entire mechanism.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from opentelemetry import trace
from opentelemetry.trace import Span, SpanKind, get_tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

TRACER_NAME = "langgraph-agent"
MODEL = "mock-writer-1"
COST_PER_TOKEN_USD = 0.000002

_POLICIES: tuple[tuple[str, str], ...] = (
    ("refund", "Refunds are available within 30 days of purchase."),
    ("ship", "Orders ship from Rotterdam and arrive in 2-4 business days."),
    ("warranty", "Every product carries a two-year warranty."),
)

_PROPAGATOR = TraceContextTextMapPropagator()


class AgentState(TypedDict, total=False):
    question: str
    route: str  # "retriever" | "order"
    context: list[str]
    tool_calls: list[dict[str, Any]]
    answer: str
    steps: list[str]
    usage: dict[str, int]
    # The span of the node that produced the writer's input, so the writer can
    # parent its span to the supplier instead of to the run root. See module
    # docstring: sibling execution is the truth, parentage is the claim.
    producer_span: Span


@dataclass
class Reply:
    text: str
    context: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


def _span(name: str, component_id: str, kind: SpanKind, **attributes: Any) -> Any:
    """One span per node execution, carrying the graph identity."""
    return get_tracer(TRACER_NAME).start_as_current_span(
        name,
        kind=kind,
        attributes={
            "tracelab.component.id": component_id,
            "gen_ai.operation.name": attributes.pop("operation"),
            **attributes,
        },
    )


# -- nodes -------------------------------------------------------------------


def _router(state: AgentState) -> AgentState:
    with _span(
        "router", "router", SpanKind.INTERNAL,
        operation="invoke_agent", **{"gen_ai.agent.name": "router"},
    ):
        question = state.get("question", "")
        lowered = question.lower()
        route = "order" if ("order" in lowered or "a-" in lowered) else "retriever"
        return {"route": route, "steps": [*(state.get("steps") or []), "router"]}


def _route(state: AgentState) -> str:
    return state.get("route") or "retriever"


def _retriever(state: AgentState) -> AgentState:
    question = state.get("question", "")
    with _span(
        "retriever", "retriever", SpanKind.INTERNAL,
        operation="retrieval", **{"tracelab.retrieval.query": question},
    ) as span:
        lowered = question.lower()
        found = [text for needle, text in _POLICIES if needle in lowered]
        return {
            "context": found or ["No policy document matched; answer from general knowledge."],
            "steps": [*(state.get("steps") or []), "retriever"],
            "producer_span": span,
        }


def _lookup_order(order_id: str) -> dict[str, Any]:
    """The tool: its own span, its own component. A model calling a tool is an
    edge TraceLab draws, and a missing tool span is a gap it reports."""
    with _span(
        "lookup_order", "lookup-order", SpanKind.INTERNAL,
        operation="execute_tool",
        **{"gen_ai.tool.name": "lookup_order", "gen_ai.tool.call.arguments": order_id},
    ) as span:
        result = {"orderId": order_id, "status": "shipped", "etaDays": 3}
        span.set_attribute("gen_ai.tool.call.result", str(result))
        return result


def _order_agent(state: AgentState) -> AgentState:
    question = state.get("question", "")
    with _span(
        "order-agent", "order-agent", SpanKind.INTERNAL,
        operation="invoke_agent", **{"gen_ai.agent.name": "order-agent"},
    ) as span:
        order_id = next(
            (word.strip("?.!") for word in question.split() if word.upper().startswith("A-")),
            "A-1001",
        )
        result = _lookup_order(order_id)
        return {
            "tool_calls": [
                {"name": "lookup_order", "arguments": {"orderId": order_id}, "result": result}
            ],
            "steps": [*(state.get("steps") or []), "order-agent", "lookup_order"],
            "producer_span": span,
        }


def _writer(state: AgentState) -> AgentState:
    context_docs = state.get("context") or []
    tool_calls = state.get("tool_calls") or []
    producer: Span | None = state.get("producer_span")
    parent_ctx = trace.set_span_in_context(producer) if producer is not None else None
    with get_tracer(TRACER_NAME).start_as_current_span(
        "writer",
        kind=SpanKind.CLIENT,
        context=parent_ctx,
        attributes={
            "tracelab.component.id": "writer",
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": MODEL,
            "gen_ai.provider.name": "mock",
            "gen_ai.input.messages": state.get("question", ""),
        },
    ) as span:
        if tool_calls:
            result = tool_calls[0]["result"]
            text = (
                f"Order {result['orderId']} has shipped and arrives in "
                f"{result['etaDays']} days."
            )
        elif context_docs:
            text = context_docs[0]
        else:  # pragma: no cover - the graph always supplies one or the other
            text = "I do not know."
        input_tokens = 24 + len(state.get("question", "")) // 4
        output_tokens = max(1, len(text) // 4)
        span.set_attributes(
            {
                "gen_ai.output.messages": text,
                "gen_ai.usage.input_tokens": input_tokens,
                "gen_ai.usage.output_tokens": output_tokens,
                "tracelab.cost.usd": round(
                    (input_tokens + output_tokens) * COST_PER_TOKEN_USD, 6
                ),
            }
        )
        return {
            "answer": text,
            "usage": {"input": input_tokens, "output": output_tokens},
            "steps": [*(state.get("steps") or []), "writer"],
        }


def build_graph() -> Any:
    """The declared architecture, as code: router fans out to retriever or the
    order agent; the writer is where both lanes meet."""
    graph = StateGraph(AgentState)
    graph.add_node("router", _router)
    graph.add_node("retriever", _retriever)
    graph.add_node("order-agent", _order_agent)
    graph.add_node("writer", _writer)
    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router", _route, {"retriever": "retriever", "order": "order-agent"}
    )
    graph.add_edge("retriever", "writer")
    graph.add_edge("order-agent", "writer")
    graph.add_edge("writer", END)
    return graph.compile()


_GRAPH = build_graph()


def run(question: str, traceparent: str | None = None) -> Reply:
    """Execute the graph once.

    ``traceparent`` is continued as the parent context, so the graph's spans
    join the trace TraceLab opened for the test case instead of forming an
    orphan tree nobody can attribute. Without an installed exporter the spans
    are no-ops and the answer is unaffected.
    """
    # No context argument when there is nothing to continue: extract() and
    # start_as_current_span() both fall back to the current context, which is
    # the portable spelling across SDK versions.
    parent_ctx = (
        _PROPAGATOR.extract({"traceparent": traceparent}) if traceparent else None
    )
    tracer = get_tracer(TRACER_NAME)
    with tracer.start_as_current_span(
        "langgraph.run",
        kind=SpanKind.INTERNAL,
        context=parent_ctx,
        attributes={
            # The run root *is* the router's span: the router is the component
            # that receives the question, so the graph has one root and it is
            # named for the component that started the work. The router node's
            # own span nests inside it under the same component id, which the
            # graph builder folds into one node.
            "tracelab.component.id": "router",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "router",
        },
    ):
        final: AgentState = _GRAPH.invoke({"question": question})
    usage = final.get("usage") or {"input": 0, "output": 0}
    input_tokens = int(usage.get("input", 0))
    output_tokens = int(usage.get("output", 0))
    return Reply(
        text=final.get("answer", ""),
        context=final.get("context") or [],
        tool_calls=final.get("tool_calls") or [],
        steps=final.get("steps") or [],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=round((input_tokens + output_tokens) * COST_PER_TOKEN_USD, 6),
    )


def to_wire(reply: Reply) -> dict[str, Any]:
    """The connector contract: output, toolCalls, usage, costUsd, steps.

    This is what an ``http_json`` target maps. Fields the demo does not reveal are
    omitted rather than faked — an honest L1 reply.
    """
    return {
        "output": {"text": reply.text},
        "context": reply.context,
        "toolCalls": reply.tool_calls,
        "usage": {"input": reply.input_tokens, "output": reply.output_tokens},
        "costUsd": reply.cost_usd,
        "steps": reply.steps,
    }
