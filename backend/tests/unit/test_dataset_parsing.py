"""Dataset parsing: line-level errors, aliases, and a digest that round-trips."""

from __future__ import annotations

import csv
import io
import json

import pytest

from tracelab_server.datasets import service
from tracelab_server.datasets.service import DatasetFormatError

JSONL = (
    "\n".join(
        [
            json.dumps({"input": "capital of France?", "expectedOutput": "Paris", "tags": ["geo"]}),
            json.dumps(
                {
                    "input": {"q": "add 2 and 2"},
                    "expectedOutput": "4",
                    "expectedTools": ["calculator"],
                    "expectedFacts": ["4"],
                }
            ),
        ]
    )
    + "\n"
)

CSV = "input,expectedOutput,expectedTools,tags\ncapital of France?,Paris,geography|europe\n"


def test_jsonl_parses_every_field() -> None:
    items = service.parse(JSONL, "jsonl")
    assert len(items) == 2
    assert items[0].input == "capital of France?"
    assert items[0].expected_output == "Paris"
    assert items[0].tags == ["geo"]
    assert items[1].expected_tools == ["calculator"]
    assert items[1].expected_facts == ["4"]
    # The line number is the user's line number, not a zero-based index.
    assert [item.line_no for item in items] == [1, 2]


def test_csv_parses_and_splits_multi_value_cells() -> None:
    items = service.parse(CSV, "csv")
    assert len(items) == 1
    assert items[0].input == "capital of France?"
    assert items[0].expected_tools == ["geography", "europe"]
    assert items[0].line_no == 2  # line 1 is the header, and users count from 1


@pytest.mark.parametrize(
    ("content", "fmt", "line", "field"),
    [
        (json.dumps({"expectedOutput": "x"}) + "\n", "jsonl", 1, "input"),
        ('{"input": "x", "surprise": 1}\n', "jsonl", 1, "surprise"),
        ('{"input": "x"}\n{not json}\n', "jsonl", 2, "(line)"),
        ('["not", "an", "object"]\n', "jsonl", 1, "(line)"),
        ('{"input": "x", "expectedTools": [1, 2]}\n', "jsonl", 1, "expectedTools"),
    ],
)
def test_jsonl_errors_name_the_line_and_the_field(
    content: str, fmt: str, line: int, field: str
) -> None:
    with pytest.raises(DatasetFormatError) as caught:
        service.parse(content, fmt)
    assert caught.value.errors[0]["line"] == line
    assert caught.value.errors[0]["field"] == field


def test_a_bad_line_does_not_stop_the_other_errors_being_reported() -> None:
    """Partial feedback sends people round the loop three times."""
    content = '{"expectedOutput": "a"}\n{"expectedOutput": "b"}\n'
    with pytest.raises(DatasetFormatError) as caught:
        service.parse(content, "jsonl")
    assert [error["line"] for error in caught.value.errors] == [1, 2]


def test_csv_header_errors_are_reported_once() -> None:
    with pytest.raises(DatasetFormatError) as caught:
        service.parse("prompt,answer\nhello,world\n", "csv")
    assert caught.value.errors[0]["line"] == 1
    assert "Unknown column" in caught.value.errors[0]["message"]

    with pytest.raises(DatasetFormatError) as caught:
        service.parse("expectedOutput\nParis\n", "csv")
    assert caught.value.errors[0]["field"] == "input"


@pytest.mark.parametrize("value", ["expected", "expected_output", "ExpectedOutput"])
def test_expected_output_aliases_are_accepted(value: str) -> None:
    items = service.parse(f'{{"input": "q", "{value}": "a"}}\n', "jsonl")
    assert items[0].expected_output == "a"


def test_blank_lines_are_skipped_not_counted_as_cases() -> None:
    items = service.parse('{"input": "a"}\n\n{"input": "b"}\n', "jsonl")
    assert [item.line_no for item in items] == [1, 3]


@pytest.mark.parametrize("content", ["", "   \n\n"])
def test_an_empty_file_is_a_clear_error(content: str) -> None:
    with pytest.raises(DatasetFormatError) as caught:
        service.parse(content, "jsonl")
    assert caught.value.errors[0]["field"] == "(file)"


def test_digest_is_stable_and_content_sensitive() -> None:
    first = service.parse(JSONL, "jsonl")
    again = service.parse(JSONL, "jsonl")
    assert service.digest_of(first) == service.digest_of(again)
    changed = service.parse(JSONL.replace("Paris", "Lyon"), "jsonl")
    assert service.digest_of(changed) != service.digest_of(first)


def test_key_order_does_not_change_the_digest() -> None:
    one = service.parse('{"input": "q", "expectedOutput": "a"}\n', "jsonl")
    two = service.parse('{"expectedOutput": "a", "input": "q"}\n', "jsonl")
    assert service.digest_of(one) == service.digest_of(two)


def test_canonical_jsonl_reparses_to_the_same_digest() -> None:
    """The round-trip property PR-M08-04 asks for, at the parsing layer."""
    items = service.parse(JSONL, "jsonl")
    exported = service.canonical_jsonl(items)
    reparsed = service.parse(exported, "jsonl")
    assert service.digest_of(reparsed) == service.digest_of(items)


def test_csv_export_reimports_to_the_same_digest() -> None:
    """Export as CSV, import as CSV, same digest — the delimiter was chosen for it."""
    items = service.parse(CSV, "csv")
    assert service.digest_of(service.parse(CSV, "csv")) == service.digest_of(items)


def test_item_hash_identifies_duplicates() -> None:
    items = service.parse('{"input": "a"}\n{"input": "a"}\n{"input": "b"}\n', "jsonl")
    hashes = [service.item_hash(item) for item in items]
    assert hashes[0] == hashes[1]
    assert hashes[0] != hashes[2]


def test_b2_expectations_parse_and_round_trip() -> None:
    """v0.5.0 B2: expectedToolCalls + expectedRefusal survive import/export."""
    content = (
        json.dumps(
            {
                "input": "search then refuse?",
                "expectedToolCalls": [{"name": "search", "arguments": {"q": 1}}],
                "expectedRefusal": True,
            }
        )
        + "\n"
        + json.dumps({"input": "plain", "expectedRefusal": False})
        + "\n"
    )
    items = service.parse(content, "jsonl")
    assert items[0].expected_tool_calls == [{"name": "search", "arguments": {"q": 1}}]
    assert items[0].expected_refusal is True
    assert items[1].expected_tool_calls is None  # unspecified, not empty
    assert items[1].expected_refusal is False  # specified-false, not unspecified

    reparsed = service.parse(service.canonical_jsonl(items), "jsonl")
    assert service.digest_of(reparsed) == service.digest_of(items)


def test_b2_expectations_reject_malformed_values() -> None:
    bad_call = json.dumps({"input": "q", "expectedToolCalls": [{"arguments": {}}]}) + "\n"
    with pytest.raises(DatasetFormatError) as caught:
        service.parse(bad_call, "jsonl")
    assert caught.value.errors[0]["field"] == "expectedToolCalls"

    bad_refusal = json.dumps({"input": "q", "expectedRefusal": "maybe"}) + "\n"
    with pytest.raises(DatasetFormatError) as caught:
        service.parse(bad_refusal, "jsonl")
    assert caught.value.errors[0]["field"] == "expectedRefusal"


def test_b2_expectations_parse_from_csv_cells() -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["input", "expectedToolCalls", "expectedRefusal"])
    writer.writerow(["q", json.dumps([{"name": "search", "arguments": {"q": 1}}]), "true"])
    items = service.parse(buffer.getvalue(), "csv")
    assert items[0].expected_tool_calls == [{"name": "search", "arguments": {"q": 1}}]
    assert items[0].expected_refusal is True
