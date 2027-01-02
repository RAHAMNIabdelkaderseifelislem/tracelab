"""Password hashing for member login (v0.8.0, M16).

PBKDF2-HMAC-SHA256 with a per-password salt and a work factor in line with
current OWASP guidance. The stored string is self-describing
(``pbkdf2_sha256$iterations$salt$digest``, base64 bodies) so the iteration
count can rise later without a flag day: verification reads the count from
the stored string, not from a constant.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

_ALGORITHM = "pbkdf2_sha256"
#: OWASP's current PBKDF2-HMAC-SHA256 work factor (Password Storage Cheat
#: Sheet, 2023). Raised from 210,000 in the v0.9.0 hardening pass; stored
#: hashes carry their own count, so old passwords keep verifying and are
#: upgraded transparently at next login (:func:`needs_rehash`).
_ITERATIONS = 600_000
_SALT_BYTES = 16
_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash a password for storage. The plaintext is never retained."""
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _ITERATIONS, dklen=_DKLEN
    )
    return "$".join(
        [
            _ALGORITHM,
            str(_ITERATIONS),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check of a password against a stored hash string."""
    try:
        algorithm, iterations, salt_b64, digest_b64 = stored.split("$", 3)
        if algorithm != _ALGORITHM:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            int(iterations),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def iteration_count(stored: str) -> int | None:
    """The work factor embedded in a stored hash, or None if unparseable."""
    try:
        algorithm, iterations, _salt, _digest = stored.split("$", 3)
        if algorithm != _ALGORITHM:
            return None
        return int(iterations)
    except (ValueError, TypeError):
        return None


def needs_rehash(stored: str) -> bool:
    """True when a verified hash should be upgraded to the current work factor."""
    count = iteration_count(stored)
    return count is None or count < _ITERATIONS
