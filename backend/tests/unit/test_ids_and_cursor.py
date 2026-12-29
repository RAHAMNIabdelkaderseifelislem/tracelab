from __future__ import annotations

import pytest
from tracelab_core.clock import now_iso, parse_iso, to_iso
from tracelab_core.ids import is_valid, new_id

from tracelab_server.telemetry.service import decode_cursor, encode_cursor


def test_ids_are_prefixed_and_structural() -> None:
    trace_id = new_id("trc")
    assert trace_id.startswith("trc_")
    assert is_valid(trace_id, "trc")
    assert not is_valid(trace_id, "spn")
    assert not is_valid("nonsense")


def test_unknown_prefix_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        new_id("nope")


def test_cursor_round_trips_and_rejects_junk() -> None:
    cursor = encode_cursor("2026-12-27T10:00:00.000Z", "trc_1")
    assert decode_cursor(cursor) == ("2026-12-27T10:00:00.000Z", "trc_1")
    assert decode_cursor("not-a-cursor!!") is None


def test_timestamps_are_millisecond_utc() -> None:
    assert parse_iso("2026-12-27T10:00:00Z") == parse_iso("2026-12-27T10:00:00.000Z")
    assert to_iso(parse_iso("2026-12-27T10:00:00Z")) == "2026-12-27T10:00:00.000Z"
    assert now_iso().endswith("Z")
