"""Secret redaction, ported from ``packages/core/src/redact.ts``.

The policy is deliberately identical to the TypeScript implementation, down to
the replacement token and the truncation suffix, because the parity fixture
compares redacted payloads byte for byte. Two copies of a redaction policy is
one copy too many, which is why the fixture exists: it fails loudly the day
someone edits one side only.

Redaction runs **client-side** in the SDK before export so secrets never leave
the application process. The server applies it again on ingest as defence in
depth: a payload that reached the database unredacted is an incident, and the
second pass costs microseconds.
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
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{12,}", re.IGNORECASE),
]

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
