"""The level machinery: a run can only claim the weakest level it actually saw."""

from __future__ import annotations

import pytest

from tracelab.core.levels import describe, lowest, rank, supports


def test_lowest_picks_the_weakest_observation() -> None:
    assert lowest(["L1", "L0", "L1"]) == "L0"
    assert lowest(["L1", "L1"]) == "L1"
    assert lowest(["L2", "L1"]) == "L1"
    assert lowest([]) == "L0"


def test_rank_ordering_and_support() -> None:
    assert rank("L0") < rank("L1") < rank("L2")
    assert supports("L1", "L0")
    assert not supports("L0", "L1")
    assert "OpenTelemetry" in describe("L2")


def test_unknown_level_raises() -> None:
    with pytest.raises(ValueError):
        rank("L9")
