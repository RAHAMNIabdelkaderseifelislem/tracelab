"""Redaction must agree with ``packages/core/src/redact.ts`` character for character."""

from __future__ import annotations

import pytest
from tracelab_core.redact import REDACTED, is_secret_key, redact, redact_string


@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "apiKey",
        "x-api-key",
        "access_token",
        "AUTHORIZATION",
        "client_secret",
        "password",
        "cookie",
        "session_id",
        "credentials",
        "signature",
    ],
)
def test_secret_keys_are_recognised(key: str) -> None:
    assert is_secret_key(key)


@pytest.mark.parametrize("key", ["model", "name", "tokenCount", "input", "session", "keys"])
def test_benign_keys_are_kept(key: str) -> None:
    assert not is_secret_key(key)


def test_secret_key_is_replaced_wholesale() -> None:
    assert redact({"api_key": "abc", "model": "gpt-4o"}) == {"api_key": REDACTED, "model": "gpt-4o"}


def test_value_patterns_keep_their_prefix() -> None:
    assert redact_string("call with Bearer abcdefghijklmnop") == "call with Bearer [REDACTED]"
    assert redact_string("sk-abcdefghijklmnopqrstuvwx") == REDACTED
    assert redact_string("AKIAABCDEFGHIJKLMNOP") == REDACTED


def test_nested_structures_are_walked() -> None:
    payload = {"messages": [{"role": "user", "authorization": "Bearer abcdefghijklmnop"}]}
    assert redact(payload) == {"messages": [{"role": "user", "authorization": REDACTED}]}


def test_depth_and_size_limits_do_not_raise() -> None:
    deep: dict[str, object] = {"i": 1}
    for _ in range(12):
        deep = {"n": deep}
    assert "[TRUNCATED:max-depth]" in str(redact(deep))

    long = redact({"text": "x" * 20_000})
    assert "…[truncated 10000 chars]" in long["text"]

    assert redact({"items": list(range(150))})["items"][-1] == "[TRUNCATED:50 items]"


def test_cycles_are_replaced_not_fatal() -> None:
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert redact(cyclic) == {"self": "[CIRCULAR]"}


@pytest.mark.parametrize(
    "value",
    [
        "card 4111 1111 1111 1111 ok",
        "pan 4111111111111111 ok",
        "amex 378282246310005 ok",
        "mc 5555555555554444 ok",
    ],
)
def test_payment_card_numbers_are_redacted(value: str) -> None:
    """Same corpus as ``packages/core/test/redact.test.ts``.

    Added in review: a raw ingest stored a PAN verbatim, and no rule in either
    SDK caught it. Both carry a Luhn-checked candidate pattern now.
    """
    assert REDACTED in redact_string(value)


@pytest.mark.parametrize(
    "value",
    [
        "at 1798446304220 ok",  # 13 digits: epoch in milliseconds
        "ts 20261228090001 ok",  # 14 digits: compact timestamp
        "id 1234567890123456789 ok",  # 19 digits: snowflake id
        "order 1234567890123456 ok",  # 16 digits, fails the checksum
        "ts 2026-12-28T09:00:01.000Z ok",
        "call 555-0100 ok",
    ],
)
def test_card_like_values_that_are_not_cards_are_kept(value: str) -> None:
    """The boundary, recorded rather than hidden: no false positives here."""
    assert redact_string(value) == value
