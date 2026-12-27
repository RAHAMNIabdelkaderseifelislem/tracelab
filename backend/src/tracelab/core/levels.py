"""Observability levels.

The level is the product's honesty contract: it states what TraceLab could
actually observe about a run, and every unavailable metric or unattributable
finding must cite it. A level is never inferred from what a user claims; it is
measured from what came back (see `targets/service.detect_level`).

L0  black box      input, output, status, latency
L1  response meta  tool calls, usage, intermediate steps returned by the API
L2  instrumented   OpenTelemetry spans from inside the target
"""

from __future__ import annotations

from typing import Final

LEVELS: Final = ("L0", "L1", "L2")

DESCRIPTIONS: Final = {
    "L0": "Black box: input, output, status and latency only.",
    "L1": "Response metadata: tool calls, token usage and intermediate steps returned by the "
    "target.",
    "L2": "Instrumented: OpenTelemetry spans emitted from inside the target.",
}


def rank(level: str) -> int:
    try:
        return LEVELS.index(level)
    except ValueError as exc:  # pragma: no cover - guarded by schema validation
        raise ValueError(f"unknown observability level: {level}") from exc


def lowest(levels: list[str]) -> str:
    """The level a whole run can honestly claim: the weakest case in it."""
    if not levels:
        return "L0"
    return LEVELS[min(rank(level) for level in levels)]


def describe(level: str) -> str:
    return DESCRIPTIONS.get(level, DESCRIPTIONS["L0"])


def supports(level: str, required: str) -> bool:
    return rank(level) >= rank(required)
