from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

from opportunity_monitors.common import ensure_dir, load_yaml, utc_now_iso, write_json

CONFIG_PATH = Path("configs/crypto_arb_monitor.yaml")
CCXT_EXCHANGE_IDS = {
    "coinbase": "coinbaseexchange",
    "kraken": "kraken",
    "binance": "binance",
}

ORDERBOOK_COLUMNS = [
    "pair_id",
    "base",
    "quote",
    "venue",
    "exchange_symbol",
    "snapshot_ts_utc",
    "received_ts_utc",
    "source_ts_utc",
    "source_sequence",
    "best_bid",
    "best_ask",
    "bids",
    "asks",
]


def load_crypto_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    return load_yaml(path)


def _paths(config: dict[str, Any]) -> dict[str, Path]:
    raw = config.get("paths", {})
    return {
        "current_snapshot_path": Path(
            str(raw.get("current_snapshot_path", "data/processed/crypto_orderbooks_current.parquet"))
        ),
        "snapshot_dir": Path(
            str(raw.get("snapshot_dir", "data/processed/crypto_orderbooks_snapshots"))
        ),
        "raw_payload_path": Path(str(raw.get("raw_payload_path", "data/raw/crypto_arb/current_orderbooks.json"))),
    }


def _snapshot_name(snapshot_ts_utc: str | None = None) -> str:
    stamp = (snapshot_ts_utc or utc_now_iso()).replace("-", "").replace(":", "").replace(".", "")
    return f"crypto_orderbooks_{stamp}.parquet"


def _build_exchange_client(
    *,
    venue_name: str,
    venue_cfg: dict[str, Any],
    timeout_seconds: float,
) -> Any:
    api_type = str(venue_cfg.get("api_type", venue_name)).lower()
    ccxt_id = str(venue_cfg.get("ccxt_id") or CCXT_EXCHANGE_IDS.get(api_type) or "").strip()
    if not ccxt_id or not hasattr(ccxt, ccxt_id):
        raise ValueError(f"Unsupported CCXT exchange for venue {venue_name}: {ccxt_id or api_type}")

    exchange_class = getattr(ccxt, ccxt_id)
    client = exchange_class(
        {
            "enableRateLimit": True,
            "timeout": int(float(timeout_seconds) * 1000),
        }
    )
    client.load_markets()
    return client


def build_exchange_clients(
    config: dict[str, Any],
    *,
    timeout_seconds: float,
) -> dict[str, Any]:
    return {
        venue_name: _build_exchange_client(
            venue_name=venue_name,
            venue_cfg=venue_cfg,
            timeout_seconds=timeout_seconds,
        )
        for venue_name, venue_cfg in (config.get("venues") or {}).items()
    }


def _resolve_ccxt_symbol(exchange_client: Any, exchange_symbol: str) -> str:
    raw = str(exchange_symbol).strip()
    markets = getattr(exchange_client, "markets", {}) or {}
    if raw in markets:
        return raw

    market = (getattr(exchange_client, "markets_by_id", {}) or {}).get(raw)
    if isinstance(market, list) and market:
        market = market[0]
    if isinstance(market, dict) and market.get("symbol"):
        return str(market["symbol"])

    normalized = raw.replace("-", "/")
    if normalized.startswith("XBT/"):
        normalized = normalized.replace("XBT/", "BTC/", 1)
    if normalized in markets:
        return normalized

    raise ValueError(f"Could not resolve CCXT symbol for {exchange_client.id}: {exchange_symbol}")


def _fetch_ccxt_orderbook(
    exchange_client: Any,
    *,
    symbol: str,
    depth_levels: int,
    retries: int,
    backoff_seconds: float,
    backoff_multiplier: float,
) -> dict[str, Any]:
    delay = float(backoff_seconds)
    fetch_l2 = getattr(exchange_client, "fetch_l2_order_book", None)
    has_l2 = bool(getattr(exchange_client, "has", {}).get("fetchL2OrderBook"))

    for attempt in range(1, int(retries) + 1):
        try:
            if callable(fetch_l2) and has_l2:
                payload = fetch_l2(symbol, depth_levels)
            else:
                payload = exchange_client.fetch_order_book(symbol, depth_levels)
            if not isinstance(payload, dict):
                raise ValueError("Expected order book payload dict from CCXT")
            return payload
        except (
            ccxt.RateLimitExceeded,
            ccxt.DDoSProtection,
            ccxt.RequestTimeout,
            ccxt.ExchangeNotAvailable,
            ccxt.NetworkError,
        ):
            if attempt == retries:
                raise
            time.sleep(delay)
            delay *= float(backoff_multiplier)

    raise RuntimeError("unreachable")


def _normalize_sequence_levels(levels: Any, *, side: str) -> list[dict[str, float]]:
    if not isinstance(levels, list):
        return []

    out: list[dict[str, float]] = []
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue

        try:
            price = float(level[0])
            size = float(level[1])
        except (TypeError, ValueError):
            continue

        if price <= 0 or size <= 0:
            continue
        out.append({"price": price, "size": size})

    if side == "bids":
        out.sort(key=lambda x: x["price"], reverse=True)
    else:
        out.sort(key=lambda x: x["price"])
    return out


def fetch_exchange_orderbook(
    *,
    exchange_client: Any,
    venue_name: str,
    venue_cfg: dict[str, Any],
    exchange_symbol: str,
    depth_levels: int,
    timeout_seconds: float,
    retries: int,
    backoff_seconds: float,
    backoff_multiplier: float,
) -> tuple[dict[str, Any], list[dict[str, float]], list[dict[str, float]], str | None, str | None]:
    del venue_name, venue_cfg, timeout_seconds

    resolved_symbol = _resolve_ccxt_symbol(exchange_client, exchange_symbol)
    payload = _fetch_ccxt_orderbook(
        exchange_client,
        symbol=resolved_symbol,
        depth_levels=depth_levels,
        retries=retries,
        backoff_seconds=backoff_seconds,
        backoff_multiplier=backoff_multiplier,
    )
    source_ts_utc = payload.get("datetime")
    if source_ts_utc is None and payload.get("timestamp") is not None:
        try:
            source_ts_utc = exchange_client.iso8601(int(payload["timestamp"]))
        except Exception:
            source_ts_utc = None

    return (
        payload,
        _normalize_sequence_levels(payload.get("bids"), side="bids")[:depth_levels],
        _normalize_sequence_levels(payload.get("asks"), side="asks")[:depth_levels],
        source_ts_utc,
        str(payload.get("nonce")) if payload.get("nonce") is not None else None,
    )


def build_snapshot_rows(
    config: dict[str, Any] | None = None,
    *,
    snapshot_ts_utc: str | None = None,
    exchange_clients: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    config = config or load_crypto_config()
    depth_levels = int(config.get("book_depth_levels", 20))
    timeout_seconds = float(config.get("request_timeout_seconds", 10))
    retries = int(config.get("retry_attempts", 3))
    backoff_seconds = float(config.get("retry_backoff_seconds", 1.0))
    backoff_multiplier = float(config.get("retry_backoff_multiplier", 2.0))
    snapshot_ts_utc = snapshot_ts_utc or utc_now_iso()
    exchange_clients = exchange_clients or build_exchange_clients(
        config,
        timeout_seconds=timeout_seconds,
    )

    rows: list[dict[str, Any]] = []
    raw_payloads: list[dict[str, Any]] = []

    for pair in config.get("pairs", []):
        symbols = pair.get("symbols", {})
        for venue_name, venue_cfg in (config.get("venues") or {}).items():
            exchange_symbol = symbols.get(venue_name)
            if not exchange_symbol:
                continue

            received_ts_utc = utc_now_iso()
            try:
                payload, bids, asks, source_ts_utc, source_sequence = fetch_exchange_orderbook(
                    exchange_client=exchange_clients[venue_name],
                    venue_name=venue_name,
                    venue_cfg=venue_cfg,
                    exchange_symbol=str(exchange_symbol),
                    depth_levels=depth_levels,
                    timeout_seconds=timeout_seconds,
                    retries=retries,
                    backoff_seconds=backoff_seconds,
                    backoff_multiplier=backoff_multiplier,
                )
            except Exception as exc:
                raw_payloads.append(
                    {
                        "pair_id": pair.get("pair_id"),
                        "venue": venue_name,
                        "exchange_symbol": exchange_symbol,
                        "received_ts_utc": received_ts_utc,
                        "error": str(exc),
                    }
                )
                continue

            rows.append(
                {
                    "pair_id": pair.get("pair_id"),
                    "base": pair.get("base"),
                    "quote": pair.get("quote"),
                    "venue": venue_name,
                    "exchange_symbol": exchange_symbol,
                    "snapshot_ts_utc": snapshot_ts_utc,
                    "received_ts_utc": received_ts_utc,
                    "source_ts_utc": source_ts_utc,
                    "source_sequence": source_sequence,
                    "best_bid": bids[0]["price"] if bids else None,
                    "best_ask": asks[0]["price"] if asks else None,
                    "bids": bids,
                    "asks": asks,
                }
            )
            raw_payloads.append(
                {
                    "pair_id": pair.get("pair_id"),
                    "venue": venue_name,
                    "exchange_symbol": exchange_symbol,
                    "received_ts_utc": received_ts_utc,
                    "payload": payload,
                }
            )

    return rows, raw_payloads


def run_orderbook_ingestion(
    *,
    config: dict[str, Any] | None = None,
    snapshot_ts_utc: str | None = None,
    persist_snapshot_copy: bool = True,
) -> dict[str, Any]:
    config = config or load_crypto_config()
    paths = _paths(config)
    ensure_dir(paths["current_snapshot_path"].parent)
    ensure_dir(paths["snapshot_dir"])
    ensure_dir(paths["raw_payload_path"].parent)

    rows, raw_payloads = build_snapshot_rows(config, snapshot_ts_utc=snapshot_ts_utc)
    expected_books = sum(
        1
        for pair in config.get("pairs", [])
        for venue_name in (config.get("venues") or {}).keys()
        if pair.get("symbols", {}).get(venue_name)
    )
    error_count = sum(1 for payload in raw_payloads if payload.get("error"))
    df = pd.DataFrame(rows, columns=ORDERBOOK_COLUMNS)
    df.to_parquet(paths["current_snapshot_path"], index=False)
    write_json(paths["raw_payload_path"], raw_payloads)

    snapshot_output_path = paths["current_snapshot_path"]
    if persist_snapshot_copy:
        snapshot_output_path = paths["snapshot_dir"] / _snapshot_name(snapshot_ts_utc)
        shutil.copyfile(paths["current_snapshot_path"], snapshot_output_path)

    return {
        "rows": len(df),
        "expected_books": expected_books,
        "error_count": error_count,
        "current_output_path": str(paths["current_snapshot_path"]),
        "snapshot_output_path": str(snapshot_output_path),
        "raw_payload_path": str(paths["raw_payload_path"]),
    }
