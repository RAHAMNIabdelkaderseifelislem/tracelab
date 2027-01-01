"""Typed, prefixed ids.

TraceLab ids are ``<prefix>_<ulid>``: sortable by creation time, readable in logs
and support tickets, and generatable by a client so ingest retries are
idempotent (ADR-0007). The prefix is validated at every trust boundary.

This mirrors ``packages/core/src/ids.ts``. The Python service *accepts* client
ids unchanged, so the alphabet only has to be well-formed, not identical.
"""

from __future__ import annotations

import os
import time
from typing import Final

_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32
_ENCODED_LEN: Final = 26

PREFIXES: Final = frozenset(
    {
        # v0.2.0
        "org",
        "wsp",
        "prj",
        "key",
        "trc",
        "spn",
        "scr",
        "job",
        # v0.3.0 evaluation spine. ``tgtv``/``dsv`` are version rows and get their
        # own prefix so an id in a log says what it is without a join.
        "cred",
        "tgt",
        "tgtv",
        "dst",
        "dsv",
        "dit",
        "evr",
        "rca",
        "csc",
        # v0.5.0 calibration labels.
        "hlb",
        # v0.6.0 failure diagnosis: diagnoses, their findings, their evidence.
        "diag",
        "diaf",
        "diae",
        # v0.7.0 baselines and the prompt/config registry.
        "bsl",
        "prm",
        "prmv",
        "pal",
        "cfgv",
        # v0.8.0 members, sessions, audit events, retention policies.
        "mem",
        "ses",
        "aud",
        "ret",
        # v0.8.1 alert rules and their webhook deliveries.
        "alr",
        "ald",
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
    return _encode(int(time.time() * 1000), 10) + _encode(int.from_bytes(os.urandom(10), "big"), 16)


def new_id(prefix: str) -> str:
    """Return ``<prefix>_<ulid>``. Raises on an unknown prefix."""
    if prefix not in PREFIXES:
        raise ValueError(f"unknown id prefix: {prefix}")
    return f"{prefix}_{ulid()}"


def is_valid(value: object, prefix: str | None = None) -> bool:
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
    return True
