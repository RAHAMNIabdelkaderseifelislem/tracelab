"""Ids are the contract that makes ingest retries idempotent (ADR-0007)."""

from __future__ import annotations

import re

import pytest

from tracelab.core.ids import PREFIXES, is_valid, new_id, ulid


def test_ulid_shape_and_time_ordering() -> None:
    assert len(ulid()) == 26
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", ulid())


def test_ulids_sort_by_creation_millisecond(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ordering is guaranteed at millisecond resolution, not within a millisecond."""
    monkeypatch.setattr("tracelab.core.ids.time.time", lambda: 1_700_000_000.000)
    earlier = ulid()
    monkeypatch.setattr("tracelab.core.ids.time.time", lambda: 1_700_000_001.000)
    later = ulid()
    assert later > earlier
    # Same millisecond: the timestamp prefix is shared, the tail is random.
    monkeypatch.setattr("tracelab.core.ids.time.time", lambda: 1_700_000_000.000)
    assert ulid()[:10] == earlier[:10]


def test_new_id_uses_the_prefix() -> None:
    identifier = new_id("run")
    assert identifier.startswith("run_")
    assert is_valid(identifier, "run")
    assert not is_valid(identifier, "trc")


@pytest.mark.parametrize("prefix", sorted(PREFIXES))
def test_every_declared_prefix_round_trips(prefix: str) -> None:
    assert is_valid(new_id(prefix), prefix)


def test_unknown_prefix_is_rejected() -> None:
    with pytest.raises(ValueError):
        new_id("nope")


@pytest.mark.parametrize(
    "value",
    ["", "run", "run_", "run_short", "nope_0123456789abcdefghijklmnop", "run_" + "U" * 26],
)
def test_invalid_ids_are_rejected(value: str) -> None:
    assert not is_valid(value)
