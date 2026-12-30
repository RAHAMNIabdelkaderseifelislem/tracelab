"""W3C traceparent: what we emit, and what we refuse to read.

The header is the only exact link between a test case and the spans a target
records for it, so the rules are pinned rather than trusted: a version we do not
speak, a zero id, or a truncated id must fail visibly instead of matching against
the wrong trace (or against nothing, which is worse, because it looks like an
uninstrumented target).
"""

from __future__ import annotations

import pytest

from tracelab_server.core import traceparent

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT = "00f067aa0ba902b7"


def test_a_generated_header_parses_back_to_its_ids() -> None:
    trace_id, parent_id = traceparent.new_ids()
    header = traceparent.format_traceparent(trace_id, parent_id)
    assert traceparent.parse_traceparent(header) == (trace_id, parent_id, True)
    assert header.startswith("00-")
    assert traceparent.trace_id_of(header) == trace_id


def test_generated_ids_look_like_w3c_ids() -> None:
    for _ in range(50):
        trace_id, parent_id = traceparent.new_ids()
        assert len(trace_id) == 32 and int(trace_id, 16) > 0
        assert len(parent_id) == 16 and int(parent_id, 16) > 0


def test_the_sampled_flag_is_set_because_we_store_what_we_receive() -> None:
    header = traceparent.format_traceparent(TRACE, PARENT)
    assert header.endswith("-01")
    assert traceparent.parse_traceparent(header)[2] is True
    assert traceparent.parse_traceparent(header[:-2] + "00")[2] is False


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7",  # no flags
        "01-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",  # version we do not speak
        "00-4bf92f3577b34da6a3ce929d0e0e47-00f067aa0ba902b7-01",  # short trace id
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",  # all-zero trace id
        "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01",  # all-zero parent id
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-0z",  # not hex
        "garbage",
    ],
)
def test_what_we_refuse_to_read(value: str | None) -> None:
    assert traceparent.parse_traceparent(value) is None
    assert traceparent.trace_id_of(value) is None


def test_uppercase_hex_is_accepted_and_normalised() -> None:
    parsed = traceparent.parse_traceparent(f"00-{TRACE.upper()}-{PARENT.upper()}-01")
    assert parsed == (TRACE, PARENT, True)


@pytest.mark.parametrize(
    ("trace_id", "parent_id"),
    [
        ("", PARENT),
        (TRACE[:-1], PARENT),
        ("0" * 32, PARENT),
        (TRACE, "0" * 16),
        (TRACE, PARENT[:-2]),
    ],
)
def test_building_a_header_from_a_bad_id_raises(trace_id: str, parent_id: str) -> None:
    with pytest.raises(ValueError):
        traceparent.format_traceparent(trace_id, parent_id)
