"""Retrieval metrics, duplicate detection, splits and catalog fingerprints.

The four release blockers of v0.3.0 that are pure functions, tested as pure
functions: a retrieval score, a deduplicated import, a seeded split, a fingerprint.
"""

from __future__ import annotations

import pytest

from tracelab_server.datasets.service import ParsedItem, assign_splits, dedupe
from tracelab_server.evaluation import metrics


def case(**overrides: object) -> metrics.CaseView:
    base: dict[str, object] = {
        "output": "Refunds are available within 30 days of purchase.",
        "output_text": "Refunds are available within 30 days of purchase.",
        "expected_output": "Refunds are available within 30 days.",
        "expected_tools": [],
        "expected_facts": [],
        "tool_calls": [],
        "usage": None,
        "cost_usd": None,
        "latency_ms": 100.0,
        "steps": None,
        "status": "succeeded",
        "error_class": None,
        "tags": [],
        "level": "L1",
        "context": (),
        "expected_context": (),
    }
    base.update(overrides)
    return metrics.CaseView(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Retrieval metrics (PR-M07-03)
# ---------------------------------------------------------------------------


def test_precision_counts_only_the_relevant_retrieved_documents() -> None:
    outcome = metrics.evaluate(
        "retrieval.context_precision",
        case(
            context=("Refunds are available within 30 days.", "Our office is in Tlemcen."),
            expected_context=("Refunds are available within 30 days.",),
        ),
    )
    assert outcome.value == pytest.approx(0.5)
    assert outcome.passed is False
    assert "1/2" in (outcome.reason or "")


def test_recall_names_the_document_that_was_missed() -> None:
    outcome = metrics.evaluate(
        "retrieval.context_recall",
        case(
            context=("Refunds are available within 30 days.",),
            expected_context=(
                "Refunds are available within 30 days.",
                "Orders ship from Rotterdam.",
            ),
        ),
    )
    assert outcome.value == pytest.approx(0.5)
    assert "Rotterdam" in (outcome.reason or "")


def test_a_chunk_containing_the_expected_snippet_counts_as_retrieved() -> None:
    """Retrievers return chunks, not sentences; substring matching in both directions
    is what stops a correct retrieval being scored as a miss."""
    outcome = metrics.evaluate(
        "retrieval.context_recall",
        case(
            context=("Policy 4.2 — Refunds are available within 30 days of purchase, see §5.",),
            expected_context=("Refunds are available within 30 days",),
        ),
    )
    assert outcome.value == 1.0


def test_retrieval_is_unavailable_when_the_target_reveals_no_context() -> None:
    hidden = metrics.evaluate(
        "retrieval.context_precision",
        case(context=(), expected_context=("Refunds are available within 30 days.",)),
    )
    assert hidden.value is None
    assert "contextPath" in (hidden.unavailable_reason or "")

    no_expectation = metrics.evaluate(
        "retrieval.context_recall", case(context=("something",), expected_context=())
    )
    assert no_expectation.value is None
    assert "expectedContext" in (no_expectation.unavailable_reason or "")


def test_the_retrieval_metrics_declare_what_they_need() -> None:
    catalogue = {entry["id"]: entry for entry in metrics.describe()}
    for metric in ("retrieval.context_precision", "retrieval.context_recall"):
        assert catalogue[metric]["requiresContext"] is True
        assert catalogue[metric]["requiresExpected"] is True
    assert catalogue["judge.groundedness"]["kind"] == "model_graded"
    assert catalogue["judge.groundedness"]["requiresContext"] is True
    # And the ones that do not need context say so, so a UI does not ask for it.
    assert catalogue["status.ok"]["requiresContext"] is False


# ---------------------------------------------------------------------------
# Duplicate detection (PR-M08-08)
# ---------------------------------------------------------------------------


def item(line: int, question: str = "q", answer: str = "a") -> ParsedItem:
    return ParsedItem(
        line_no=line,
        input=question,
        expected_output=answer,
        expected_tools=[],
        expected_facts=[],
        tags=[],
        external_id=None,
    )


def test_duplicates_are_dropped_and_named() -> None:
    kept, report = dedupe([item(1), item(2), item(3)])
    assert [row.line_no for row in kept] == [1]
    assert report["duplicateCount"] == 2
    assert report["duplicates"] == [
        {"line": 2, "duplicateOf": 1},
        {"line": 3, "duplicateOf": 1},
    ]


def test_distinct_items_are_all_kept() -> None:
    kept, report = dedupe([item(1, "a"), item(2, "b")])
    assert len(kept) == 2
    assert report["duplicateCount"] == 0


# ---------------------------------------------------------------------------
# Splits (PR-M08-06)
# ---------------------------------------------------------------------------


class FakeItem:
    def __init__(self, line: int) -> None:
        self.line_no = line
        self.content_hash = f"{line:064x}"
        self.split: str | None = None


class FakeVersion:
    def __init__(self) -> None:
        self.id = "dsv_test"
        self.split_config: dict | None = None


class FakeResult:
    def __init__(self, rows: list[FakeItem]) -> None:
        self._rows = rows

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)


class FakeSession:
    """Just enough session for ``assign_splits``: one scalar query, no database."""

    def __init__(self, rows: list[FakeItem]) -> None:
        self.rows = rows
        self.flushed = 0

    def scalars(self, _query: object) -> FakeResult:
        return FakeResult(self.rows)

    def flush(self) -> None:
        self.flushed += 1


def test_split_assignment_is_deterministic_for_a_seed_and_independent_of_order() -> None:
    rows_a = [FakeItem(index) for index in range(1, 201)]
    rows_b = list(reversed([FakeItem(index) for index in range(1, 201)]))
    config = {
        "seed": 7,
        "splits": [{"name": "dev", "weight": 0.7}, {"name": "holdout", "weight": 0.3}],
    }

    assign_splits(FakeSession(rows_a), FakeVersion(), seed=7, splits=config["splits"])
    assign_splits(FakeSession(rows_b), FakeVersion(), seed=7, splits=config["splits"])

    by_line_a = {row.line_no: row.split for row in rows_a}
    by_line_b = {row.line_no: row.split for row in rows_b}
    assert by_line_a == by_line_b
    # And both splits are populated at roughly the configured weight.
    counts = {
        name: sum(1 for value in by_line_a.values() if value == name) for name in ("dev", "holdout")
    }
    assert 100 < counts["dev"] < 180
    assert 20 < counts["holdout"] < 100


def test_a_different_seed_reassigns_some_items() -> None:
    rows = [FakeItem(index) for index in range(1, 301)]
    splits = [{"name": "dev", "weight": 0.5}, {"name": "holdout", "weight": 0.5}]
    assign_splits(FakeSession(rows), FakeVersion(), seed=1, splits=splits)
    first = {row.line_no: row.split for row in rows}
    assign_splits(FakeSession(rows), FakeVersion(), seed=2, splits=splits)
    second = {row.line_no: row.split for row in rows}
    assert first != second


def test_assign_splits_rejects_names_it_cannot_explain() -> None:
    from tracelab_server.core.errors import ApiError

    with pytest.raises(ApiError):
        assign_splits(
            FakeSession([FakeItem(1)]),
            FakeVersion(),
            seed=1,
            splits=[{"name": "whatever", "weight": 1.0}],
        )


# ---------------------------------------------------------------------------
# Catalog fingerprint (PR-M07-01)
# ---------------------------------------------------------------------------


def test_the_fingerprint_covers_the_implementation_not_just_the_name() -> None:
    spec = metrics.get("output.exact")
    assert spec is not None
    fingerprint = metrics.spec_fingerprint(spec)
    assert len(fingerprint) == 64
    # Same spec, same fingerprint: publishing twice must be a no-op, not a conflict.
    assert metrics.spec_fingerprint(spec) == fingerprint

    # A different implementation of the same id and version is a different
    # fingerprint — which is the whole point of pinning.
    other = metrics.MetricSpec(
        id=spec.id,
        summary=spec.summary,
        kind=spec.kind,
        evaluate=lambda view, params: metrics.Outcome.measured(0.0),
        requires_expected=spec.requires_expected,
        requires_level=spec.requires_level,
    )
    assert metrics.spec_fingerprint(other) != fingerprint


def test_every_registered_metric_has_a_fingerprint() -> None:
    for spec in metrics.REGISTRY.values():
        assert len(metrics.spec_fingerprint(spec)) == 64
