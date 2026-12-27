"""Typed, prefixed ULIDs.

TraceLab ids are `<prefix>_<ulid>`: sortable by creation time, readable in logs
and support tickets, and generatable by a client so ingest retries are idempotent
(ADR-0007). The prefix is validated at every trust boundary.
"""

from __future__ import annotations

import os
import time
from typing import Final

_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32
_ENCODED_LEN: Final = 26

PREFIXES: Final = frozenset(
    {
        "org",
        "wsp",
        "prj",
        "key",
        "tgt",
        "dts",
        "dsv",
        "dti",
        "run",
        "res",
        "scr",
        "fnd",
        "aud",
    }
)


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def ulid() -> str:
    """Return a 26-character Crockford-base32 ULID."""
    timestamp_ms = int(time.time() * 1000)
    randomness = int.from_bytes(os.urandom(10), "big")
    return _encode(timestamp_ms, 10) + _encode(randomness, 16)


def new_id(prefix: str) -> str:
    """Return `<prefix>_<ulid>`. Raises on an unknown prefix."""
    if prefix not in PREFIXES:
        raise ValueError(f"unknown id prefix: {prefix}")
    return f"{prefix}_{ulid()}"


def is_valid(value: str, prefix: str | None = None) -> bool:
    """Cheap structural validation, used on paths and payloads."""
    if not isinstance(value, str):
        return False
    head, sep, body = value.partition("_")
    if not sep or len(body) != _ENCODED_LEN:
        return False
    if any(ch not in _ALPHABET for ch in body):
        return False
    if prefix is not None:
        return head == prefix
    return head in PREFIXES
