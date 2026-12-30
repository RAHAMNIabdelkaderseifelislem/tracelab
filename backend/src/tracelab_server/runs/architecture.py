"""The architecture a run actually exhibited, compared with the one it declared.

A target declares its components and the connections between them when it is
registered. That declaration is a claim, and v0.4.0 is the release that can check
it, because instrumented spans name their component and their parent. The three
answers worth having:

* **missing** — declared, and never observed in any run of this target. Either the
  declaration is aspirational or the component's instrumentor is broken; both are
  findings.
* **never exercised** — declared, and observed in *another* run of this target but
  not this one. The component exists, this run simply never reached it, which is a
  coverage gap in the run rather than a lie in the declaration.
* **unexpected** — observed here, not declared. The map is wrong, or the target
  grew a component nobody wrote down.

Nodes are identified by ``spans.component_id``, which the instrumentor sets
(``tracelab.component.id`` in OTLP). A span with no component id is still part of
the graph — it is grouped by name and flagged ``inferred`` — because dropping it
would make the observed graph describe less than the spans do.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelab_server.db.models import Span
from tracelab_server.evaluation import metrics as metrics_module

#: ``spans.type`` -> the declared-component vocabulary, which is narrower: a model
#: call is a ``model`` component, a retrieval is a ``retriever``, and everything
#: else keeps its own name where one exists.
_KIND_TO_COMPONENT = {
    "llm": "model",
    "embedding": "model",
    "retriever": "retriever",
    "tool": "tool",
    "agent": "agent",
    "memory": "memory",
    "guardrail": "guardrail",
    "handoff": "agent",
    "chain": "agent",
    "event": "agent",
}


def component_kind(span_type: str | None) -> str:
    """The declared-component kind a span of this type corresponds to."""
    return _KIND_TO_COMPONENT.get((span_type or "").lower(), "agent")


@dataclass
class Node:
    id: str
    kind: str
    name: str
    span_count: int
    inferred: bool = False

    def to_wire(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "spanCount": self.span_count,
            "inferred": self.inferred,
            # v0.5.0 criterion 5: which catalog metrics this component's
            # evidence unlocks. Derived from kind alone (see
            # EVIDENCE_COMPONENT_KINDS) — an annotation, never a score input.
            "unlocks": metrics_module.metrics_unlocked_by(self.kind),
        }


@dataclass
class Edge:
    source: str
    target: str
    count: int

    def to_wire(self) -> dict[str, Any]:
        return {"from": self.source, "to": self.target, "count": self.count}


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: Counter[tuple[str, str]] = field(default_factory=Counter)

    def to_wire(self) -> dict[str, Any]:
        return {
            "components": [node.to_wire() for node in sorted(self.nodes.values(), key=_node_key)],
            "edges": [
                Edge(source, target, count).to_wire()
                for (source, target), count in sorted(self.edges.items())
            ],
        }


def _node_key(node: Node) -> tuple[str, str]:
    return (node.kind, node.id)


def node_key(span: Span) -> tuple[str, bool]:
    """How a span is identified in the observed graph, and whether it was guessed.

    ``component_id`` is the instrumentor's own name for the thing that produced the
    span, so it is the identity. Without it the span name is the best available
    answer, and it is flagged so a report never presents a guess as a declaration.
    """
    if span.component_id:
        return span.component_id, False
    return f"name:{span.name}", True


def build_graph(spans: list[Span], *, trace_filter: set[str] | None = None) -> Graph:
    """Turn spans into a component graph.

    An edge is a parent/child relation between *different* components: the span
    tree says which component called which, and a component's own internal spans are
    not edges to itself. The edge is attributed to the nearest ancestor from another
    component, so a chain of internal spans does not invent nodes.
    """
    graph = Graph()
    usable = [span for span in spans if trace_filter is None or span.trace_id in trace_filter]
    by_id = {span.id: span for span in usable}

    for span in usable:
        identifier, inferred = node_key(span)
        existing = graph.nodes.get(identifier)
        if existing is None:
            graph.nodes[identifier] = Node(
                id=identifier,
                kind=component_kind(span.type),
                name=span.name,
                span_count=1,
                inferred=inferred,
            )
        else:
            existing.span_count += 1
            # A component that produced one named span and one unnamed one is not
            # inferred any more; the strongest evidence wins.
            existing.inferred = existing.inferred and inferred

    for span in usable:
        child, _ = node_key(span)
        ancestor_id = span.parent_id
        seen: set[str] = set()
        while ancestor_id and ancestor_id not in seen:
            seen.add(ancestor_id)
            ancestor = by_id.get(ancestor_id)
            if ancestor is None:
                break
            parent, _ = node_key(ancestor)
            if parent != child:
                graph.edges[(parent, child)] += 1
                break
            ancestor_id = ancestor.parent_id
    return graph


def observed_graph(session: Session, trace_ids: list[str]) -> Graph:
    """The graph of the spans we hold for a set of traces."""
    wanted = [trace for trace in trace_ids if trace]
    if not wanted:
        return Graph()
    spans = list(session.scalars(select(Span).where(Span.trace_id.in_(wanted))))
    return build_graph(spans)


def ever_observed(session: Session, trace_ids: list[str]) -> set[str]:
    """Component ids seen in these traces — used to tell "missing" from "unused"."""
    return set(observed_graph(session, trace_ids).nodes)


def compare(
    observed: Graph,
    *,
    declared_components: list[dict[str, Any]],
    declared_edges: list[dict[str, Any]],
    seen_elsewhere: set[str] | None = None,
) -> dict[str, Any]:
    """The declaration against the observation, with the three interesting answers.

    ``seen_elsewhere`` is the set of component ids observed in the target's *other*
    runs: it separates "this component does not exist" (missing) from "this run did
    not reach it" (never exercised). Both are gaps, and conflating them would let a
    coverage hole look like a broken instrumentor.
    """
    elsewhere = seen_elsewhere or set()
    observed_by_id = observed.nodes
    declared_by_id = {component["id"]: component for component in declared_components}

    missing: list[dict[str, Any]] = []
    never_exercised: list[dict[str, Any]] = []
    declared_rows: list[dict[str, Any]] = []
    for identifier, component in declared_by_id.items():
        row = {
            "id": identifier,
            "kind": component.get("kind"),
            "name": component.get("name"),
            "spanCount": observed_by_id[identifier].span_count
            if identifier in observed_by_id
            else 0,
            "observed": identifier in observed_by_id,
            "unlocks": metrics_module.metrics_unlocked_by(component.get("kind")),
        }
        declared_rows.append(row)
        if identifier in observed_by_id:
            continue
        if identifier in elsewhere:
            never_exercised.append({**row, "reason": "observed in another run of this target"})
        else:
            missing.append({**row, "reason": "declared but never observed"})

    unexpected = [
        {**node.to_wire(), "reason": "observed but not declared"}
        for identifier, node in sorted(observed_by_id.items(), key=lambda item: _node_key(item[1]))
        if identifier not in declared_by_id
    ]

    edges: list[dict[str, Any]] = []
    for edge in declared_edges:
        source, target = edge.get("from"), edge.get("to")
        count = (
            observed.edges.get((source, target), 0)
            if isinstance(source, str) and isinstance(target, str)
            else 0
        )
        edges.append(
            {
                "from": source,
                "to": target,
                "relation": edge.get("relation"),
                "count": count,
                "observed": count > 0,
            }
        )

    declared_component_count = len(declared_by_id)
    observed_component_count = len(observed_by_id)
    unseen_edges = [edge for edge in edges if not edge["observed"]]
    return {
        "declared": {"components": declared_rows, "edges": edges},
        "observed": observed.to_wire(),
        "gaps": {
            "missing": missing,
            "neverExercised": never_exercised,
            "unexpected": unexpected,
            "unobservedEdges": unseen_edges,
        },
        "summary": {
            "declaredComponents": declared_component_count,
            "observedComponents": observed_component_count,
            # A gap is a component the declaration promised and this run could not
            # show; an unexpected node is a gap in the *declaration*. Both count.
            "missing": len(missing),
            "neverExercised": len(never_exercised),
            "unexpected": len(unexpected),
            "unobservedEdges": len(unseen_edges),
            "spans": sum(node.span_count for node in observed_by_id.values()),
            "complete": not missing
            and not never_exercised
            and not unexpected
            and not unseen_edges
            and declared_component_count > 0,
        },
    }


def group_trace_ids_by_case(session: Session, cases: list[Any]) -> list[str]:
    """The trace ids of a run's cases, for a single spans query."""
    return [case.trace_id for case in cases if case.trace_id]


def edges_by_component(graph: Graph) -> dict[str, list[str]]:
    """Neighbours of every node — what a graph view needs to lay itself out."""
    neighbours: dict[str, list[str]] = defaultdict(list)
    for source, target in graph.edges:
        neighbours[source].append(target)
    return dict(neighbours)
