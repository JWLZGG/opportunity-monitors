from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.config.scanner_fee_config import get_default_fee_config
from src.detect.scanner_core import flag_to_dict, scan_cross_venue_market
from src.utils.matched_markets import (
    MATCHED_PREDICTION_MARKETS_PATH,
    load_matched_prediction_pairs,
)


POLYMARKET_ORDERBOOKS_PATH = Path("data/processed/polymarket_orderbooks_current.parquet")
KALSHI_CURRENT_PATH = Path("data/processed/kalshi_markets_current.parquet")


def _r(x: float, ndigits: int = 6) -> float:
    return round(float(x), ndigits)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, str) and not value.strip():
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_raw_market(raw_market: Any) -> dict[str, Any]:
    if isinstance(raw_market, dict):
        return raw_market

    if isinstance(raw_market, str):
        text = raw_market.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        try:
            parsed = ast.literal_eval(text)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, SyntaxError):
            pass
    return {}


def _valid_level(
    price: float | None,
    size: float | None,
    *,
    default_size: float | None = None,
) -> list[dict[str, float]]:
    if price is None or size is None:
        if price is None or default_size is None:
            return []
        size = default_size
    if not (0.0 < float(price) < 1.0):
        return []
    if float(size) <= 0:
        return []
    return [{"price": round(float(price), 6), "size": float(size)}]


def _normalize_levels(levels: Any) -> list[dict[str, float]]:
    if levels is None:
        return []

    if hasattr(levels, "tolist") and not isinstance(levels, list):
        try:
            levels = levels.tolist()
        except Exception:
            return []

    if not isinstance(levels, list):
        return []

    out: list[dict[str, float]] = []
    for level in levels:
        if hasattr(level, "as_py"):
            try:
                level = level.as_py()
            except Exception:
                continue

        if not isinstance(level, dict):
            if hasattr(level, "items"):
                try:
                    level = dict(level.items())
                except Exception:
                    continue
            else:
                continue

        try:
            price = float(level["price"])
            size = float(level["size"])
        except (KeyError, TypeError, ValueError):
            continue

        if size <= 0:
            continue

        out.append({"price": price, "size": size})

    return out


def load_polymarket_orderbooks(path: Path = POLYMARKET_ORDERBOOKS_PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["market_id", "question", "token_id", "token_side", "bids", "asks"])
    return pd.read_parquet(path).copy()


def load_kalshi_current(path: Path = KALSHI_CURRENT_PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["ticker", "question", "yes_ask", "yes_bid", "no_ask", "no_bid", "raw_market"])
    return pd.read_parquet(path).copy()


def extract_polymarket_side_books(
    df: pd.DataFrame,
    market_id: str,
    side: str,
) -> dict[str, Any] | None:
    subset = df[df["market_id"].astype(str) == str(market_id)].copy()
    if subset.empty:
        return None

    token_rows = subset[subset["token_side"].astype(str).str.strip().str.lower() == side]
    if token_rows.empty:
        return None

    row = token_rows.iloc[0]
    asks = _normalize_levels(row.get("asks"))
    bids = _normalize_levels(row.get("bids"))

    if not asks and not bids:
        return None

    return {
        "venue": "polymarket",
        "market_id": str(row.get("market_id")),
        "question": row.get("question"),
        "side": side,
        "asks": asks,
        "bids": bids,
    }


def extract_kalshi_side_books(
    df: pd.DataFrame,
    ticker: str,
    side: str,
) -> dict[str, Any] | None:
    subset = df[df["ticker"].astype(str) == str(ticker)].copy()
    if subset.empty:
        return None

    row = subset.iloc[0]
    raw = _parse_raw_market(row.get("raw_market"))

    market_type = str(row.get("market_type") or raw.get("market_type") or "").lower()
    status = str(row.get("status") or raw.get("status") or "").lower()
    if market_type and market_type != "binary":
        return None
    if status and status != "active":
        return None

    yes_ask = _to_float(row.get("yes_ask"))
    yes_bid = _to_float(row.get("yes_bid"))
    no_ask = _to_float(row.get("no_ask"))
    no_bid = _to_float(row.get("no_bid"))

    if yes_ask is None:
        yes_ask = _to_float(raw.get("yes_ask_dollars"))
    if yes_bid is None:
        yes_bid = _to_float(raw.get("yes_bid_dollars"))
    if no_ask is None:
        no_ask = _to_float(raw.get("no_ask_dollars"))
    if no_bid is None:
        no_bid = _to_float(raw.get("no_bid_dollars"))

    yes_ask_size = _to_float(raw.get("yes_ask_size_fp")) or _to_float(raw.get("yes_ask_size"))
    yes_bid_size = _to_float(raw.get("yes_bid_size_fp")) or _to_float(raw.get("yes_bid_size"))
    no_ask_size = _to_float(raw.get("no_ask_size_fp")) or _to_float(raw.get("no_ask_size"))
    no_bid_size = _to_float(raw.get("no_bid_size_fp")) or _to_float(raw.get("no_bid_size"))

    if side == "yes":
        asks = _valid_level(yes_ask, yes_ask_size, default_size=100.0) or _valid_level(
            1.0 - no_bid if no_bid is not None else None,
            no_bid_size,
        )
        bids = _valid_level(yes_bid, yes_bid_size, default_size=100.0) or _valid_level(
            1.0 - no_ask if no_ask is not None else None,
            no_ask_size,
        )
    else:
        asks = _valid_level(no_ask, no_ask_size, default_size=100.0) or _valid_level(
            1.0 - yes_bid if yes_bid is not None else None,
            yes_bid_size,
        )
        bids = _valid_level(no_bid, no_bid_size, default_size=100.0) or _valid_level(
            1.0 - yes_ask if yes_ask is not None else None,
            yes_ask_size,
        )

    if not asks and not bids:
        return None

    return {
        "venue": "kalshi",
        "ticker": str(row.get("ticker")),
        "question": row.get("question"),
        "side": side,
        "asks": asks,
        "bids": bids,
    }


def scan_matched_crossvenue_pairs(
    matched_config_path: Path = MATCHED_PREDICTION_MARKETS_PATH,
    polymarket_orderbooks_path: Path = POLYMARKET_ORDERBOOKS_PATH,
    kalshi_current_path: Path = KALSHI_CURRENT_PATH,
    target_size: float = 100.0,
    threshold_bps: float = 100.0,
    fee_config: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if fee_config is None:
        fee_config = get_default_fee_config()

    matched_pairs = load_matched_prediction_pairs(matched_config_path)
    poly_df = load_polymarket_orderbooks(polymarket_orderbooks_path)
    kalshi_df = load_kalshi_current(kalshi_current_path)

    stats = {
        "pairs_total": len(matched_pairs),
        "pairs_found_on_both_venues": 0,
        "pairs_with_usable_buy_sell_paths": 0,
        "flags_emitted": 0,
    }

    flags: list[dict[str, Any]] = []

    for pair in matched_pairs:
        pair_id = pair["pair_id"]

        poly = extract_polymarket_side_books(
            poly_df,
            market_id=pair["polymarket"]["market_id"],
            side=pair["polymarket"]["side"],
        )
        kalshi = extract_kalshi_side_books(
            kalshi_df,
            ticker=pair["kalshi"]["ticker"],
            side=pair["kalshi"]["side"],
        )

        if poly is None or kalshi is None:
            continue

        stats["pairs_found_on_both_venues"] += 1

        usable_paths = 0

        directions = [
            ("polymarket", "kalshi", poly["asks"], kalshi["bids"]),
            ("kalshi", "polymarket", kalshi["asks"], poly["bids"]),
        ]

        for buy_venue, sell_venue, buy_asks, sell_bids in directions:
            if not buy_asks or not sell_bids:
                continue

            flag = scan_cross_venue_market(
                market_id=pair_id,
                buy_venue=buy_venue,
                sell_venue=sell_venue,
                buy_asks=buy_asks,
                sell_bids=sell_bids,
                target_size=target_size,
                fee_config=fee_config,
                threshold_bps=threshold_bps,
            )

            if flag is None:
                continue

            usable_paths += 1
            flag_dict = flag_to_dict(flag)
            flag_dict["pair_metadata"] = {
                "pair_id": pair_id,
                "label": pair.get("label"),
                "polymarket": dict(pair.get("polymarket", {})),
                "kalshi": dict(pair.get("kalshi", {})),
            }
            flags.append(flag_dict)

        if usable_paths > 0:
            stats["pairs_with_usable_buy_sell_paths"] += 1

    stats["flags_emitted"] = len(flags)
    return flags, stats


if __name__ == "__main__":
    flags, stats = scan_matched_crossvenue_pairs()
    print("[INFO] Matched cross-venue scan stats:")
    print(stats)
    print("\n[INFO] Sample flags:")
    for flag in flags[:10]:
        print(flag)
