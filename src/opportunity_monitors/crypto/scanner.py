from __future__ import annotations

from dataclasses import asdict
from statistics import mean, pstdev
from typing import Any

from opportunity_monitors.common import parse_ts, round_float
from opportunity_monitors.crypto.execution import (
    normalize_levels,
    total_base_depth,
    total_quote_depth,
    walk_asks_for_quote_notional,
    walk_bids_for_base_size,
)


def compute_fee_breakdown(venue: str, notional: float, config: dict[str, Any]) -> dict[str, float]:
    venue_cfg = (config.get("venues") or {}).get(venue)
    if venue_cfg is None:
        raise ValueError(f"Missing fee config for venue: {venue}")

    taker_fee_bps = float(venue_cfg.get("taker_fee_bps", 0.0))
    slippage_buffer_bps = float(venue_cfg.get("slippage_buffer_bps", 0.0))
    fixed_buffer = float(venue_cfg.get("fixed_buffer", 0.0))

    trading_fee = notional * (taker_fee_bps / 10_000.0)
    slippage_buffer = notional * (slippage_buffer_bps / 10_000.0)
    total_cost = trading_fee + slippage_buffer + fixed_buffer

    return {
        "trading_fee": trading_fee,
        "slippage_buffer": slippage_buffer,
        "fixed_buffer": fixed_buffer,
        "total_cost": total_cost,
    }


def best_spread_bps(book: dict[str, Any]) -> float | None:
    bids = normalize_levels(book.get("bids"), side="bids")
    asks = normalize_levels(book.get("asks"), side="asks")
    if not bids or not asks:
        return None

    best_bid = bids[0]["price"]
    best_ask = asks[0]["price"]
    mid = (best_bid + best_ask) / 2.0
    if mid <= 0:
        return None

    return ((best_ask - best_bid) / mid) * 10_000.0


def update_spread_history(
    snapshot_rows: list[dict[str, Any]],
    spread_history: dict[tuple[str, str], list[float]],
    *,
    window_size: int,
) -> None:
    for row in snapshot_rows:
        pair_id = str(row.get("pair_id"))
        venue = str(row.get("venue"))
        spread = best_spread_bps(row)
        if spread is None:
            continue

        values = spread_history.setdefault((pair_id, venue), [])
        values.append(spread)
        if len(values) > window_size:
            del values[:-window_size]


def compute_freshness_score(
    books: list[dict[str, Any]],
    *,
    reference_ts_utc: str,
    max_age_seconds: float,
) -> tuple[float, list[float]]:
    reference_ts = parse_ts(reference_ts_utc)
    if reference_ts is None or max_age_seconds <= 0:
        return 0.0, []

    ages: list[float] = []
    for book in books:
        ts = parse_ts(book.get("source_ts_utc")) or parse_ts(book.get("received_ts_utc")) or parse_ts(
            book.get("snapshot_ts_utc")
        )
        if ts is None:
            ages.append(float("inf"))
        else:
            ages.append(max(0.0, (reference_ts - ts).total_seconds()))

    worst_age = max(ages) if ages else float(max_age_seconds)
    score = max(0.0, min(1.0, 1.0 - (worst_age / float(max_age_seconds))))
    return score, ages


def compute_depth_adequacy_score(
    buy_book: dict[str, Any],
    sell_book: dict[str, Any],
    *,
    requested_quote_notional: float,
    required_base_size: float,
    full_multiple: float,
) -> float:
    if requested_quote_notional <= 0 or required_base_size <= 0:
        return 0.0

    if full_multiple <= 1.0:
        full_multiple = 2.0

    buy_ratio = total_quote_depth(buy_book.get("asks", [])) / float(requested_quote_notional)
    sell_ratio = total_base_depth(sell_book.get("bids", [])) / float(required_base_size)
    min_ratio = min(buy_ratio, sell_ratio)

    if min_ratio <= 1.0:
        return 0.0
    if min_ratio >= full_multiple:
        return 1.0
    return max(0.0, min(1.0, (min_ratio - 1.0) / (full_multiple - 1.0)))


def compute_spread_stability_score(
    *,
    pair_id: str,
    buy_venue: str,
    sell_venue: str,
    spread_history: dict[tuple[str, str], list[float]] | None,
    scale_bps: float,
) -> float:
    if not spread_history:
        return 0.5

    series = spread_history.get((pair_id, buy_venue), []) + spread_history.get((pair_id, sell_venue), [])
    if len(series) < 2:
        return 0.5

    volatility = pstdev(series)
    scale = max(0.1, float(scale_bps))
    return max(0.0, min(1.0, 1.0 / (1.0 + (volatility / scale))))


def evaluate_opportunity(
    *,
    pair_id: str,
    buy_book: dict[str, Any],
    sell_book: dict[str, Any],
    trade_size: float,
    config: dict[str, Any],
    detected_ts_utc: str,
    spread_history: dict[tuple[str, str], list[float]] | None,
) -> dict[str, Any]:
    scanner_cfg = config.get("scanner", {})
    buy_result = walk_asks_for_quote_notional(buy_book.get("asks", []), quote_notional=trade_size)
    if not buy_result.executable or buy_result.avg_price is None:
        return {"executable": False, "buy_result": asdict(buy_result), "sell_result": None}

    sell_result = walk_bids_for_base_size(sell_book.get("bids", []), base_size=buy_result.base_filled)
    if not sell_result.executable or sell_result.avg_price is None:
        return {
            "executable": False,
            "buy_result": asdict(buy_result),
            "sell_result": asdict(sell_result),
        }

    buy_fee = compute_fee_breakdown(str(buy_book.get("venue")), buy_result.quote_spent, config)
    sell_fee = compute_fee_breakdown(str(sell_book.get("venue")), sell_result.quote_proceeds, config)

    gross_edge = sell_result.quote_proceeds - buy_result.quote_spent
    total_cost = buy_fee["total_cost"] + sell_fee["total_cost"]
    net_edge = gross_edge - total_cost
    net_edge_bps = (net_edge / float(trade_size)) * 10_000.0

    freshness_score, ages = compute_freshness_score(
        [buy_book, sell_book],
        reference_ts_utc=detected_ts_utc,
        max_age_seconds=float(scanner_cfg.get("max_data_age_seconds", 10.0)),
    )
    depth_score = compute_depth_adequacy_score(
        buy_book,
        sell_book,
        requested_quote_notional=trade_size,
        required_base_size=buy_result.base_filled,
        full_multiple=float(scanner_cfg.get("depth_full_multiple", 2.0)),
    )
    stability_score = compute_spread_stability_score(
        pair_id=pair_id,
        buy_venue=str(buy_book.get("venue")),
        sell_venue=str(sell_book.get("venue")),
        spread_history=spread_history,
        scale_bps=float(scanner_cfg.get("spread_stability_scale_bps", 5.0)),
    )

    weights = scanner_cfg.get("confidence_weights", {})
    freshness_weight = float(weights.get("freshness", 0.4))
    depth_weight = float(weights.get("depth_adequacy", 0.35))
    stability_weight = float(weights.get("spread_stability", 0.25))
    total_weight = freshness_weight + depth_weight + stability_weight or 1.0
    confidence_score = (
        freshness_score * freshness_weight
        + depth_score * depth_weight
        + stability_score * stability_weight
    ) / total_weight

    return {
        "executable": True,
        "buy_result": asdict(buy_result),
        "sell_result": asdict(sell_result),
        "buy_fee": buy_fee,
        "sell_fee": sell_fee,
        "gross_edge": gross_edge,
        "total_cost": total_cost,
        "net_edge": net_edge,
        "net_edge_bps": net_edge_bps,
        "freshness_score": freshness_score,
        "depth_adequacy_score": depth_score,
        "spread_stability_score": stability_score,
        "confidence_score": confidence_score,
        "book_ages_seconds": ages,
    }


def build_flag(
    *,
    pair_id: str,
    buy_book: dict[str, Any],
    sell_book: dict[str, Any],
    trade_size: float,
    threshold_bps: float,
    detected_ts_utc: str,
    evaluation: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any] | None:
    if not evaluation.get("executable"):
        return None

    scanner_cfg = config.get("scanner", {})
    if float(evaluation.get("net_edge_bps", 0.0)) < float(threshold_bps):
        return None
    if float(evaluation.get("confidence_score", 0.0)) < float(
        scanner_cfg.get("min_confidence_score", 0.0)
    ):
        return None

    return {
        "timestamp": detected_ts_utc,
        "detected_ts_utc": detected_ts_utc,
        "source": None,
        "flag_type": "crypto_cross_exchange_arb",
        "market_id": pair_id,
        "pair_id": pair_id,
        "venue_a": buy_book.get("venue"),
        "venue_b": sell_book.get("venue"),
        "target_size": float(trade_size),
        "threshold_bps": float(threshold_bps),
        "details": {
            "buy_exec_price": round_float(buy_book.get("best_ask"), 8),
            "sell_exec_price": round_float(sell_book.get("best_bid"), 8),
            "buy_average_price": round_float(evaluation["buy_result"].get("avg_price"), 8),
            "sell_average_price": round_float(evaluation["sell_result"].get("avg_price"), 8),
            "base_size": round_float(evaluation["buy_result"].get("base_filled"), 8),
            "gross_edge": round_float(evaluation.get("gross_edge"), 8),
            "total_cost": round_float(evaluation.get("total_cost"), 8),
            "net_edge": round_float(evaluation.get("net_edge"), 8),
            "net_edge_bps": round_float(evaluation.get("net_edge_bps"), 4),
            "confidence_score": round_float(evaluation.get("confidence_score"), 6),
            "freshness_score": round_float(evaluation.get("freshness_score"), 6),
            "depth_adequacy_score": round_float(evaluation.get("depth_adequacy_score"), 6),
            "spread_stability_score": round_float(evaluation.get("spread_stability_score"), 6),
        },
        "inputs": {
            "buy_book": {
                "venue": buy_book.get("venue"),
                "exchange_symbol": buy_book.get("exchange_symbol"),
                "source_ts_utc": buy_book.get("source_ts_utc"),
                "received_ts_utc": buy_book.get("received_ts_utc"),
                "bids": buy_book.get("bids", []),
                "asks": buy_book.get("asks", []),
            },
            "sell_book": {
                "venue": sell_book.get("venue"),
                "exchange_symbol": sell_book.get("exchange_symbol"),
                "source_ts_utc": sell_book.get("source_ts_utc"),
                "received_ts_utc": sell_book.get("received_ts_utc"),
                "bids": sell_book.get("bids", []),
                "asks": sell_book.get("asks", []),
            },
            "buy_fee": evaluation.get("buy_fee"),
            "sell_fee": evaluation.get("sell_fee"),
        },
    }


def scan_snapshot_rows(
    snapshot_rows: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    detected_ts_utc: str,
    spread_history: dict[tuple[str, str], list[float]] | None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    trade_sizes = [float(x) for x in config.get("trade_sizes_usd", [100.0, 500.0, 2000.0])]
    threshold_bps = float(config.get("scanner", {}).get("min_edge_bps", 5.0))

    by_pair: dict[str, list[dict[str, Any]]] = {}
    for row in snapshot_rows:
        by_pair.setdefault(str(row.get("pair_id")), []).append(row)

    flags: list[dict[str, Any]] = []
    stats = {
        "pairs_total": len(by_pair),
        "books_total": len(snapshot_rows),
        "candidate_paths": 0,
        "executable_paths": 0,
        "flags_emitted": 0,
    }

    for pair_id, books in by_pair.items():
        for buy_book in books:
            for sell_book in books:
                if str(buy_book.get("venue")) == str(sell_book.get("venue")):
                    continue
                for trade_size in trade_sizes:
                    stats["candidate_paths"] += 1
                    evaluation = evaluate_opportunity(
                        pair_id=pair_id,
                        buy_book=buy_book,
                        sell_book=sell_book,
                        trade_size=trade_size,
                        config=config,
                        detected_ts_utc=detected_ts_utc,
                        spread_history=spread_history,
                    )
                    if evaluation.get("executable"):
                        stats["executable_paths"] += 1
                    flag = build_flag(
                        pair_id=pair_id,
                        buy_book=buy_book,
                        sell_book=sell_book,
                        trade_size=trade_size,
                        threshold_bps=threshold_bps,
                        detected_ts_utc=detected_ts_utc,
                        evaluation=evaluation,
                        config=config,
                    )
                    if flag is not None:
                        flags.append(flag)

    stats["flags_emitted"] = len(flags)
    return flags, stats


def rank_flags(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _key(flag: dict[str, Any]) -> tuple[float, float]:
        details = flag.get("details", {})
        if not isinstance(details, dict):
            return (float("-inf"), float("-inf"))
        return (
            float(details.get("net_edge", float("-inf"))),
            float(details.get("confidence_score", float("-inf"))),
        )

    return sorted(flags, key=_key, reverse=True)


def average_confidence(flags: list[dict[str, Any]]) -> float | None:
    values = []
    for flag in flags:
        details = flag.get("details", {})
        if not isinstance(details, dict):
            continue
        value = details.get("confidence_score")
        if value is None:
            continue
        values.append(float(value))
    if not values:
        return None
    return mean(values)
