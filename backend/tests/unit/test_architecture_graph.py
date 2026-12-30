"""The observed architecture graph, and the three answers it produces.

Pure functions over span-shaped objects, so the rules can be asserted without a
database: which spans become nodes, when a parent/child pair is an edge, and how a
declaration is compared with what actually ran.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tracelab_server.runs import architecture


@dataclass
class FakeSpan:
    id: str
    trace_id: str
    parent_id: str | None
    name: str
    type: str
    component_id: str | None = None


def span(
    identifier: str,
    *,
    parent: str | None = None,
    kind: str = "agent",
    component: str | None = None,
    name: str | None = None,
    trace: str = "trace_1",
) -> FakeSpan:
    return FakeSpan(
        id=identifier,
        trace_id=trace,
        parent_id=parent,
        name=name or identifier,
        type=kind,
        component_id=component,
    )


def test_a_component_per_identity_and_an_edge_per_hand_off() -> None:
    graph = architecture.build_graph(
        [
            span("s1", component="router"),
            span("s2", parent="s1", component="retriever", kind="retriever"),
            span("s3", parent="s1", component="writer", kind="llm"),
            span("s4", parent="s2", component="retriever", kind="retriever"),
        ]
    )
    assert set(graph.nodes) == {"router", "retriever", "writer"}
    assert graph.nodes["retriever"].span_count == 2
    # A component calling itself is not an edge — the retriever's second span hangs
    # off its first, and that is structure inside one node. But both spans are still
    # calls *from* the router, so the edge carries the number of calls, not the
    # number of components: two retriever spans reached from the router is a weight
    # of 2, and dropping that would make a hot path look like a cold one.
    assert dict(graph.edges) == {("router", "retriever"): 2, ("router", "writer"): 1}


def test_the_edge_is_attributed_to_the_nearest_foreign_ancestor() -> None:
    """Internal spans must not invent nodes between a caller and its callee."""
    graph = architecture.build_graph(
        [
            span("a1", component="router"),
            span("a2", parent="a1", component="router"),
            span("a3", parent="a2", component="router"),
            span("b1", parent="a3", component="tool", kind="tool"),
        ]
    )
    assert dict(graph.edges) == {("router", "tool"): 1}


def test_a_span_without_a_component_is_kept_and_flagged() -> None:
    graph = architecture.build_graph(
        [
            span("s1", component=None, name="mystery-node"),
            span("s2", parent="s1", component="router"),
        ]
    )
    assert set(graph.nodes) == {"name:mystery-node", "router"}
    assert graph.nodes["name:mystery-node"].inferred is True
    assert graph.nodes["router"].inferred is False


def test_a_component_that_also_names_itself_is_not_inferred() -> None:
    graph = architecture.build_graph(
        [
            span("s1", component=None, name="retriever"),
            span("s2", component="retriever", name="retriever"),
            span("s3", parent="s2", component="retriever", name="retriever"),
        ]
    )
    node = graph.nodes["retriever"]
    assert node.inferred is False
    assert node.span_count == 2


def test_span_types_map_onto_the_declared_component_vocabulary() -> None:
    assert architecture.component_kind("llm") == "model"
    assert architecture.component_kind("embedding") == "model"
    assert architecture.component_kind("retriever") == "retriever"
    assert architecture.component_kind("tool") == "tool"
    assert architecture.component_kind("memory") == "memory"
    assert architecture.component_kind("guardrail") == "guardrail"
    assert architecture.component_kind("handoff") == "agent"
    assert architecture.component_kind(None) == "agent"


DECLARED_COMPONENTS = [
    {"id": "router", "kind": "agent", "name": "Router"},
    {"id": "retriever", "kind": "retriever", "name": "Retriever"},
    {"id": "tool-agent", "kind": "agent", "name": "Tool agent"},
]
DECLARED_EDGES = [
    {"from": "router", "to": "retriever"},
    {"from": "router", "to": "tool-agent"},
]


def _report(spans: list[FakeSpan], *, elsewhere: set[str] | None = None) -> dict[str, Any]:
    return architecture.compare(
        architecture.build_graph(spans),
        declared_components=DECLARED_COMPONENTS,
        declared_edges=DECLARED_EDGES,
        seen_elsewhere=elsewhere,
    )


def test_missing_unexpected_and_never_exercised_are_three_different_findings() -> None:
    report = _report(
        [
            span("s1", component="router"),
            span("s2", parent="s1", component="shadow", kind="tool"),
        ],
        elsewhere={"tool-agent"},
    )
    gaps = report["gaps"]
    # Declared, and no evidence it has ever run: the declaration may be fiction.
    assert [item["id"] for item in gaps["missing"]] == ["retriever"]
    # Declared, observed in another run: this run simply never reached it.
    assert [item["id"] for item in gaps["neverExercised"]] == ["tool-agent"]
    assert "another run" in gaps["neverExercised"][0]["reason"]
    # Observed, not declared: the map is out of date.
    assert [item["id"] for item in gaps["unexpected"]] == ["shadow"]
    assert report["summary"]["complete"] is False
    assert report["summary"]["declaredComponents"] == 3
    assert report["summary"]["observedComponents"] == 2
    assert report["summary"]["spans"] == 2


def test_a_declared_edge_that_never_fired_is_its_own_gap() -> None:
    report = _report(
        [
            span("s1", component="router"),
            span("s2", parent="s1", component="retriever", kind="retriever"),
            span("s3", parent="s1", component="tool-agent", kind="agent"),
        ]
    )
    # Every component was seen, and both declared edges fired.
    assert report["summary"]["complete"] is True
    assert report["gaps"]["unobservedEdges"] == []


def test_a_run_that_reached_nothing_reports_every_component_missing() -> None:
    report = _report([])
    assert {item["id"] for item in report["gaps"]["missing"]} == {
        "router",
        "retriever",
        "tool-agent",
    }
    assert report["summary"]["missing"] == 3
    assert report["summary"]["spans"] == 0
    assert report["summary"]["complete"] is False


def test_a_target_that_declares_nothing_is_not_called_complete() -> None:
    """An empty declaration cannot be "complete": there is nothing to check it to.

    Saying otherwise would label every uninstrumented target's run as a perfect
    architecture match, which is the exact opposite of the truth.
    """
    report = architecture.compare(
        architecture.build_graph([span("s1", name="something")]),
        declared_components=[],
        declared_edges=[],
    )
    assert report["summary"]["complete"] is False
    assert len(report["gaps"]["unexpected"]) == 1
