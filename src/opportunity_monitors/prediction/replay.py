from __future__ import annotations

import csv
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

from opportunity_monitors.common import ensure_dir, load_yaml, parse_ts, read_jsonl, round_float, write_json
from src.config.scanner_fee_config import get_default_fee_config
from src.detect.edge import compute_complement_edge, compute_cross_venue_edge
from src.detect.executable_pricing import get_executable_buy_price, get_executable_sell_price
from src.detect.fees import compute_fee_breakdown, compute_notional
from src.detect.kalshi_live_complement import extract_kalshi_top_book, load_kalshi_current_markets
from src.detect.polymarket_live_complement import (
    load_polymarket_orderbooks as load_polymarket_complement_orderbooks,
    pair_market_books,
)
from src.detect.polymarket_live_crossvenue import (
    extract_kalshi_side_books,
    extract_polymarket_side_books,
    load_kalshi_current,
    load_polymarket_orderbooks as load_polymarket_crossvenue_orderbooks,
)
from src.ingest.kalshi_current import SNAPSHOT_DIR as KALSHI_SNAPSHOT_DIR
from src.ingest.polymarket_orderbook import SNAPSHOT_DIR as POLYMARKET_SNAPSHOT_DIR
from src.utils.matched_markets import MATCHED_PREDICTION_MARKETS_PATH, load_matched_prediction_pairs

CONFIG_PATH = Path("configs/prediction_scanner.yaml")
FEE_CONFIG = get_default_fee_config()
POLYMARKET_SNAPSHOT_RE = re.compile(
    r"polymarket_orderbooks_(\d{8})T(\d{6})(\d{0,6})(?:Z|\+0000)?(?:_[^.]+)?\.parquet$"
)
KALSHI_SNAPSHOT_RE = re.compile(
    r"kalshi_markets_current_(\d{8})T(\d{6})(\d{0,6})(?:Z|\+0000)?\.parquet$"
)


@dataclass
class PredictionReplayRow:
    flag_type: str
    market_id: str
    pair_id: str | None
    target_size: float
    size_bucket: str
    latency_seconds: float
    source: str | None
    detected_ts_utc: str | None
    replay_mode: str
    replay_status: str
    snapshot_output_path: str | None
    later_polymarket_snapshot_path: str | None
    later_kalshi_snapshot_path: str | None
    later_snapshot_ts_utc: str | None
    observed_state_found: bool
    replayable: bool
    later_state_executable: bool
    original_net_edge: float | None
    original_net_edge_bps: float | None
    replayed_buy_price: float | None
    replayed_sell_price: float | None
    replayed_gross_edge: float | None
    replayed_total_cost: float | None
    replayed_net_edge: float | None
    replayed_net_edge_bps: float | None
    still_positive: bool
    false_positive: bool


def load_prediction_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    return load_yaml(path)


def _paths(config: dict[str, Any]) -> dict[str, Path]:
    raw = config.get("paths", {})
    return {
        "opportunity_log_path": Path(
            str(raw.get("opportunity_log_path", "logs/prediction_monitor_opportunities.jsonl"))
        ),
        "rows_csv": Path("artifacts/outputs/replay_prediction_rows.csv"),
        "summary_json": Path("artifacts/outputs/replay_prediction_summary.json"),
        "summary_md": Path("reports/replay_prediction_summary.md"),
    }


def _size_bucket(target_size: float) -> str:
    if target_size <= 10.0:
        return "small"
    if target_size <= 100.0:
        return "medium"
    return "large"


def _extract_pair_id(flag: dict[str, Any]) -> str | None:
    if flag.get("pair_id") is not None:
        return str(flag["pair_id"])

    market_id = str(flag.get("market_id") or "")
    if str(flag.get("flag_type") or "") == "cross_venue_divergence" and market_id:
        return market_id
    return None


def _extract_detection_ts(flag: dict[str, Any]) -> datetime | None:
    return (
        parse_ts(flag.get("detected_ts_utc"))
        or parse_ts(flag.get("timestamp"))
        or parse_ts(flag.get("ts_utc"))
    )


def _parse_snapshot_timestamp(path: Path, pattern: re.Pattern[str]) -> datetime | None:
    match = pattern.match(path.name)
    if not match:
        return None

    date_part, time_part, micros = match.groups()
    micros = (micros or "").ljust(6, "0")
    try:
        dt = datetime.strptime(date_part + time_part + micros, "%Y%m%d%H%M%S%f")
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC)


@lru_cache(maxsize=32)
def _snapshot_index(snapshot_dir_str: str, kind: str) -> tuple[tuple[str, str], ...]:
    snapshot_dir = Path(snapshot_dir_str)
    if not snapshot_dir.exists():
        return tuple()

    if kind == "polymarket":
        pattern = POLYMARKET_SNAPSHOT_RE
        glob_pattern = "polymarket_orderbooks_*.parquet"
    elif kind == "kalshi":
        pattern = KALSHI_SNAPSHOT_RE
        glob_pattern = "kalshi_markets_current_*.parquet"
    else:
        raise ValueError(f"Unknown snapshot kind: {kind}")

    items: list[tuple[str, str]] = []
    for path in snapshot_dir.glob(glob_pattern):
        ts = _parse_snapshot_timestamp(path, pattern)
        if ts is None:
            continue
        items.append((ts.isoformat(), str(path)))

    items.sort()
    return tuple(items)


def _candidate_snapshot_dirs(
    primary_ref: str | None,
    *,
    kind: str,
) -> list[Path]:
    candidates: list[Path] = []
    if primary_ref:
        primary_path = Path(primary_ref)
        if primary_path.parent not in candidates:
            candidates.append(primary_path.parent)

    default_dir = POLYMARKET_SNAPSHOT_DIR if kind == "polymarket" else KALSHI_SNAPSHOT_DIR
    if default_dir not in candidates:
        candidates.append(default_dir)
    return candidates


def _find_later_snapshot(
    *,
    primary_ref: str | None,
    detected_ts: datetime | None,
    latency_seconds: float,
    kind: str,
) -> tuple[Path | None, datetime | None]:
    if detected_ts is None:
        return None, None

    target_ts = detected_ts + timedelta(seconds=float(latency_seconds))
    for snapshot_dir in _candidate_snapshot_dirs(primary_ref, kind=kind):
        for ts_iso, path_str in _snapshot_index(str(snapshot_dir), kind):
            ts = datetime.fromisoformat(ts_iso)
            if ts >= target_ts:
                return Path(path_str), ts
    return None, None


@lru_cache(maxsize=64)
def _load_paired_polymarket_books(snapshot_path_str: str) -> dict[str, dict[str, Any]]:
    df = load_polymarket_complement_orderbooks(Path(snapshot_path_str))
    return {str(item["market_id"]): item for item in pair_market_books(df)}


@lru_cache(maxsize=64)
def _load_kalshi_snapshot_tops(snapshot_path_str: str) -> dict[str, dict[str, Any]]:
    df = load_kalshi_current_markets(Path(snapshot_path_str))
    out: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        top_book = extract_kalshi_top_book(row)
        if top_book is None:
            continue
        out[str(top_book["market_id"])] = top_book
    return out


@lru_cache(maxsize=64)
def _load_polymarket_crossvenue_books(snapshot_path_str: str) -> Any:
    return load_polymarket_crossvenue_orderbooks(Path(snapshot_path_str))


@lru_cache(maxsize=64)
def _load_kalshi_crossvenue_books(snapshot_path_str: str) -> Any:
    return load_kalshi_current(Path(snapshot_path_str))


@lru_cache(maxsize=1)
def _matched_pair_lookup() -> dict[str, dict[str, Any]]:
    return {
        str(pair["pair_id"]): pair
        for pair in load_matched_prediction_pairs(MATCHED_PREDICTION_MARKETS_PATH)
    }


def _resolve_pair_metadata(flag: dict[str, Any], pair_id: str | None) -> dict[str, Any] | None:
    pair_metadata = flag.get("pair_metadata")
    if isinstance(pair_metadata, dict):
        polymarket = pair_metadata.get("polymarket")
        kalshi = pair_metadata.get("kalshi")
        if isinstance(polymarket, dict) and isinstance(kalshi, dict):
            return pair_metadata

    if pair_id is None:
        return None
    return _matched_pair_lookup().get(pair_id)


def _complement_replay_payload(
    *,
    venue: str,
    yes_asks: list[dict[str, Any]],
    no_asks: list[dict[str, Any]],
    target_size: float,
    original_net_edge: float,
) -> dict[str, Any]:
    yes_result = get_executable_buy_price(yes_asks, target_size=target_size)
    no_result = get_executable_buy_price(no_asks, target_size=target_size)

    if (
        not yes_result.executable
        or not no_result.executable
        or yes_result.avg_price is None
        or no_result.avg_price is None
    ):
        return {
            "replay_status": "insufficient_later_liquidity",
            "replayable": False,
            "later_state_executable": False,
            "replayed_buy_price": None,
            "replayed_sell_price": None,
            "replayed_gross_edge": None,
            "replayed_total_cost": None,
            "replayed_net_edge": None,
            "replayed_net_edge_bps": None,
            "still_positive": False,
            "false_positive": False,
        }

    yes_notional = compute_notional(yes_result.avg_price, target_size)
    no_notional = compute_notional(no_result.avg_price, target_size)
    yes_fee = compute_fee_breakdown(venue, yes_notional, FEE_CONFIG)
    no_fee = compute_fee_breakdown(venue, no_notional, FEE_CONFIG)
    total_cost_per_unit = (yes_fee.total_cost + no_fee.total_cost) / float(target_size)
    edge_result = compute_complement_edge(
        yes_buy_price=yes_result.avg_price,
        no_buy_price=no_result.avg_price,
        total_cost=total_cost_per_unit,
        threshold_bps=0.0,
    )

    still_positive = edge_result.net_edge > 0.0
    false_positive = original_net_edge > 0.0 and edge_result.net_edge <= 0.0

    return {
        "replay_status": "still_positive" if still_positive else "false_positive",
        "replayable": True,
        "later_state_executable": True,
        "replayed_buy_price": round_float(yes_result.avg_price + no_result.avg_price),
        "replayed_sell_price": 1.0,
        "replayed_gross_edge": round_float(edge_result.gross_edge),
        "replayed_total_cost": round_float(edge_result.total_cost),
        "replayed_net_edge": round_float(edge_result.net_edge),
        "replayed_net_edge_bps": round_float(edge_result.net_edge_bps),
        "still_positive": still_positive,
        "false_positive": false_positive,
    }


def _crossvenue_replay_payload(
    *,
    buy_venue: str,
    sell_venue: str,
    buy_asks: list[dict[str, Any]],
    sell_bids: list[dict[str, Any]],
    target_size: float,
    original_net_edge: float,
) -> dict[str, Any]:
    buy_result = get_executable_buy_price(buy_asks, target_size=target_size)
    sell_result = get_executable_sell_price(sell_bids, target_size=target_size)

    if (
        not buy_result.executable
        or not sell_result.executable
        or buy_result.avg_price is None
        or sell_result.avg_price is None
    ):
        return {
            "replay_status": "insufficient_later_liquidity",
            "replayable": False,
            "later_state_executable": False,
            "replayed_buy_price": None,
            "replayed_sell_price": None,
            "replayed_gross_edge": None,
            "replayed_total_cost": None,
            "replayed_net_edge": None,
            "replayed_net_edge_bps": None,
            "still_positive": False,
            "false_positive": False,
        }

    buy_notional = compute_notional(buy_result.avg_price, target_size)
    sell_notional = compute_notional(sell_result.avg_price, target_size)
    buy_fee = compute_fee_breakdown(buy_venue, buy_notional, FEE_CONFIG)
    sell_fee = compute_fee_breakdown(sell_venue, sell_notional, FEE_CONFIG)
    total_cost_per_unit = (buy_fee.total_cost + sell_fee.total_cost) / float(target_size)
    edge_result = compute_cross_venue_edge(
        buy_price=buy_result.avg_price,
        sell_price=sell_result.avg_price,
        total_cost=total_cost_per_unit,
        threshold_bps=0.0,
    )

    still_positive = edge_result.net_edge > 0.0
    false_positive = original_net_edge > 0.0 and edge_result.net_edge <= 0.0

    return {
        "replay_status": "still_positive" if still_positive else "false_positive",
        "replayable": True,
        "later_state_executable": True,
        "replayed_buy_price": round_float(buy_result.avg_price),
        "replayed_sell_price": round_float(sell_result.avg_price),
        "replayed_gross_edge": round_float(edge_result.gross_edge),
        "replayed_total_cost": round_float(edge_result.total_cost),
        "replayed_net_edge": round_float(edge_result.net_edge),
        "replayed_net_edge_bps": round_float(edge_result.net_edge_bps),
        "still_positive": still_positive,
        "false_positive": false_positive,
    }


def _basket_replay_payload(
    *,
    basket_markets: list[dict[str, Any]],
    target_size: float,
    original_net_edge: float,
) -> dict[str, Any]:
    total_buy_price = 0.0
    total_fee_cost = 0.0
    for market in basket_markets:
        asks = market.get("yes_asks")
        if not isinstance(asks, list):
            return {
                "replay_status": "market_missing_in_later_snapshot",
                "replayable": False,
                "later_state_executable": False,
                "replayed_buy_price": None,
                "replayed_sell_price": None,
                "replayed_gross_edge": None,
                "replayed_total_cost": None,
                "replayed_net_edge": None,
                "replayed_net_edge_bps": None,
                "still_positive": False,
                "false_positive": False,
            }

        buy_result = get_executable_buy_price(asks, target_size=target_size)
        if not buy_result.executable or buy_result.avg_price is None:
            return {
                "replay_status": "insufficient_later_liquidity",
                "replayable": False,
                "later_state_executable": False,
                "replayed_buy_price": None,
                "replayed_sell_price": None,
                "replayed_gross_edge": None,
                "replayed_total_cost": None,
                "replayed_net_edge": None,
                "replayed_net_edge_bps": None,
                "still_positive": False,
                "false_positive": False,
            }

        total_buy_price += buy_result.avg_price
        fee_breakdown = compute_fee_breakdown(
            "polymarket",
            compute_notional(buy_result.avg_price, target_size),
            FEE_CONFIG,
        )
        total_fee_cost += fee_breakdown.total_cost

    total_cost_per_unit = total_fee_cost / float(target_size)
    gross_edge = 1.0 - total_buy_price
    net_edge = gross_edge - total_cost_per_unit
    net_edge_bps = net_edge * 10_000.0
    still_positive = net_edge > 0.0
    false_positive = original_net_edge > 0.0 and net_edge <= 0.0
    return {
        "replay_status": "still_positive" if still_positive else "false_positive",
        "replayable": True,
        "later_state_executable": True,
        "replayed_buy_price": round_float(total_buy_price),
        "replayed_sell_price": 1.0,
        "replayed_gross_edge": round_float(gross_edge),
        "replayed_total_cost": round_float(total_cost_per_unit),
        "replayed_net_edge": round_float(net_edge),
        "replayed_net_edge_bps": round_float(net_edge_bps),
        "still_positive": still_positive,
        "false_positive": false_positive,
    }


def _unsupported_row(flag: dict[str, Any], *, latency_seconds: float, reason: str) -> PredictionReplayRow:
    detected_ts = _extract_detection_ts(flag)
    details = flag.get("details", {})
    if not isinstance(details, dict):
        details = {}

    return PredictionReplayRow(
        flag_type=str(flag.get("flag_type") or "unknown"),
        market_id=str(flag.get("market_id") or flag.get("pair_id") or "unknown"),
        pair_id=_extract_pair_id(flag),
        target_size=float(flag.get("target_size", 0.0)),
        size_bucket=_size_bucket(float(flag.get("target_size", 0.0))),
        latency_seconds=float(latency_seconds),
        source=str(flag.get("source")) if flag.get("source") is not None else None,
        detected_ts_utc=detected_ts.isoformat() if detected_ts is not None else None,
        replay_mode="unsupported",
        replay_status=reason,
        snapshot_output_path=str(flag.get("snapshot_output_path")) if flag.get("snapshot_output_path") else None,
        later_polymarket_snapshot_path=None,
        later_kalshi_snapshot_path=None,
        later_snapshot_ts_utc=None,
        observed_state_found=False,
        replayable=False,
        later_state_executable=False,
        original_net_edge=round_float(details.get("net_edge")),
        original_net_edge_bps=round_float(details.get("net_edge_bps")),
        replayed_buy_price=None,
        replayed_sell_price=None,
        replayed_gross_edge=None,
        replayed_total_cost=None,
        replayed_net_edge=None,
        replayed_net_edge_bps=None,
        still_positive=False,
        false_positive=False,
    )


def replay_flag(flag: dict[str, Any], *, latency_seconds: float) -> PredictionReplayRow:
    details = flag.get("details", {})
    if not isinstance(details, dict):
        details = {}

    detected_ts = _extract_detection_ts(flag)
    flag_type = str(flag.get("flag_type") or "unknown")
    target_size = float(flag.get("target_size", 0.0))
    source_snapshot_path = (
        str(flag.get("snapshot_output_path")) if flag.get("snapshot_output_path") else None
    )
    original_net_edge = float(details.get("net_edge", 0.0))
    snapshot_refs = flag.get("snapshot_refs", {})
    if not isinstance(snapshot_refs, dict):
        snapshot_refs = {}

    base = {
        "flag_type": flag_type,
        "market_id": str(flag.get("market_id") or flag.get("pair_id") or "unknown"),
        "pair_id": _extract_pair_id(flag),
        "target_size": target_size,
        "size_bucket": _size_bucket(target_size),
        "latency_seconds": float(latency_seconds),
        "source": str(flag.get("source")) if flag.get("source") is not None else None,
        "detected_ts_utc": detected_ts.isoformat() if detected_ts is not None else None,
        "snapshot_output_path": source_snapshot_path,
        "original_net_edge": round_float(details.get("net_edge")),
        "original_net_edge_bps": round_float(details.get("net_edge_bps")),
    }

    if detected_ts is None:
        return PredictionReplayRow(
            replay_mode="unsupported",
            replay_status="missing_detection_metadata",
            later_polymarket_snapshot_path=None,
            later_kalshi_snapshot_path=None,
            later_snapshot_ts_utc=None,
            observed_state_found=False,
            replayable=False,
            later_state_executable=False,
            replayed_buy_price=None,
            replayed_sell_price=None,
            replayed_gross_edge=None,
            replayed_total_cost=None,
            replayed_net_edge=None,
            replayed_net_edge_bps=None,
            still_positive=False,
            false_positive=False,
            **base,
        )

    if flag_type == "complement_sanity":
        venue = str(flag.get("venue_a") or "").lower()
        if venue == "polymarket":
            later_poly_path, later_poly_ts = _find_later_snapshot(
                primary_ref=str(snapshot_refs.get("polymarket_complement_snapshot") or source_snapshot_path or ""),
                detected_ts=detected_ts,
                latency_seconds=latency_seconds,
                kind="polymarket",
            )
            if later_poly_path is None:
                return PredictionReplayRow(
                    replay_mode="observed_latency_replay",
                    replay_status="missing_later_snapshot",
                    later_polymarket_snapshot_path=None,
                    later_kalshi_snapshot_path=None,
                    later_snapshot_ts_utc=None,
                    observed_state_found=False,
                    replayable=False,
                    later_state_executable=False,
                    replayed_buy_price=None,
                    replayed_sell_price=None,
                    replayed_gross_edge=None,
                    replayed_total_cost=None,
                    replayed_net_edge=None,
                    replayed_net_edge_bps=None,
                    still_positive=False,
                    false_positive=False,
                    **base,
                )

            market = _load_paired_polymarket_books(str(later_poly_path)).get(base["market_id"])
            if market is None:
                return PredictionReplayRow(
                    replay_mode="observed_latency_replay",
                    replay_status="market_missing_in_later_snapshot",
                    later_polymarket_snapshot_path=str(later_poly_path),
                    later_kalshi_snapshot_path=None,
                    later_snapshot_ts_utc=later_poly_ts.isoformat() if later_poly_ts else None,
                    observed_state_found=False,
                    replayable=False,
                    later_state_executable=False,
                    replayed_buy_price=None,
                    replayed_sell_price=None,
                    replayed_gross_edge=None,
                    replayed_total_cost=None,
                    replayed_net_edge=None,
                    replayed_net_edge_bps=None,
                    still_positive=False,
                    false_positive=False,
                    **base,
                )

            replay = _complement_replay_payload(
                venue="polymarket",
                yes_asks=market["yes_asks"],
                no_asks=market["no_asks"],
                target_size=target_size,
                original_net_edge=original_net_edge,
            )
            return PredictionReplayRow(
                replay_mode="observed_latency_replay",
                later_polymarket_snapshot_path=str(later_poly_path),
                later_kalshi_snapshot_path=None,
                later_snapshot_ts_utc=later_poly_ts.isoformat() if later_poly_ts else None,
                observed_state_found=True,
                **replay,
                **base,
            )

        if venue == "kalshi":
            later_kalshi_path, later_kalshi_ts = _find_later_snapshot(
                primary_ref=str(snapshot_refs.get("kalshi_snapshot") or ""),
                detected_ts=detected_ts,
                latency_seconds=latency_seconds,
                kind="kalshi",
            )
            if later_kalshi_path is None:
                return PredictionReplayRow(
                    replay_mode="observed_latency_replay",
                    replay_status="missing_later_snapshot",
                    later_polymarket_snapshot_path=None,
                    later_kalshi_snapshot_path=None,
                    later_snapshot_ts_utc=None,
                    observed_state_found=False,
                    replayable=False,
                    later_state_executable=False,
                    replayed_buy_price=None,
                    replayed_sell_price=None,
                    replayed_gross_edge=None,
                    replayed_total_cost=None,
                    replayed_net_edge=None,
                    replayed_net_edge_bps=None,
                    still_positive=False,
                    false_positive=False,
                    **base,
                )

            top_book = _load_kalshi_snapshot_tops(str(later_kalshi_path)).get(base["market_id"])
            if top_book is None:
                return PredictionReplayRow(
                    replay_mode="observed_latency_replay",
                    replay_status="market_missing_in_later_snapshot",
                    later_polymarket_snapshot_path=None,
                    later_kalshi_snapshot_path=str(later_kalshi_path),
                    later_snapshot_ts_utc=later_kalshi_ts.isoformat() if later_kalshi_ts else None,
                    observed_state_found=False,
                    replayable=False,
                    later_state_executable=False,
                    replayed_buy_price=None,
                    replayed_sell_price=None,
                    replayed_gross_edge=None,
                    replayed_total_cost=None,
                    replayed_net_edge=None,
                    replayed_net_edge_bps=None,
                    still_positive=False,
                    false_positive=False,
                    **base,
                )

            replay = _complement_replay_payload(
                venue="kalshi",
                yes_asks=top_book["yes_asks"],
                no_asks=top_book["no_asks"],
                target_size=target_size,
                original_net_edge=original_net_edge,
            )
            return PredictionReplayRow(
                replay_mode="observed_latency_replay",
                later_polymarket_snapshot_path=None,
                later_kalshi_snapshot_path=str(later_kalshi_path),
                later_snapshot_ts_utc=later_kalshi_ts.isoformat() if later_kalshi_ts else None,
                observed_state_found=True,
                **replay,
                **base,
            )

        return _unsupported_row(flag, latency_seconds=latency_seconds, reason="unsupported_complement_venue")

    if flag_type == "cross_venue_divergence":
        pair = _resolve_pair_metadata(flag, base["pair_id"])
        if pair is None:
            return _unsupported_row(flag, latency_seconds=latency_seconds, reason="missing_pair_metadata")

        later_poly_path, later_poly_ts = _find_later_snapshot(
            primary_ref=str(snapshot_refs.get("crossvenue_snapshot") or source_snapshot_path or ""),
            detected_ts=detected_ts,
            latency_seconds=latency_seconds,
            kind="polymarket",
        )
        later_kalshi_path, later_kalshi_ts = _find_later_snapshot(
            primary_ref=str(snapshot_refs.get("kalshi_snapshot") or ""),
            detected_ts=detected_ts,
            latency_seconds=latency_seconds,
            kind="kalshi",
        )
        if later_poly_path is None or later_kalshi_path is None:
            return PredictionReplayRow(
                replay_mode="observed_latency_replay",
                replay_status="missing_later_snapshot",
                later_polymarket_snapshot_path=str(later_poly_path) if later_poly_path else None,
                later_kalshi_snapshot_path=str(later_kalshi_path) if later_kalshi_path else None,
                later_snapshot_ts_utc=None,
                observed_state_found=False,
                replayable=False,
                later_state_executable=False,
                replayed_buy_price=None,
                replayed_sell_price=None,
                replayed_gross_edge=None,
                replayed_total_cost=None,
                replayed_net_edge=None,
                replayed_net_edge_bps=None,
                still_positive=False,
                false_positive=False,
                **base,
            )

        poly_df = _load_polymarket_crossvenue_books(str(later_poly_path))
        kalshi_df = _load_kalshi_crossvenue_books(str(later_kalshi_path))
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
            return PredictionReplayRow(
                replay_mode="observed_latency_replay",
                replay_status="market_missing_in_later_snapshot",
                later_polymarket_snapshot_path=str(later_poly_path),
                later_kalshi_snapshot_path=str(later_kalshi_path),
                later_snapshot_ts_utc=max(
                    later_poly_ts.isoformat() if later_poly_ts else "",
                    later_kalshi_ts.isoformat() if later_kalshi_ts else "",
                )
                or None,
                observed_state_found=False,
                replayable=False,
                later_state_executable=False,
                replayed_buy_price=None,
                replayed_sell_price=None,
                replayed_gross_edge=None,
                replayed_total_cost=None,
                replayed_net_edge=None,
                replayed_net_edge_bps=None,
                still_positive=False,
                false_positive=False,
                **base,
            )

        buy_venue = str(flag.get("venue_a") or "")
        sell_venue = str(flag.get("venue_b") or "")
        if buy_venue == "polymarket":
            buy_asks = poly["asks"]
            sell_bids = kalshi["bids"]
        elif buy_venue == "kalshi":
            buy_asks = kalshi["asks"]
            sell_bids = poly["bids"]
        else:
            return _unsupported_row(flag, latency_seconds=latency_seconds, reason="unsupported_crossvenue_direction")

        replay = _crossvenue_replay_payload(
            buy_venue=buy_venue,
            sell_venue=sell_venue,
            buy_asks=buy_asks,
            sell_bids=sell_bids,
            target_size=target_size,
            original_net_edge=original_net_edge,
        )
        return PredictionReplayRow(
            replay_mode="observed_latency_replay",
            later_polymarket_snapshot_path=str(later_poly_path),
            later_kalshi_snapshot_path=str(later_kalshi_path),
            later_snapshot_ts_utc=max(
                later_poly_ts.isoformat() if later_poly_ts else "",
                later_kalshi_ts.isoformat() if later_kalshi_ts else "",
            )
            or None,
            observed_state_found=True,
            **replay,
            **base,
        )

    if flag_type == "basket_constraint":
        components = flag.get("inputs", {}).get("components", [])
        if not isinstance(components, list) or not components:
            return _unsupported_row(flag, latency_seconds=latency_seconds, reason="missing_basket_metadata")

        later_poly_path, later_poly_ts = _find_later_snapshot(
            primary_ref=str(snapshot_refs.get("basket_snapshot") or source_snapshot_path or ""),
            detected_ts=detected_ts,
            latency_seconds=latency_seconds,
            kind="polymarket",
        )
        if later_poly_path is None:
            return PredictionReplayRow(
                replay_mode="observed_latency_replay",
                replay_status="missing_later_snapshot",
                later_polymarket_snapshot_path=None,
                later_kalshi_snapshot_path=None,
                later_snapshot_ts_utc=None,
                observed_state_found=False,
                replayable=False,
                later_state_executable=False,
                replayed_buy_price=None,
                replayed_sell_price=None,
                replayed_gross_edge=None,
                replayed_total_cost=None,
                replayed_net_edge=None,
                replayed_net_edge_bps=None,
                still_positive=False,
                false_positive=False,
                **base,
            )

        orderbooks = _load_paired_polymarket_books(str(later_poly_path))
        basket_markets: list[dict[str, Any]] = []
        for component in components:
            market_id = str(component.get("market_id") or "")
            market = orderbooks.get(market_id)
            if market is None:
                return PredictionReplayRow(
                    replay_mode="observed_latency_replay",
                    replay_status="market_missing_in_later_snapshot",
                    later_polymarket_snapshot_path=str(later_poly_path),
                    later_kalshi_snapshot_path=None,
                    later_snapshot_ts_utc=later_poly_ts.isoformat() if later_poly_ts else None,
                    observed_state_found=False,
                    replayable=False,
                    later_state_executable=False,
                    replayed_buy_price=None,
                    replayed_sell_price=None,
                    replayed_gross_edge=None,
                    replayed_total_cost=None,
                    replayed_net_edge=None,
                    replayed_net_edge_bps=None,
                    still_positive=False,
                    false_positive=False,
                    **base,
                )
            basket_markets.append(market)

        replay = _basket_replay_payload(
            basket_markets=basket_markets,
            target_size=target_size,
            original_net_edge=original_net_edge,
        )
        return PredictionReplayRow(
            replay_mode="observed_latency_replay",
            later_polymarket_snapshot_path=str(later_poly_path),
            later_kalshi_snapshot_path=None,
            later_snapshot_ts_utc=later_poly_ts.isoformat() if later_poly_ts else None,
            observed_state_found=True,
            **replay,
            **base,
        )

    return _unsupported_row(flag, latency_seconds=latency_seconds, reason="unsupported_flag_type")


def estimate_half_life_seconds(replay_rows: list[PredictionReplayRow]) -> float | None:
    replayable_rows = [row for row in replay_rows if row.replayable]
    if not replayable_rows:
        return None

    for latency in sorted({row.latency_seconds for row in replayable_rows}):
        subset = [row for row in replayable_rows if row.latency_seconds == latency]
        share_lost = sum(1 for row in subset if not row.still_positive) / len(subset)
        if share_lost >= 0.5:
            return latency
    return None


def build_summary(replay_rows: list[PredictionReplayRow]) -> dict[str, Any]:
    latencies = sorted({row.latency_seconds for row in replay_rows})
    status_counts: dict[str, int] = {}
    for row in replay_rows:
        status_counts[row.replay_status] = status_counts.get(row.replay_status, 0) + 1

    def group_metrics(latency: float, bucket: str | None = None) -> dict[str, Any]:
        subset = [row for row in replay_rows if row.latency_seconds == latency]
        if bucket is not None:
            subset = [row for row in subset if row.size_bucket == bucket]

        replayable = [row for row in subset if row.replayable]
        false_positive_rate = None
        still_positive_rate = None
        avg_replayed_net_edge = None
        median_replayed_net_edge = None
        if replayable:
            false_positive_rate = sum(1 for row in replayable if row.false_positive) / len(replayable)
            still_positive_rate = sum(1 for row in replayable if row.still_positive) / len(replayable)
            avg_replayed_net_edge = sum(row.replayed_net_edge or 0.0 for row in replayable) / len(replayable)
            median_values = [row.replayed_net_edge for row in replayable if row.replayed_net_edge is not None]
            median_replayed_net_edge = median(median_values) if median_values else None

        payload = {
            "latency_seconds": latency,
            "rows": len(subset),
            "observed_state_rows": sum(1 for row in subset if row.observed_state_found),
            "replayable_rows": len(replayable),
            "missing_later_snapshot_rows": sum(
                1 for row in subset if row.replay_status == "missing_later_snapshot"
            ),
            "insufficient_later_liquidity_rows": sum(
                1 for row in subset if row.replay_status == "insufficient_later_liquidity"
            ),
            "unsupported_rows": sum(
                1 for row in subset if row.replay_mode == "unsupported"
            ),
            "false_positive_rate": round_float(false_positive_rate),
            "still_positive_rate": round_float(still_positive_rate),
            "avg_replayed_net_edge": round_float(avg_replayed_net_edge),
            "median_replayed_net_edge": round_float(median_replayed_net_edge),
        }
        if bucket is not None:
            payload["size_bucket"] = bucket
        return payload

    size_buckets = sorted({row.size_bucket for row in replay_rows})
    return {
        "replay_rows": len(replay_rows),
        "latency_scenarios": latencies,
        "half_life_seconds": estimate_half_life_seconds(replay_rows),
        "observed_state_rows": sum(1 for row in replay_rows if row.observed_state_found),
        "replayable_rows": sum(1 for row in replay_rows if row.replayable),
        "status_counts": status_counts,
        "by_latency": [group_metrics(latency) for latency in latencies],
        "by_size_and_latency": [
            group_metrics(latency, bucket)
            for bucket in size_buckets
            for latency in latencies
        ],
    }


def write_outputs(
    replay_rows: list[PredictionReplayRow],
    summary: dict[str, Any],
    *,
    config: dict[str, Any],
) -> None:
    paths = _paths(config)
    ensure_dir(paths["rows_csv"].parent)
    ensure_dir(paths["summary_json"].parent)
    ensure_dir(paths["summary_md"].parent)

    with paths["rows_csv"].open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(PredictionReplayRow.__annotations__.keys()))
        writer.writeheader()
        for row in replay_rows:
            writer.writerow(asdict(row))

    write_json(paths["summary_json"], summary)

    lines = [
        "# Prediction Replay Summary",
        "",
        f"- Replay rows: {summary['replay_rows']}",
        f"- Observed-state rows: {summary['observed_state_rows']}",
        f"- Replayable rows: {summary['replayable_rows']}",
        f"- Latency scenarios: {summary['latency_scenarios']}",
        f"- Estimated half-life (seconds): {summary['half_life_seconds']}",
        "",
        "## By latency",
        "",
        "| Latency (s) | Rows | Observed-state rows | Replayable rows | Missing later snapshot | Insufficient later liquidity | Unsupported rows | False positive rate | Still positive rate | Avg replayed net edge |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for item in summary["by_latency"]:
        lines.append(
            f"| {item['latency_seconds']} | {item['rows']} | {item['observed_state_rows']} | "
            f"{item['replayable_rows']} | {item['missing_later_snapshot_rows']} | "
            f"{item['insufficient_later_liquidity_rows']} | {item['unsupported_rows']} | "
            f"{item['false_positive_rate']} | {item['still_positive_rate']} | "
            f"{item['avg_replayed_net_edge']} |"
        )

    paths["summary_md"].write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_prediction_replay() -> None:
    config = load_prediction_config(CONFIG_PATH)
    paths = _paths(config)
    flags = read_jsonl(paths["opportunity_log_path"])
    latencies = [
        float(x)
        for x in config.get("replay_latency_scenarios_seconds", [1.0, 5.0, 10.0])
    ]

    replay_rows = [
        replay_flag(flag, latency_seconds=latency)
        for flag in flags
        for latency in latencies
    ]
    summary = build_summary(replay_rows)
    summary["flags_input"] = len(flags)
    write_outputs(replay_rows, summary, config=config)

    print(f"[INFO] Prediction replay rows: {summary['replay_rows']}")
    print(f"[INFO] Prediction observed-state rows: {summary['observed_state_rows']}")
    print(f"[INFO] Prediction replayable rows: {summary['replayable_rows']}")
