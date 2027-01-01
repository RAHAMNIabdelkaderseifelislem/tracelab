"""Secret redaction, ported from ``packages/core/src/redact.ts``.

The policy is deliberately identical to the TypeScript implementation, down to
the replacement token and the truncation suffix, because the parity fixture
compares redacted payloads byte for byte. Two copies of a redaction policy is
one copy too many, which is why the fixture exists: it fails loudly the day
someone edits one side only.

Redaction runs **client-side** in the SDK before export so secrets never leave
the application process. The server applies the same policy again on ingest
(`TRACELAB_SERVER_REDACTION`, on by default) as defence in depth: the API is
reachable without the SDK, and a payload that reached the database unredacted is
an incident. The second pass costs microseconds.
"""

from __future__ import annotations

import re
from typing import Any, Final

REDACTED: Final = "[REDACTED]"

_SECRET_KEY_PATTERNS: Final = [
    re.compile(r"(^|[_.-])(api[_-]?key|apikey)($|[_.-])", re.IGNORECASE),
    re.compile(
        r"(^|[_.-])(access[_-]?token|refresh[_-]?token|id[_-]?token)($|[_.-])", re.IGNORECASE
    ),
    re.compile(r"(^|[_.-])(auth|authorization|bearer)($|[_.-])", re.IGNORECASE),
    re.compile(r"(^|[_.-])(secret|client[_-]?secret|private[_-]?key)($|[_.-])", re.IGNORECASE),
    re.compile(r"(^|[_.-])(password|passwd|pwd)($|[_.-])", re.IGNORECASE),
    re.compile(r"(^|[_.-])(cookie|set-cookie|session[_-]?id)($|[_.-])", re.IGNORECASE),
    re.compile(r"(^|[_.-])(credential|credentials)($|[_.-])", re.IGNORECASE),
    re.compile(r"(^|[_.-])signature($|[_.-])", re.IGNORECASE),
]

#: Value-shaped patterns catch secrets inside free-form strings. A pattern with
#: a leading capture group keeps group 1 as a readable prefix, so
#: ``Bearer abc123...`` becomes ``Bearer [REDACTED]``.
_SECRET_VALUE_PATTERNS: Final = [
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{12,}", re.IGNORECASE),
    # Connection-string passwords: the scheme/user prefix stays readable,
    # only the password between ":" and "@" goes (#11 corpus). The scheme
    # alternation is explicit and the password bounded: optional-group
    # nesting plus an unbounded tail is a ReDoS shape on crafted input
    # (CodeQL js/redos), and a password longer than the bound is missed
    # deliberately rather than matched slowly.
    re.compile(
        r"((?:postgresql|postgres|mongodb\+srv|mongodb|mysql|redis|amqp)://[^/\s:@]+:)[^@\s]{1,64}(?=@)",
        re.IGNORECASE,
    ),
]

#: Payment-card numbers. A regex cannot check the Luhn digit, so the pattern
#: only finds *candidates* and the checksum decides. Added after a review found
#: a PAN stored verbatim by a raw ingest; both SDKs carry the same rule and the
#: corpus test pins it.
#:
#: Only 15 and 16 digit candidates are considered - the lengths of essentially
#: every card in circulation. Wider bands would eat data: a 13-digit epoch in
#: milliseconds and a 14-digit compact timestamp both pass Luhn about one time
#: in ten, and a 19-digit snowflake id likewise. A card number that is written
#: with 13-14 or 17-19 digits is therefore missed, deliberately, and the corpus
#: test records that boundary rather than pretending otherwise.
_CARD_CANDIDATE: Final = re.compile(r"\b(?:\d[ -]?){14,15}\d\b")


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def redact_card_numbers(text: str, replacement: str = REDACTED) -> str:
    """Replace Luhn-valid 15- and 16-digit sequences with ``replacement``.

    A long numeric id that happens to satisfy the checksum is redacted too - one
    in ten. That is the trade: a stored card number is an incident, a redacted
    order id is an annoyance.
    """

    def substitute(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) in {15, 16} and _luhn_valid(digits):
            return replacement
        return match.group(0)

    return _CARD_CANDIDATE.sub(substitute, text)


DEFAULT_MAX_STRING: Final = 10_000
DEFAULT_MAX_DEPTH: Final = 8
DEFAULT_MAX_ARRAY: Final = 100


def is_secret_key(key: str) -> bool:
    """True when an attribute key should be redacted wholesale."""
    return any(pattern.search(key) for pattern in _SECRET_KEY_PATTERNS)


def _apply(pattern: re.Pattern[str], text: str, replacement: str) -> str:
    def substitute(match: re.Match[str]) -> str:
        prefix = match.group(1) if pattern.groups >= 1 and match.lastindex else None
        return f"{prefix}{replacement}" if isinstance(prefix, str) else replacement

    return pattern.sub(substitute, text)


def redact_string(value: str, *, max_string_length: int = DEFAULT_MAX_STRING) -> str:
    """Scrub secret-shaped substrings out of a plain string."""
    out = value
    for pattern in (*_SECRET_VALUE_PATTERNS,):
        out = _apply(pattern, out, REDACTED)
    out = redact_card_numbers(out)
    if len(out) > max_string_length:
        out = f"{out[:max_string_length]}…[truncated {len(out) - max_string_length} chars]"
    return out


def redact(
    value: Any,
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_array_length: int = DEFAULT_MAX_ARRAY,
    max_string_length: int = DEFAULT_MAX_STRING,
) -> Any:
    """Deeply redact an arbitrary JSON-ish value.

    Objects: keys matching a secret pattern are replaced wholesale.
    Strings: secret-shaped substrings are scrubbed, long strings truncated.
    Deep or cyclic structures are replaced with a marker instead of raising —
    the SDK contract is that redaction never breaks the host application.
    """
    seen: set[int] = set()

    def walk(node: Any, depth: int, key_hint: str | None = None) -> Any:
        if key_hint is not None and is_secret_key(key_hint):
            return REDACTED
        if node is None or isinstance(node, (bool, int, float)):
            return node
        if isinstance(node, str):
            return redact_string(node, max_string_length=max_string_length)
        if isinstance(node, bytes):
            return redact_string(
                node.decode("utf-8", "replace"), max_string_length=max_string_length
            )
        if depth >= max_depth:
            return "[TRUNCATED:max-depth]"
        if isinstance(node, dict):
            if id(node) in seen:
                return "[CIRCULAR]"
            seen.add(id(node))
            return {str(key): walk(item, depth + 1, str(key)) for key, item in node.items()}
        if isinstance(node, (list, tuple, set)):
            if id(node) in seen:
                return "[CIRCULAR]"
            seen.add(id(node))
            items = [walk(item, depth + 1) for item in list(node)[:max_array_length]]
            overflow = len(list(node)) - max_array_length
            if overflow > 0:
                items.append(f"[TRUNCATED:{overflow} items]")
            return items
        return redact_string(str(node), max_string_length=max_string_length)

    return walk(value, 0)
