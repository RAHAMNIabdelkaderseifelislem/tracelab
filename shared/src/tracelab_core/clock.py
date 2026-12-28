"""Time helpers.

Every timestamp that leaves this service is an ISO-8601 UTC string with
millisecond precision and a ``Z`` suffix, because that is what the TypeScript
implementation emits and the parity harness compares the two literally.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def now() -> datetime:
    return datetime.now(tz=UTC)


def now_iso() -> str:
    return to_iso(now())


def to_iso(value: datetime) -> str:
    """Format as ``YYYY-MM-DDTHH:MM:SS.mmmZ``, dropping sub-millisecond noise."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 string into an aware UTC datetime.

    ``Z`` is not accepted by :meth:`datetime.fromisoformat` before Python 3.11
    for every shape, so it is normalised first. Raises ``ValueError`` on junk,
    which callers translate into a 400.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def iso_add_hours(value: datetime, hours: float) -> datetime:
    return value + timedelta(hours=hours)
