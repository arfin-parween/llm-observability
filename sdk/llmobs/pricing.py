"""Per-model pricing (USD per million tokens) and cost calculation.

Prices are Anthropic first-party API list prices. Edit PRICING (or call
`set_price`) if your contract differs. Cache writes are billed at 1.25x the
input price for the 5-minute TTL and 2x for the 1-hour TTL.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float


PRICING: dict[str, Price] = {
    "claude-fable-5-2": Price(8.00, 40.00, 0.20),
    "claude-mythos-5-2": Price(8.00, 40.00, 0.20),
    "claude-fable-5-1": Price(10.00, 50.00, 1.00),
    "claude-mythos-5-1": Price(10.00, 50.00, 1.00),
    "claude-fable-5": Price(10.00, 50.00, 1.00),
    "claude-opus-5-5": Price(4.00, 20.00, 0.20),
    "claude-opus-5": Price(5.00, 25.00, 0.50),
    "claude-opus-4-8": Price(5.00, 25.00, 0.50),
    "claude-opus-4-7": Price(5.00, 25.00, 0.50),
    "claude-opus-4-6": Price(5.00, 25.00, 0.50),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.10),
    "claude-sonnet-5": Price(2.00, 10.00, 0.20),
    "claude-sonnet-4-6": Price(3.00, 15.00, 0.30),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01),
    "claude-haiku-4-5": Price(1.00, 5.00, 0.10),
}

# Fast mode multiplies the standard price on the models that offer it.
FAST_MULTIPLIER: dict[str, float] = {
    "claude-opus-5-5": 2.0,
    "claude-fable-5-2": 2.0,
    "claude-mythos-5-2": 2.0,
    "claude-opus-5": 2.0,
}


def set_price(model: str, input: float, output: float, cache_read: float | None = None) -> None:
    PRICING[model] = Price(input, output, cache_read if cache_read is not None else input * 0.1)


def lookup(model: str | None) -> tuple[str | None, Price | None]:
    """Find the price for a model id, tolerating platform prefixes/suffixes."""
    if not model:
        return None, None
    m = model.removeprefix("anthropic.").split("@")[0]
    for key in sorted(PRICING, key=len, reverse=True):  # longest match first
        if m == key or m.startswith(key + "-") or key in m:
            return key, PRICING[key]
    return None, None


def compute_cost(
    model: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_5m_tokens: int = 0,
    cache_write_1h_tokens: int = 0,
    speed: str | None = None,
) -> float | None:
    key, price = lookup(model)
    if price is None:
        return None
    cost = (
        input_tokens * price.input
        + output_tokens * price.output
        + cache_read_tokens * price.cache_read
        + cache_write_5m_tokens * price.input * 1.25
        + cache_write_1h_tokens * price.input * 2.0
    ) / 1_000_000
    if speed == "fast":
        cost *= FAST_MULTIPLIER.get(key or "", 1.0)
    return round(cost, 8)
