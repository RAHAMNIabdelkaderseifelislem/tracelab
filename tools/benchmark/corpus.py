"""Frozen fault-injection corpus for the v0.7.0 benchmark.

Committed before the gate exists (roadmap risk mitigation): the expected
labels below are the ground truth the benchmark is measured against, and
the held-out split was fixed here, before any numbers were produced. Do
not edit expectations to match results — a miss is a finding about the
diagnosis engine, not about this file. If the demo agent's routing or the
taxonomy changes, that is a deliberate, reviewed corpus revision.

Items are indexes into ``examples/demo-agent/golden.jsonl``:

    0 refunds   (policy lane)    3 A-1001   (order lane)
    1 shipping  (policy lane)    4 A-9999   (order lane)
    2 pricing   (policy lane)    5 bitcoin  (general lane)

Splits: tune = (0, 1, 3), held-out = (2, 4, 5). Headline numbers are the
held-out ones. No analyzer tuning is done against held-out results in
this release.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Golden item indexes used for tuning-time inspection.
TUNE_ITEMS: tuple[int, ...] = (0, 1, 3)
#: Golden item indexes held out from any tuning.
HELDOUT_ITEMS: tuple[int, ...] = (2, 4, 5)

#: Faults whose runs emit spans worth replaying into ingestion before
#: diagnosis (transport faults fail before the agent runs). Mirrors the
#: v0.6.0 done-when suite.
SPAN_FAULTS: frozenset[str] = frozenset(
    {
        "none",
        "loop",
        "bad_tool_args",
        "tool_error",
        "no_documents",
        "guardrail",
        "hallucinate",
        "drop_tool",
        "bad_retrieval",
        "slow",
    }
)

ALL_ITEMS: tuple[int, ...] = (0, 1, 2, 3, 4, 5)


@dataclass(frozen=True)
class FaultExpectation:
    """Ground truth for one injected fault."""

    fault: str
    #: Expected top finding kind; ``None`` for the clean control.
    kind: str | None
    #: Expected suspect component of the top finding; ``None`` means the
    #: fault is scored on kind only (``slow`` is path-wide: the analyzer
    #: names the slowest span, which is not a fixed component).
    component: str | None
    #: Golden item indexes the fault can affect. ``"observed"`` (flaky)
    #: means: whichever cases actually error with the fault's signature.
    affected: tuple[int, ...] | str


#: Boundary components come from ``diagnosis/taxonomy.py`` KindSpec;
#: execution components are the span ``component_id`` the demo declares
#: for the defective component.
FAULTS: dict[str, FaultExpectation] = {
    e.fault: e
    for e in (
        FaultExpectation("none", None, None, ()),
        FaultExpectation("hallucinate", "wrong_answer", "writer", (0,)),
        FaultExpectation("drop_tool", "missing_tool_call", "order-agent", (3, 4)),
        FaultExpectation("bad_retrieval", "retrieval_miss", "retriever", (0, 2)),
        FaultExpectation("slow", "slow", None, ALL_ITEMS),
        FaultExpectation("flaky", "server_error", "target.server", "observed"),
        FaultExpectation("timeout", "timeout", "target.timeout", ALL_ITEMS),
        FaultExpectation("bad_json", "invalid_json", "target.contract.json", ALL_ITEMS),
        FaultExpectation("auth", "auth_failed", "target.auth", ALL_ITEMS),
        FaultExpectation("loop", "loop", "order-agent", (3, 4)),
        FaultExpectation("bad_tool_args", "bad_tool_arguments", "order-agent", (3,)),
        FaultExpectation("tool_error", "tool_exception", "order-agent", (3, 4)),
        FaultExpectation("no_documents", "empty_retrieval", "retriever", (0, 1, 2)),
        FaultExpectation("guardrail", "guardrail_block", "writer", (0, 1, 2)),
        FaultExpectation("rate_limit", "rate_limited", "target.rate_limit", ALL_ITEMS),
        FaultExpectation("empty_response", "empty_response", "target.response", ALL_ITEMS),
    )
}

#: Faults in benchmark run order: control first, then alphabetical.
FAULT_ORDER: tuple[str, ...] = ("none",) + tuple(sorted(f for f in FAULTS if f != "none"))

MODE_RULES = "rules"
MODE_MODEL = "model"
MODE_BOTH = "both"
MODES: tuple[str, ...] = (MODE_RULES, MODE_MODEL, MODE_BOTH)
