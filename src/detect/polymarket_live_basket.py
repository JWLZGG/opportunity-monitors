from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from src.config.scanner_fee_config import get_default_fee_config
from src.detect.executable_pricing import get_executable_buy_price
from src.detect.fees import compute_fee_breakdown, compute_notional
from src.detect.polymarket_live_complement import load_polymarket_orderbooks

POLYMARKET_CURRENT_PATH = Path("data/processed/polymarket_markets_current.parquet")


def _r(x: float | None, ndigits: int = 6) -> float | None:
    if x is None:
        return None
    return round(float(x), ndigits)


def _load_current_markets(path: Path = POLYMARKET_CURRENT_PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["market_id", "question", "liquidity"])
    return pd.read_parquet(path).copy()


def discover_basket_families(
    family_specs: list[dict[str, Any]],
    *,
    markets_path: Path = POLYMARKET_CURRENT_PATH,
) -> list[dict[str, Any]]:
    markets_df = _load_current_markets(markets_path)
    if markets_df.empty:
        return []

    families: list[dict[str, Any]] = []
    for spec in family_specs:
        if not isinstance(spec, dict):
            continue

        family_id = str(spec.get("family_id") or "").strip()
        label = str(spec.get("label") or family_id).strip()
        question_regex = str(spec.get("question_regex") or "").strip()
        if not family_id or not question_regex:
            continue

        pattern = re.compile(question_regex, re.IGNORECASE)
        rows: list[dict[str, Any]] = []
        for _, row in markets_df.iterrows():
            question = str(row.get("question") or "").strip()
            market_id = str(row.get("market_id") or "").strip()
            if not question or not market_id or not pattern.match(question):
                continue

            liquidity = row.get("liquidity")
            try:
                liquidity_value = float(liquidity) if liquidity is not None else 0.0
            except (TypeError, ValueError):
                liquidity_value = 0.0

            rows.append(
                {
                    "market_id": market_id,
                    "question": question,
                    "liquidity": liquidity_value,
                }
            )

        rows.sort(key=lambda item: (-item["liquidity"], item["market_id"]))
        if rows:
            families.append(
                {
                    "family_id": family_id,
                    "label": label,
                    "question_regex": question_regex,
                    "markets": rows,
                }
            )

    return families


def _normalize_levels(levels: Any) -> list[dict[str, float]]:
    if levels is None:
        return []
    if isinstance(levels, str):
        try:
            levels = json.loads(levels)
        except json.JSONDecodeError:
            return []
    if not isinstance(levels, list):
        if hasattr(levels, "tolist"):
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
            continue
        try:
            price = float(level["price"])
            size = float(level["size"])
        except (KeyError, TypeError, ValueError):
            continue
        if size <= 0:
            continue
        out.append({"price": price, "size": size})
    out.sort(key=lambda item: item["price"])
    return out


def scan_polymarket_basket_constraints(
    *,
    orderbooks_path: Path,
    families: list[dict[str, Any]],
    target_size: float = 1.0,
    threshold_bps: float = 0.0,
    fee_config: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if fee_config is None:
        fee_config = get_default_fee_config()

    df = load_polymarket_orderbooks(orderbooks_path)
    stats = {
        "families_total": len(families),
        "families_with_complete_books": 0,
        "families_with_executable_baskets": 0,
        "flags_emitted": 0,
    }
    flags: list[dict[str, Any]] = []

    for family in families:
        family_id = str(family.get("family_id") or "unknown_family")
        label = str(family.get("label") or family_id)
        markets = family.get("markets", [])
        if not isinstance(markets, list) or not markets:
            continue

        component_rows: list[dict[str, Any]] = []
        total_buy_price = 0.0
        total_fee_cost = 0.0
        total_levels_used = 0
        complete = True

        for market in markets:
            market_id = str(market.get("market_id") or "")
            question = str(market.get("question") or "")
            subset = df[
                (df["market_id"].astype(str) == market_id)
                & (df["token_side"].astype(str).str.lower() == "yes")
            ]
            if subset.empty:
                complete = False
                break

            asks = _normalize_levels(subset.iloc[0].get("asks"))
            execution = get_executable_buy_price(asks, target_size=target_size)
            if not execution.executable or execution.avg_price is None:
                complete = False
                break

            fee_breakdown = compute_fee_breakdown(
                "polymarket",
                compute_notional(execution.avg_price, target_size),
                fee_config,
            )
            total_buy_price += execution.avg_price
            total_fee_cost += fee_breakdown.total_cost
            total_levels_used += execution.levels_used
            component_rows.append(
                {
                    "market_id": market_id,
                    "question": question,
                    "buy_avg_price": _r(execution.avg_price),
                    "levels_used": execution.levels_used,
                }
            )

        if not complete:
            continue

        stats["families_with_complete_books"] += 1
        stats["families_with_executable_baskets"] += 1

        total_cost_per_unit = total_fee_cost / float(target_size)
        gross_edge = 1.0 - total_buy_price
        net_edge = gross_edge - total_cost_per_unit
        net_edge_bps = net_edge * 10_000.0
        should_flag = net_edge_bps >= float(threshold_bps)
        if not should_flag:
            continue

        flags.append(
            {
                "flag_type": "basket_constraint",
                "market_id": family_id,
                "pair_id": family_id,
                "venue_a": "polymarket",
                "venue_b": None,
                "target_size": float(target_size),
                "threshold_bps": float(threshold_bps),
                "details": {
                    "family_label": label,
                    "component_count": len(component_rows),
                    "basket_buy_price": _r(total_buy_price),
                    "gross_edge": _r(gross_edge),
                    "total_cost": _r(total_cost_per_unit),
                    "net_edge": _r(net_edge),
                    "net_edge_bps": _r(net_edge_bps, 2),
                    "levels_used_total": total_levels_used,
                    "should_flag": True,
                },
                "inputs": {
                    "components": component_rows,
                },
            }
        )

    stats["flags_emitted"] = len(flags)
    return flags, stats
