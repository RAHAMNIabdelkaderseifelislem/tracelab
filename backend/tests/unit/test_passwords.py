"""Member password hashing (v0.8.0): PBKDF2, salted, self-describing."""

from __future__ import annotations

from tracelab_server.core.passwords import hash_password, verify_password


def test_hash_round_trips() -> None:
    stored = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", stored)


def test_wrong_password_rejected() -> None:
    stored = hash_password("correct horse battery staple")
    assert not verify_password("correct horse battery staplE", stored)
    assert not verify_password("", stored)


def test_salts_make_same_password_hash_differently() -> None:
    assert hash_password("same-password") != hash_password("same-password")


def test_plaintext_never_in_stored_form() -> None:
    stored = hash_password("hunter2-hunter2")
    assert "hunter2" not in stored
    assert stored.startswith("pbkdf2_sha256$")


def test_tampered_or_malformed_stored_hash_rejected() -> None:
    stored = hash_password("correct horse battery staple")
    assert not verify_password("correct horse battery staple", stored[:-4] + "AAAA")
    assert not verify_password("correct horse battery staple", "not-a-hash")
    assert not verify_password("correct horse battery staple", "")
    assert not verify_password("correct horse battery staple", "bcrypt$12$xyz$abc")
