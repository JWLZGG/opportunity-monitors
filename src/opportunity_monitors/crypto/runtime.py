from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from opportunity_monitors.common import append_jsonl, ensure_dir, load_yaml, utc_now_iso
from opportunity_monitors.crypto.ingest import load_crypto_config, run_orderbook_ingestion
from opportunity_monitors.crypto.scanner import (
    average_confidence,
    rank_flags,
    scan_snapshot_rows,
    update_spread_history,
)

CONFIG_PATH = Path("configs/crypto_arb_monitor.yaml")


@dataclass
class CryptoRunEvent:
    ts_utc: str
    cycle_index: int
    mode: str
    cycle_start_utc: str
    cycle_end_utc: str
    duration_seconds: float
    pairs_total: int
    books_total: int
    candidate_paths: int
    executable_paths: int
    flags_emitted: int
    avg_confidence: float | None
    snapshot_output_path: str | None
    error: str | None


def _paths(config: dict[str, Any]) -> dict[str, Path]:
    raw = config.get("paths", {})
    return {
        "run_log_path": Path(str(raw.get("run_log_path", "logs/crypto_arb_runs.jsonl"))),
        "book_log_path": Path(str(raw.get("book_log_path", "logs/crypto_arb_books.jsonl"))),
        "opportunity_log_path": Path(
            str(raw.get("opportunity_log_path", "logs/crypto_arb_opportunities.jsonl"))
        ),
        "ranked_snapshot_path": Path(
            str(
                config.get("scanner", {}).get(
                    "ranked_snapshot_path",
                    "artifacts/outputs/crypto_arb_ranked_latest.json",
                )
            )
        ),
    }


def _write_ranked_snapshot(flags: list[dict[str, Any]], path: Path) -> None:
    ensure_dir(path.parent)
    payload = {
        "ranked": [
            {
                "rank": idx,
                "pair_id": flag.get("pair_id"),
                "buy_venue": flag.get("venue_a"),
                "sell_venue": flag.get("venue_b"),
                "target_size": flag.get("target_size"),
                "net_edge": flag.get("details", {}).get("net_edge"),
                "net_edge_bps": flag.get("details", {}).get("net_edge_bps"),
                "confidence_score": flag.get("details", {}).get("confidence_score"),
            }
            for idx, flag in enumerate(rank_flags(flags), start=1)
        ]
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _display_ranked(flags: list[dict[str, Any]], config: dict[str, Any]) -> None:
    top_n = int(config.get("scanner", {}).get("ranked_console_top_n", 15))
    ranked = rank_flags(flags)[:top_n]
    if not ranked:
        print("[INFO] Crypto monitor: no flags this cycle.")
        return

    print(f"[INFO] Crypto monitor ranked opportunities (showing up to {top_n})")
    for idx, flag in enumerate(ranked, start=1):
        details = flag.get("details", {})
        print(
            f"  {idx:2d}. {flag.get('pair_id')} | {flag.get('venue_a')} -> {flag.get('venue_b')} | "
            f"net_edge={details.get('net_edge')} | net_edge_bps={details.get('net_edge_bps')} | "
            f"confidence={details.get('confidence_score')}"
        )


def build_synthetic_snapshot_cycles(config: dict[str, Any]) -> list[list[dict[str, Any]]]:
    start = datetime.now(UTC).replace(microsecond=0)
    offsets = [0.0, 0.4, 1.2, 3.6]
    base_prices = {
        "BTC/USDT": 68000.0,
        "ETH/USDT": 3500.0,
        "SOL/USDT": 175.0,
        "XRP/USDT": 0.63,
        "DOGE/USDT": 0.18,
    }

    def ladder(mid: float, *, side: str, spread_bps: float, depth_multiplier: float = 2.5) -> list[dict[str, float]]:
        levels: list[dict[str, float]] = []
        for idx in range(5):
            offset = (spread_bps / 10_000.0) * mid
            if side == "bids":
                price = mid - offset - (idx * mid * 0.0004)
            else:
                price = mid + offset + (idx * mid * 0.0004)
            size = max(0.01, depth_multiplier * (2.0 + idx))
            levels.append({"price": round(price, 8), "size": round(size, 8)})
        return levels

    cycles: list[list[dict[str, Any]]] = []
    venues = list((config.get("venues") or {}).keys())

    for cycle_index, offset in enumerate(offsets, start=1):
        ts_utc = (start + timedelta(seconds=offset)).isoformat()
        rows: list[dict[str, Any]] = []

        for pair in config.get("pairs", []):
            pair_id = str(pair.get("pair_id"))
            mid = base_prices.get(pair_id, 100.0)

            for venue in venues:
                venue_mid = mid
                if pair_id == "BTC/USDT":
                    if venue == "coinbase":
                        venue_mid = mid - 520.0 + (cycle_index * 30.0)
                    elif venue == "kraken":
                        venue_mid = mid + 560.0 - (cycle_index * 185.0)
                    else:
                        venue_mid = mid + 40.0 - (cycle_index * 8.0)
                    if cycle_index >= 3 and venue == "kraken":
                        venue_mid = mid - 120.0
                elif venue == "coinbase":
                    venue_mid = mid + (cycle_index * 0.01)
                elif venue == "kraken":
                    venue_mid = mid - (cycle_index * 0.01)

                bids = ladder(venue_mid, side="bids", spread_bps=4.0)
                asks = ladder(venue_mid, side="asks", spread_bps=4.0)
                rows.append(
                    {
                        "pair_id": pair_id,
                        "base": pair.get("base"),
                        "quote": pair.get("quote"),
                        "venue": venue,
                        "exchange_symbol": pair.get("symbols", {}).get(venue),
                        "snapshot_ts_utc": ts_utc,
                        "received_ts_utc": ts_utc,
                        "source_ts_utc": ts_utc,
                        "source_sequence": f"synthetic-{cycle_index}",
                        "best_bid": bids[0]["price"],
                        "best_ask": asks[0]["price"],
                        "bids": bids,
                        "asks": asks,
                    }
                )

        cycles.append(rows)

    return cycles


def _log_books(book_rows: list[dict[str, Any]], *, path: Path, cycle_index: int, source: str) -> None:
    for row in book_rows:
        append_jsonl(
            path,
            {
                "source": source,
                "cycle_index": cycle_index,
                "ts_utc": row.get("snapshot_ts_utc") or row.get("received_ts_utc") or utc_now_iso(),
                **row,
            },
        )


def _log_flags(flags: list[dict[str, Any]], *, path: Path, cycle_index: int, source: str, snapshot_output_path: str | None) -> None:
    for flag in flags:
        payload = dict(flag)
        payload["source"] = source
        payload["snapshot_cycle_index"] = cycle_index
        payload["snapshot_output_path"] = snapshot_output_path
        append_jsonl(
            path,
            payload,
        )


def run_monitor_cycle(
    config: dict[str, Any],
    *,
    cycle_index: int,
    mode: str,
    spread_history: dict[tuple[str, str], list[float]],
    synthetic_rows: list[dict[str, Any]] | None = None,
) -> CryptoRunEvent:
    cycle_start = utc_now_iso()
    started = time.perf_counter()
    paths = _paths(config)
    error_msg = None
    snapshot_output_path = None
    book_rows: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []
    stats = {
        "pairs_total": 0,
        "books_total": 0,
        "candidate_paths": 0,
        "executable_paths": 0,
        "flags_emitted": 0,
    }

    try:
        if synthetic_rows is None:
            ingestion = run_orderbook_ingestion(config=config, snapshot_ts_utc=cycle_start, persist_snapshot_copy=True)
            snapshot_output_path = str(ingestion.get("snapshot_output_path"))
            import pandas as pd

            df = pd.read_parquet(str(ingestion["current_output_path"]))
            if df.empty:
                error_count = int(ingestion.get("error_count", 0))
                expected_books = int(ingestion.get("expected_books", 0))
                raw_payload_path = str(ingestion.get("raw_payload_path"))
                if error_count > 0:
                    raise RuntimeError(
                        f"Orderbook ingestion returned 0 books; {error_count}/{expected_books or error_count} "
                        f"requests failed. See {raw_payload_path}."
                    )
                raise RuntimeError("Orderbook ingestion returned 0 books.")
            book_rows = df.to_dict(orient="records")
        else:
            book_rows = list(synthetic_rows)

        update_spread_history(
            book_rows,
            spread_history,
            window_size=int(config.get("scanner", {}).get("stability_window", 8)),
        )
        flags, stats = scan_snapshot_rows(
            book_rows,
            config=config,
            detected_ts_utc=cycle_start,
            spread_history=spread_history,
        )
        _log_books(book_rows, path=paths["book_log_path"], cycle_index=cycle_index, source=mode)
        _log_flags(
            flags,
            path=paths["opportunity_log_path"],
            cycle_index=cycle_index,
            source=mode,
            snapshot_output_path=snapshot_output_path,
        )
        if flags:
            _write_ranked_snapshot(flags, paths["ranked_snapshot_path"])
        _display_ranked(flags, config)
    except Exception as exc:
        error_msg = str(exc)

    cycle_end = utc_now_iso()
    event = CryptoRunEvent(
        ts_utc=cycle_end,
        cycle_index=cycle_index,
        mode=mode,
        cycle_start_utc=cycle_start,
        cycle_end_utc=cycle_end,
        duration_seconds=round(time.perf_counter() - started, 3),
        pairs_total=int(stats.get("pairs_total", 0)),
        books_total=int(stats.get("books_total", 0)),
        candidate_paths=int(stats.get("candidate_paths", 0)),
        executable_paths=int(stats.get("executable_paths", 0)),
        flags_emitted=int(stats.get("flags_emitted", 0)),
        avg_confidence=average_confidence(flags),
        snapshot_output_path=snapshot_output_path,
        error=error_msg,
    )
    append_jsonl(paths["run_log_path"], asdict(event))
    return event


def run_crypto_monitor(*, mode: str) -> None:
    config = load_crypto_config(CONFIG_PATH)
    spread_history: dict[tuple[str, str], list[float]] = {}

    if mode == "synthetic":
        print("[INFO] Starting crypto monitor in synthetic mode")
        for cycle_index, rows in enumerate(build_synthetic_snapshot_cycles(config), start=1):
            event = run_monitor_cycle(
                config,
                cycle_index=cycle_index,
                mode="synthetic_crypto_arb",
                spread_history=spread_history,
                synthetic_rows=rows,
            )
            print(f"[INFO] Synthetic cycle {cycle_index} | flags_emitted={event.flags_emitted}")
            if event.error:
                print(f"[WARN] {event.error}")
        print("[OK] Synthetic crypto run finished")
        return

    if mode == "live_once":
        event = run_monitor_cycle(
            config,
            cycle_index=1,
            mode="crypto_arb_live_once",
            spread_history=spread_history,
        )
        print(f"[INFO] Live crypto cycle complete | flags_emitted={event.flags_emitted}")
        if event.error:
            print(f"[WARN] {event.error}")
        return

    if mode != "live_loop":
        raise ValueError(f"Unknown mode: {mode}")

    loop_interval_seconds = int(config.get("loop_interval_seconds", 3))
    max_cycles = int(config.get("max_cycles", 20))
    print("[INFO] Starting crypto monitor in live_loop mode")

    for cycle_index in range(1, max_cycles + 1):
        event = run_monitor_cycle(
            config,
            cycle_index=cycle_index,
            mode="crypto_arb_live_loop",
            spread_history=spread_history,
        )
        print(
            f"[INFO] Cycle {cycle_index}/{max_cycles} | flags_emitted={event.flags_emitted} | "
            f"duration_seconds={event.duration_seconds}"
        )
        if event.error:
            print(f"[WARN] {event.error}")
        if cycle_index < max_cycles:
            time.sleep(loop_interval_seconds)
