"""The only source of wall-clock time in the codebase.

Everything that needs "now" takes it from here so tests can freeze time and the
deterministic evaluation path never reads the clock directly (PP-8).
"""

from __future__ import annotations

from datetime import UTC, datetime


def now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    """Canonical ISO-8601 with a `Z` suffix, always UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
