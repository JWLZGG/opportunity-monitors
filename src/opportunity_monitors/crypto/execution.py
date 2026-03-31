from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QuoteNotionalBuyResult:
    executable: bool
    avg_price: float | None
    base_filled: float
    quote_spent: float
    levels_used: int
    unfilled_quote: float


@dataclass(frozen=True)
class BaseSellResult:
    executable: bool
    avg_price: float | None
    base_filled: float
    quote_proceeds: float
    levels_used: int
    unfilled_base: float


def normalize_levels(levels: Any, *, side: str) -> list[dict[str, float]]:
    if not isinstance(levels, list):
        return []

    normalized: list[dict[str, float]] = []
    for level in levels:
        if not isinstance(level, dict):
            continue

        try:
            price = float(level["price"])
            size = float(level["size"])
        except (KeyError, TypeError, ValueError):
            continue

        if price <= 0 or size <= 0:
            continue

        normalized.append({"price": price, "size": size})

    if side == "bids":
        normalized.sort(key=lambda x: x["price"], reverse=True)
    else:
        normalized.sort(key=lambda x: x["price"])

    return normalized


def walk_asks_for_quote_notional(
    asks: list[dict[str, Any]],
    *,
    quote_notional: float,
) -> QuoteNotionalBuyResult:
    if quote_notional <= 0:
        raise ValueError(f"quote_notional must be > 0, got {quote_notional}")

    ordered = normalize_levels(asks, side="asks")
    remaining_quote = float(quote_notional)
    base_filled = 0.0
    quote_spent = 0.0
    levels_used = 0

    for level in ordered:
        if remaining_quote <= 0:
            break

        level_capacity_quote = level["price"] * level["size"]
        spend_quote = min(level_capacity_quote, remaining_quote)
        fill_base = spend_quote / level["price"]

        base_filled += fill_base
        quote_spent += spend_quote
        remaining_quote -= spend_quote
        levels_used += 1

    if base_filled == 0:
        return QuoteNotionalBuyResult(
            executable=False,
            avg_price=None,
            base_filled=0.0,
            quote_spent=0.0,
            levels_used=0,
            unfilled_quote=float(quote_notional),
        )

    return QuoteNotionalBuyResult(
        executable=(remaining_quote <= 1e-9),
        avg_price=quote_spent / base_filled,
        base_filled=base_filled,
        quote_spent=quote_spent,
        levels_used=levels_used,
        unfilled_quote=max(0.0, remaining_quote),
    )


def walk_bids_for_base_size(
    bids: list[dict[str, Any]],
    *,
    base_size: float,
) -> BaseSellResult:
    if base_size <= 0:
        raise ValueError(f"base_size must be > 0, got {base_size}")

    ordered = normalize_levels(bids, side="bids")
    remaining_base = float(base_size)
    base_filled = 0.0
    quote_proceeds = 0.0
    levels_used = 0

    for level in ordered:
        if remaining_base <= 0:
            break

        fill_base = min(level["size"], remaining_base)
        base_filled += fill_base
        quote_proceeds += fill_base * level["price"]
        remaining_base -= fill_base
        levels_used += 1

    if base_filled == 0:
        return BaseSellResult(
            executable=False,
            avg_price=None,
            base_filled=0.0,
            quote_proceeds=0.0,
            levels_used=0,
            unfilled_base=float(base_size),
        )

    return BaseSellResult(
        executable=(remaining_base <= 1e-9),
        avg_price=quote_proceeds / base_filled,
        base_filled=base_filled,
        quote_proceeds=quote_proceeds,
        levels_used=levels_used,
        unfilled_base=max(0.0, remaining_base),
    )


def total_quote_depth(asks: list[dict[str, Any]]) -> float:
    return sum(level["price"] * level["size"] for level in normalize_levels(asks, side="asks"))


def total_base_depth(bids: list[dict[str, Any]]) -> float:
    return sum(level["size"] for level in normalize_levels(bids, side="bids"))
