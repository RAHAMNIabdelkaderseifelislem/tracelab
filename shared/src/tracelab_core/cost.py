"""Cost accounting, ported from ``packages/core/src/cost.ts``.

Prices are US dollars per 1,000,000 tokens. The book is a *default*: pass your
contracted prices with :func:`set_model_pricing`. Rounding is fixed at eight
decimals with half-up semantics to match JavaScript's ``Math.round``; Python's
built-in ``round`` is banker's rounding and would disagree on exact ties, which
is exactly the kind of difference the parity fixture catches.
"""

from __future__ import annotations

import math
from typing import Any, Final

DEFAULT_PRICING: Final[dict[str, dict[str, float]]] = {
    "gpt-4o": {"input": 2.5, "output": 10},
    "gpt-4o-mini": {"input": 0.15, "output": 0.6},
    "gpt-4.1": {"input": 2, "output": 8},
    "gpt-4.1-mini": {"input": 0.4, "output": 1.6},
    "gpt-4.1-nano": {"input": 0.1, "output": 0.4},
    "o3-mini": {"input": 1.1, "output": 4.4},
    "text-embedding-3-small": {"input": 0.02, "output": 0},
    "text-embedding-3-large": {"input": 0.13, "output": 0},
    "claude-3-5-sonnet": {"input": 3, "output": 15},
    "claude-3-5-haiku": {"input": 0.8, "output": 4},
    "claude-sonnet-4": {"input": 3, "output": 15},
    "claude-opus-4": {"input": 15, "output": 75},
    "gemini-1.5-pro": {"input": 1.25, "output": 5},
    "gemini-1.5-flash": {"input": 0.075, "output": 0.3},
    "gemini-2.0-flash": {"input": 0.1, "output": 0.4},
    "mistral-large": {"input": 2, "output": 6},
    "llama-3.1-70b": {"input": 0.59, "output": 0.79},
    "llama-3.1-8b": {"input": 0.05, "output": 0.08},
}

_PRICING: dict[str, dict[str, float]] = {k: dict(v) for k, v in DEFAULT_PRICING.items()}


def round_half_up(value: float, decimals: int = 8) -> float:
    """Half-up rounding, matching ``Math.round(x * 1e8) / 1e8`` in JavaScript."""
    factor = 10**decimals
    return math.floor(value * factor + 0.5) / factor


def normalize_model_name(model: str) -> str:
    """Normalise a model string so aliases resolve.

    Strips vendor prefixes (``openai/``, ``anthropic.``), dated suffixes
    (``-2024-08-06``, ``-20240806``, ``-latest``) and lowercases.
    """
    import re

    name = model.strip().lower()
    slash = name.rfind("/")
    if slash != -1:
        name = name[slash + 1 :]
    dot = re.match(r"^[a-z]+\.(.+)$", name)
    if dot:
        name = dot.group(1)
    name = re.sub(r"@.*$", "", name)
    name = re.sub(r"-(latest|\d{4}-\d{2}-\d{2}|\d{8})$", "", name)
    name = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", name)
    return name


def set_model_pricing(model: str, price: dict[str, float]) -> None:
    _PRICING[normalize_model_name(model)] = dict(price)


def clear_model_pricing(model: str) -> None:
    _PRICING.pop(normalize_model_name(model), None)


def get_model_pricing(model: str | None) -> dict[str, float] | None:
    """Exact match first, then longest prefix (so a dated alias wins over its base)."""
    if not model:
        return None
    name = normalize_model_name(model)
    exact = _PRICING.get(name)
    if exact is not None:
        return exact
    best: tuple[str, dict[str, float]] | None = None
    for key, price in _PRICING.items():
        if name.startswith(key) and (best is None or len(key) > len(best[0])):
            best = (key, price)
    return best[1] if best else None


def normalize_usage(usage: dict[str, Any] | None) -> dict[str, Any] | None:
    """Fill ``total`` when the caller only reported input/output counts."""
    if not usage:
        return None
    input_tokens = usage.get("input") or 0
    output_tokens = usage.get("output") or 0
    out: dict[str, Any] = {}
    if usage.get("input") is not None:
        out["input"] = usage["input"]
    if usage.get("output") is not None:
        out["output"] = usage["output"]
    if usage.get("cacheRead") is not None:
        out["cacheRead"] = usage["cacheRead"]
    if usage.get("cacheWrite") is not None:
        out["cacheWrite"] = usage["cacheWrite"]
    out["total"] = usage.get("total")
    if out["total"] is None:
        out["total"] = input_tokens + output_tokens
    return out


def compute_cost_usd(model: str | None, usage: dict[str, Any] | None) -> float | None:
    """Cost in USD for one generation.

    Returns ``None`` when the model is unknown, so the UI can distinguish "free"
    from "we don't know" instead of silently reporting $0.
    """
    price = get_model_pricing(model)
    normalised = normalize_usage(usage)
    if price is None or normalised is None:
        return None

    def per_million(tokens: Any, rate: Any) -> float:
        if not tokens or not rate:
            return 0.0
        return (float(tokens) / 1_000_000) * float(rate)

    cost = (
        per_million(normalised.get("input"), price.get("input"))
        + per_million(normalised.get("output"), price.get("output"))
        + per_million(normalised.get("cacheRead"), price.get("cacheRead"))
        + per_million(normalised.get("cacheWrite"), price.get("cacheWrite"))
    )
    return round_half_up(cost, 8)


def sum_cost(items: list[dict[str, Any]]) -> float:
    """Sum known costs, ignoring unknown (``None``) entries."""
    total = 0.0
    for item in items:
        value = item.get("costUsd")
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            total += float(value)
    return round_half_up(total, 8)
