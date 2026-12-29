"""The JSONPath subset used by response mapping."""

from __future__ import annotations

import pytest

from tracelab_server.core.jsonpath import MISSING, JsonPathError, resolve, validate

DOCUMENT = {
    "output": {"text": "hello", "items": [{"id": 1}, {"id": 2}]},
    "choices": [{"message": {"content": "hi", "tool_calls": [{"function": {"name": "search"}}]}}],
    "null_field": None,
    "empty": [],
}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("$", DOCUMENT),
        ("$.output.text", "hello"),
        ("$.output.items[1].id", 2),
        ("$.output.items[-1].id", 2),
        ("$.choices[0].message.content", "hi"),
        ("$['output']['text']", "hello"),
        ("$.null_field", None),
        ("$.empty[*]", []),
        ("$.output.items[*]", [{"id": 1}, {"id": 2}]),
    ],
)
def test_resolve(path: str, expected: object) -> None:
    assert resolve(DOCUMENT, path) == expected


@pytest.mark.parametrize(
    "path",
    [
        "$.missing",
        "$.output.nope",
        "$.output.items[9]",
        "$.output.items[0].id.deeper",
        "$.null_field.x",
    ],
)
def test_misses_return_missing_not_none(path: str) -> None:
    """A present-but-null field and an absent one are different failures."""
    assert resolve(DOCUMENT, path) is MISSING


@pytest.mark.parametrize("path", ["", "output", "$.", "$[", "$[]", "$.a[foo]", "$.a[x]", "$..a"])
def test_malformed_paths_are_rejected_at_registration(path: str) -> None:
    with pytest.raises(JsonPathError):
        validate(path)


def test_validate_returns_the_path() -> None:
    assert validate("$.a.b") == "$.a.b"
