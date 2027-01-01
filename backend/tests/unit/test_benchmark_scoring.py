"""Benchmark scoring + frozen corpus invariants (pure, no server)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "benchmark"))

import corpus  # noqa: E402
import scoring  # noqa: E402

EXPECTED_FAULTS = {
    "none",
    "hallucinate",
    "drop_tool",
    "bad_retrieval",
    "slow",
    "flaky",
    "timeout",
    "bad_json",
    "auth",
    "loop",
    "bad_tool_args",
    "tool_error",
    "no_documents",
    "guardrail",
    "rate_limit",
    "empty_response",
}


def test_corpus_is_the_frozen_fault_set() -> None:
    assert set(corpus.FAULTS) == EXPECTED_FAULTS
    assert set(corpus.FAULT_ORDER) == EXPECTED_FAULTS
    assert corpus.FAULT_ORDER[0] == "none"  # control first


def test_corpus_splits_partition_the_golden_items() -> None:
    assert sorted(corpus.TUNE_ITEMS + corpus.HELDOUT_ITEMS) == [0, 1, 2, 3, 4, 5]
    for expectation in corpus.FAULTS.values():
        if isinstance(expectation.affected, tuple):
            assert set(expectation.affected) <= set(corpus.ALL_ITEMS)


def test_hits_top1_top3_and_component() -> None:
    ranked = [["loop", "order-agent"], ["slow", "writer"]]
    hits = scoring._hits(ranked, "loop", "order-agent")
    assert hits == {"top1_kind": True, "top3_kind": True, "top1_component": True}
    hits = scoring._hits(ranked, "slow", "writer")
    assert hits["top1_kind"] is False  # ranked second
    assert hits["top3_kind"] is True
    assert hits["top1_component"] is False  # component follows the top finding


def test_hits_component_not_applicable_when_kind_only() -> None:
    hits = scoring._hits([["slow", "router"]], "slow", None)
    assert hits["top1_kind"] is True
    assert hits["top1_component"] is None


def _record(
    fault: str,
    item: int,
    role: str,
    rules: list[list[Any]],
    model: list[list[Any]] | None = None,
) -> dict[str, Any]:
    return {
        "fault": fault,
        "item": item,
        "split": "heldout" if item in corpus.HELDOUT_ITEMS else "tune",
        "role": role,
        "verdict": "diagnosed" if rules else "passing",
        "ranked": {
            "rules": rules,
            "model": model,
            "both": (rules + model) if model is not None else None,
        },
    }


def test_aggregate_rules_only_and_model_unavailable() -> None:
    records = [
        _record("loop", 3, "affected", [["loop", "order-agent"]]),
        _record("loop", 4, "affected", [["slow", "router"], ["loop", "order-agent"]]),
        _record("none", 5, "control", []),
        _record("none", 2, "control", [["wrong_answer", "writer"]]),  # false positive
    ]
    results = scoring.aggregate(records)
    assert results["model_available"] is False
    assert results["overall"]["model"] == "unavailable"
    assert results["overall"]["both"] == "unavailable"

    rules_all = results["overall"]["rules"]["all"]
    assert rules_all["n"] == 2
    assert rules_all["top1_kind"] == 0.5
    assert rules_all["top3_kind"] == 1.0
    assert rules_all["top1_component"] == 0.5
    # Held-out split sees only item 4 (top-3 hit, no top-1 hit).
    assert results["overall"]["rules"]["heldout"]["n"] == 1
    assert results["overall"]["rules"]["heldout"]["top1_kind"] == 0.0
    assert results["overall"]["rules"]["tune"]["top1_kind"] == 1.0
    # One of two controls produced a finding.
    assert results["overall"]["rules"]["false_positive_rate"]["all"] == 0.5
    assert results["faults"]["loop"]["false_positives_rules"] == {"tune": 0, "heldout": 0, "all": 0}


def test_aggregate_with_model_mode() -> None:
    records = [
        _record("loop", 3, "affected", [], model=[["loop", "order-agent"]]),
        _record("none", 0, "control", [], model=[]),
    ]
    results = scoring.aggregate(records)
    assert results["model_available"] is True
    assert results["overall"]["model"]["all"]["top1_kind"] == 1.0
    assert results["overall"]["rules"]["all"]["top1_kind"] == 0.0
    assert results["overall"]["both"]["all"]["top1_kind"] == 1.0
    assert results["overall"]["both"]["false_positive_rate"]["all"] == 0.0


def test_render_markdown_reports_unavailable_model() -> None:
    results = scoring.aggregate([_record("none", 0, "control", [])])
    text = scoring.render_markdown(results, {"generated_at": "now", "git_sha": "abc"})
    assert "unavailable" in text
    assert "| none |" in text
