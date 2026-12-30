"""W3C ``traceparent``: the header that lets a target's spans join our test case.

Why this exists
---------------
A black-box run asks somebody else's system a question and gets an answer. Without
a shared identifier there is no way to connect the answer to whatever the target
recorded while producing it, so "instrumented" would mean "we hope the timestamps
line up". The W3C Trace Context header is the standard way to say *this request
belongs to trace X*: TraceLab mints a trace id per case attempt, sends it as
``traceparent``, and any OpenTelemetry-instrumented target that propagates context
will hang its own spans off that trace. Those spans arrive at
``/v1/ingest/otlp/v1/traces`` and the join is by id, which is exact.

The header is validated on the way out *and* on the way back in, because it is
read back from the target's spans: a malformed id is refused rather than stored
and silently matched against nothing.

Format (W3C Trace Context, level 1)::

    traceparent: 00-<32 hex trace id>-<16 hex parent id>-<2 hex flags>

Version ``00`` is the only one this release emits or accepts. All-zero ids are
invalid per the specification, and are rejected — a zero trace id is what a
half-configured SDK produces, and matching on it would join unrelated runs.
"""

from __future__ import annotations

import re
import secrets
from typing import Final

VERSION: Final = "00"
#: Sampled flag. TraceLab stores every span it receives, so every trace it starts
#: is worth sampling: an unsampled run would be a run whose evidence is missing.
FLAGS_SAMPLED: Final = "01"

_HEADER = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_ZERO_TRACE = "0" * 32
_ZERO_SPAN = "0" * 16


def new_ids() -> tuple[str, str]:
    """A fresh (trace_id, parent_span_id) pair, as lowercase hex."""
    return secrets.token_hex(16), secrets.token_hex(8)


def format_traceparent(trace_id: str, parent_id: str, *, sampled: bool = True) -> str:
    """Build the header value. Validates rather than trusting its inputs."""
    trace_id = trace_id.strip().lower()
    parent_id = parent_id.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{32}", trace_id) or trace_id == _ZERO_TRACE:
        raise ValueError(f"{trace_id!r} is not a valid 32-hex trace id")
    if not re.fullmatch(r"[0-9a-f]{16}", parent_id) or parent_id == _ZERO_SPAN:
        raise ValueError(f"{parent_id!r} is not a valid 16-hex span id")
    return f"{VERSION}-{trace_id}-{parent_id}-{FLAGS_SAMPLED if sampled else '00'}"


def parse_traceparent(value: str | None) -> tuple[str, str, bool] | None:
    """Read a header value back. ``None`` when it is absent or invalid.

    Returns ``(trace_id, parent_id, sampled)``. Nothing here raises: a target
    echoing back a malformed header is a target with a broken instrumentor, and
    the honest response is "no correlation", not a 500 in the ingest path.
    """
    if not value:
        return None
    match = _HEADER.match(value.strip().lower())
    if match is None:
        return None
    version, trace_id, parent_id, flags = match.groups()
    if version != VERSION:
        # Level 1 says a higher version may be parsed best-effort; we do not, so
        # that a future format change fails visibly instead of half-working.
        return None
    if trace_id == _ZERO_TRACE or parent_id == _ZERO_SPAN:
        return None
    try:
        sampled = bool(int(flags, 16) & 0x01)
    except ValueError:  # pragma: no cover - the regex already guarantees hex
        return None
    return trace_id, parent_id, sampled


def trace_id_of(value: str | None) -> str | None:
    """Just the trace id, which is all the join needs."""
    parsed = parse_traceparent(value)
    return parsed[0] if parsed else None
