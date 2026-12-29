"""Credential sealing: round trip, binding, tampering, key handling."""

from __future__ import annotations

import base64

import pytest

from tracelab_server.config import get_settings, reset_settings_cache
from tracelab_server.core import crypto

SECRET = "sk-live-abcdef0123456789"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACELAB_SECRET_KEY", base64.b64encode(b"\x02" * 32).decode())
    monkeypatch.setenv("TRACELAB_SECRET_KEY_ID", "k-test")
    reset_settings_cache()
    yield
    reset_settings_cache()


def test_seal_and_open_round_trip() -> None:
    sealed = crypto.seal("cred_1", SECRET)
    assert SECRET not in sealed.ciphertext  # the point of the exercise
    assert sealed.key_id == "k-test"
    assert crypto.open_sealed("cred_1", ciphertext=sealed.ciphertext, nonce=sealed.nonce) == SECRET


def test_ciphertext_is_bound_to_its_row() -> None:
    """A ciphertext copied onto another credential must not open.

    Without associated data, one stolen column value is every credential: an
    attacker with UPDATE rights could move a working key onto a target they can
    reach. The AAD is the credential id, so the move fails.
    """
    sealed = crypto.seal("cred_1", SECRET)
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed("cred_2", ciphertext=sealed.ciphertext, nonce=sealed.nonce)


def test_two_seals_of_the_same_secret_differ() -> None:
    """A deterministic ciphertext would leak equality across rows."""
    first = crypto.seal("cred_1", SECRET)
    second = crypto.seal("cred_1", SECRET)
    assert first.ciphertext != second.ciphertext
    assert first.nonce != second.nonce


def test_tampered_ciphertext_is_refused() -> None:
    sealed = crypto.seal("cred_1", SECRET)
    raw = bytearray(base64.b64decode(sealed.ciphertext))
    raw[0] ^= 0x01
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed(
            "cred_1", ciphertext=base64.b64encode(bytes(raw)).decode(), nonce=sealed.nonce
        )


def test_wrong_key_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    sealed = crypto.seal("cred_1", SECRET)
    monkeypatch.setenv("TRACELAB_SECRET_KEY", base64.b64encode(b"\x03" * 32).decode())
    reset_settings_cache()
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed("cred_1", ciphertext=sealed.ciphertext, nonce=sealed.nonce)


def test_missing_key_refuses_rather_than_storing_plaintext(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACELAB_SECRET_KEY", raising=False)
    reset_settings_cache()
    with pytest.raises(crypto.CryptoError) as caught:
        crypto.seal("cred_1", SECRET)
    assert "TRACELAB_SECRET_KEY" in str(caught.value)


@pytest.mark.parametrize("bad", ["not-base64!!", base64.b64encode(b"short").decode()])
def test_a_bad_key_is_refused_at_use_not_stretched(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    monkeypatch.setenv("TRACELAB_SECRET_KEY", bad)
    reset_settings_cache()
    with pytest.raises(crypto.CryptoError):
        crypto.seal("cred_1", SECRET)


def test_fingerprint_identifies_without_revealing() -> None:
    one = crypto.fingerprint(SECRET)
    assert one == crypto.fingerprint(SECRET)
    assert one != crypto.fingerprint(SECRET + "x")
    assert SECRET not in one
    assert len(one) == crypto.FINGERPRINT_CHARS


def test_fingerprint_is_keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plain digest of a secret is an offline oracle; an HMAC is not.

    Same secret, different server key, different fingerprint - so a database thief
    cannot confirm a guessed value without the environment key as well.
    """
    first = crypto.fingerprint(SECRET)
    monkeypatch.setenv("TRACELAB_FINGERPRINT_KEY", "a-different-fingerprint-key")
    reset_settings_cache()
    assert crypto.fingerprint(SECRET) != first


def test_generated_key_is_32_bytes() -> None:
    key = crypto.generate_key_b64()
    assert len(base64.b64decode(key)) == crypto.KEY_BYTES
    assert get_settings().secret_key is not None
