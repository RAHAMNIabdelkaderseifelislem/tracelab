"""A JSONPath subset, just large enough for response mapping.

Connector config lets a user say where the answer lives in a response body:
``$.choices[0].message.content``, ``$.result.items[0].text``, ``$.data``. That is
the whole grammar, deliberately:

* ``$`` — the root
* ``.name`` or ``['name']`` — an object member
* ``[3]`` / ``[-1]`` — an array index, from the front or the back
* ``[*]`` — every element (used by tool-call mapping)

A full JSONPath implementation (filters, recursive descent, unions) would be a
dependency with its own security surface for a feature that needs to name a field.
Paths are validated when a target is registered, so a typo is a 400 at that point
rather than an unreadable ``contract_mismatch`` on case 37.

:data:`MISSING` is returned, not ``None``, so "the field is absent" and "the field
is null" stay distinguishable: the first is a contract mismatch, the second is a
legitimate answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final


class JsonPathError(ValueError):
    """The path is malformed. Raised at registration time, not at call time."""


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Final = _Missing()


@dataclass(frozen=True)
class Step:
    kind: str  # "member" | "index" | "wildcard"
    value: str | int | None = None


def parse(path: str) -> list[Step]:
    """Parse a path into steps, raising :class:`JsonPathError` if malformed."""
    if not path.startswith("$"):
        raise JsonPathError(f"path must start with '$': {path!r}")
    steps: list[Step] = []
    index = 1
    while index < len(path):
        char = path[index]
        if char == ".":
            index += 1
            start = index
            while index < len(path) and path[index] not in ".[":
                index += 1
            name = path[start:index]
            if not name:
                raise JsonPathError(f"empty member name at position {start}: {path!r}")
            steps.append(Step("member", name))
        elif char == "[":
            close = path.find("]", index)
            if close == -1:
                raise JsonPathError(f"unclosed '[' in {path!r}")
            inner = path[index + 1 : close].strip()
            if inner == "*":
                steps.append(Step("wildcard"))
            elif inner.startswith("'") and inner.endswith("'") and len(inner) > 2:
                steps.append(Step("member", inner[1:-1]))
            elif inner.lstrip("-").isdigit() and inner != "-":
                steps.append(Step("index", int(inner)))
            else:
                raise JsonPathError(f"unsupported selector [{inner}] in {path!r}")
            index = close + 1
        else:
            raise JsonPathError(f"unexpected {char!r} at position {index} in {path!r}")
    return steps


def validate(path: str) -> str:
    """``parse`` for callers that only need the exception."""
    parse(path)
    return path


def resolve(document: Any, path: str) -> Any:
    """Apply ``path`` to ``document``, returning :data:`MISSING` on any miss."""
    return _apply(document, parse(path))


def _apply(document: Any, steps: list[Step]) -> Any:
    current = document
    for step in steps:
        current = _step(current, step)
        if current is MISSING:
            return MISSING
    return current


def _step(current: Any, step: Step) -> Any:
    if step.kind == "member":
        if isinstance(current, dict) and step.value in current:
            return current[step.value]
        return MISSING
    if step.kind == "index":
        if isinstance(current, list) and -len(current) <= int(step.value or 0) < len(current):
            return current[int(step.value or 0)]
        return MISSING
    if step.kind == "wildcard":
        if isinstance(current, list):
            return current
        if isinstance(current, dict):
            return list(current.values())
        return MISSING
    return MISSING  # pragma: no cover - parse() never produces another kind
