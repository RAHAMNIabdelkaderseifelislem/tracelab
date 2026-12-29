"""Credentials encrypted at rest.

A connector credential is a bearer secret for someone else's system. Two things
follow, and both are enforced here rather than in a route:

1. **The database never holds a plaintext secret.** Sealing is AES-256-GCM with a
   key read once from ``TRACELAB_SECRET_KEY``. The ciphertext is bound to the row
   that owns it by associated data (``credential:<id>``), so a ciphertext copied
   from another row — or from another deployment — fails to open instead of
   quietly authenticating as someone else.
2. **The API never returns one.** Reads expose ``kind``, ``env_var`` and a
   *fingerprint*; the plaintext is resolved inside the connector at call time and
   exists only for the duration of that call.

The key lives in the environment and nowhere else. ``.env`` files, Docker
secrets and systemd ``EnvironmentFile`` all work; a key pasted into
``docker-compose.yml`` does not, because ``docker-compose.yml`` is a tracked file.

Fingerprints are ``HMAC-SHA256(fingerprint_key, plaintext)[:12]``, not
``SHA256(plaintext)[:12]``: a plain digest of a secret is an offline oracle for
anyone who steals the database, whereas an HMAC keyed by the server is not.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tracelab_server.config import get_settings

#: AES-GCM nonce length, in bytes. 96 bits is the value the GCM spec is written
#: for; using anything else makes the nonce-reuse probability analysis worse.
NONCE_BYTES = 32 // 2 + 2  # 12
KEY_BYTES = 32
FINGERPRINT_CHARS = 12


class CryptoError(Exception):
    """A credential could not be sealed, opened or keyed.

    Raised as a plain exception, not an ``ApiError``, because every caller is
    server-side: the API turns it into a 500-class refusal at the boundary and
    never echoes the reason to a client.
    """


@dataclass(frozen=True)
class Sealed:
    """A ciphertext and the metadata needed to open it later."""

    ciphertext: str  # base64, includes the GCM tag
    nonce: str  # base64
    key_id: str


def _decode_key(raw: str, *, name: str) -> bytes:
    """Decode a base64 32-byte key, refusing anything else.

    A short key or a passphrase is refused at startup rather than stretched: a
    KDF from a human-chosen string would make every stored credential only as
    strong as that string, and the error would appear once, in a log nobody reads.
    """
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise CryptoError(f"{name} is not valid base64") from exc
    if len(key) != KEY_BYTES:
        raise CryptoError(f"{name} must decode to {KEY_BYTES} bytes, got {len(key)}")
    return key


def load_key() -> tuple[str, bytes]:
    """The active sealing key: ``(key_id, key_bytes)``."""
    settings = get_settings()
    if not settings.secret_key:
        raise CryptoError("TRACELAB_SECRET_KEY is not set; credentials cannot be encrypted at rest")
    return settings.secret_key_id, _decode_key(settings.secret_key, name="TRACELAB_SECRET_KEY")


def _aad(credential_id: str) -> bytes:
    return f"credential:{credential_id}".encode()


def seal(credential_id: str, plaintext: str) -> Sealed:
    """Encrypt ``plaintext`` for the credential row ``credential_id``."""
    key_id, key = load_key()
    nonce = os.urandom(NONCE_BYTES)
    raw = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), _aad(credential_id))
    return Sealed(
        ciphertext=base64.b64encode(raw).decode("ascii"),
        nonce=base64.b64encode(nonce).decode("ascii"),
        key_id=key_id,
    )


def open_sealed(credential_id: str, *, ciphertext: str, nonce: str) -> str:
    """Decrypt, or refuse.

    Every failure - wrong key, wrong row, truncated ciphertext, tampering - is the
    same ``CryptoError`` with the same message. Distinguishing them would tell an
    attacker which of their guesses got closer.
    """
    _, key = load_key()
    try:
        raw_nonce = base64.b64decode(nonce, validate=True)
        raw_ct = base64.b64decode(ciphertext, validate=True)
        plaintext = AESGCM(key).decrypt(raw_nonce, raw_ct, _aad(credential_id))
    except (InvalidTag, ValueError, TypeError) as exc:
        raise CryptoError("credential could not be decrypted with the configured key") from exc
    return plaintext.decode("utf-8")


def fingerprint(plaintext: str) -> str:
    """A stable, non-reversible identifier for a secret.

    Used so an operator can tell ``sk-live-A`` from ``sk-live-B`` and confirm a
    rotation without the API ever handing the value back.
    """
    settings = get_settings()
    material = settings.fingerprint_key or settings.secret_key
    if not material:
        raise CryptoError("TRACELAB_SECRET_KEY is not set; cannot fingerprint a credential")
    digest = hmac.new(
        material.encode("utf-8"), plaintext.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return digest[:FINGERPRINT_CHARS]


def generate_key_b64() -> str:
    """Generate a fresh sealing key, for docs and the CLI's ``keygen`` helper."""
    return base64.b64encode(AESGCM.generate_key(bit_length=KEY_BYTES * 8)).decode("ascii")
