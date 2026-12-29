"""Cost accounting parity with ``packages/core/src/cost.ts``."""

from __future__ import annotations

import pytest
from tracelab_core.cost import (
    compute_cost_usd,
    get_model_pricing,
    normalize_model_name,
    normalize_usage,
    set_model_pricing,
    sum_cost,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("gpt-4o", "gpt-4o"),
        ("openai/GPT-4o", "gpt-4o"),
        ("anthropic.claude-3-5-sonnet", "claude-3-5-sonnet"),
        ("claude-3-5-sonnet-2024-10-22", "claude-3-5-sonnet"),
        ("gpt-4o-2024-08-06", "gpt-4o"),
        ("gpt-4o-latest", "gpt-4o"),
        ("us.anthropic/claude-sonnet-4", "claude-sonnet-4"),
    ],
)
def test_model_names_normalise(raw: str, expected: str) -> None:
    assert normalize_model_name(raw) == expected


def test_known_model_cost_is_rounded_like_javascript() -> None:
    assert compute_cost_usd("gpt-4o", {"input": 1000, "output": 500}) == 0.0075
    assert compute_cost_usd("claude-3-5-haiku", {"input": 1, "output": 1}) == 0.0000048


def test_unknown_model_is_none_not_zero() -> None:
    assert compute_cost_usd("mystery-model", {"input": 1000}) is None
    assert compute_cost_usd(None, {"input": 1000}) is None
    assert compute_cost_usd("gpt-4o", None) is None


def test_dated_alias_uses_the_longest_prefix() -> None:
    assert get_model_pricing("gpt-4o-mini-2024-07-18") == {"input": 0.15, "output": 0.6}


def test_usage_total_is_filled_in() -> None:
    assert normalize_usage({"input": 10, "output": 5}) == {"input": 10, "output": 5, "total": 15}
    assert normalize_usage(None) is None


def test_sum_cost_ignores_unknown_entries() -> None:
    assert sum_cost([{"costUsd": 0.00000001}, {"costUsd": None}, {}]) == 0.00000001


def test_custom_pricing_overrides_the_book() -> None:
    set_model_pricing("my-finetune", {"input": 0.6, "output": 2.4})
    assert compute_cost_usd("my-finetune", {"input": 1_000_000, "output": 0}) == 0.6
