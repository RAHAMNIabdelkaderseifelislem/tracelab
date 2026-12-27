"""Content hashing: reordering must not create a new version."""

from __future__ import annotations

from tracelab.datasets.service import ItemInput, canonical_hash


def test_hash_is_order_independent() -> None:
    first = [ItemInput(key="b", input={"q": "2"}), ItemInput(key="a", input={"q": "1"})]
    second = [ItemInput(key="a", input={"q": "1"}), ItemInput(key="b", input={"q": "2"})]
    assert canonical_hash(first) == canonical_hash(second)


def test_hash_changes_when_content_changes() -> None:
    base = [ItemInput(key="a", input={"q": "1"})]
    changed = [ItemInput(key="a", input={"q": "1"}, expected="Paris")]
    assert canonical_hash(base) != canonical_hash(changed)


def test_hash_is_prefixed_and_stable() -> None:
    items = [ItemInput(key="a", input={"q": "1"})]
    assert canonical_hash(items).startswith("sha256:")
    assert canonical_hash(items) == canonical_hash(items)
