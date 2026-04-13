from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from opportunity_monitors.common import append_jsonl, ensure_dir, load_yaml, utc_now_iso
from src.config.scanner_fee_config import get_default_fee_config
from src.detect.kalshi_live_complement import scan_kalshi_complements
from src.detect.logging_runner import build_synthetic_flags
from src.detect.polymarket_live_basket import (
    discover_basket_families,
    scan_polymarket_basket_constraints,
)
from src.detect.polymarket_live_complement import scan_polymarket_complements
from src.detect.polymarket_live_crossvenue import scan_matched_crossvenue_pairs
from src.ingest.kalshi_current import PROCESSED_PATH as KALSHI_CURRENT_PATH
from src.ingest.kalshi_current import run_kalshi_current_ingestion
from src.ingest.polymarket_current import PROCESSED_PATH as POLYMARKET_CURRENT_PATH
from src.ingest.polymarket_current import run_polymarket_current_ingestion
from src.ingest.polymarket_orderbook import run_polymarket_orderbook_ingestion
from src.utils.discover_matched_prediction_pairs import discover_candidate_pairs, write_outputs
from src.utils.matched_markets import MATCHED_PREDICTION_MARKETS_PATH, load_matched_prediction_pairs
from src.utils.retry import retry_call

CONFIG_PATH = Path("configs/prediction_scanner.yaml")
FEE_CONFIG = get_default_fee_config()


@dataclass
class PredictionRunEvent:
    ts_utc: str
    cycle_index: int
    mode: str
    cycle_start_utc: str
    cycle_end_utc: str
    duration_seconds: float
    polymarket_current_markets: int
    polymarket_orderbook_markets: int
    kalshi_current_markets: int
    combined_market_coverage: int
    coverage_target_met: bool
    matched_pairs_total: int
    polymarket_complement_flags: int
    kalshi_complement_flags: int
    crossvenue_flags: int
    basket_flags: int
    flags_emitted: int
    polymarket_snapshot_output_path: str | None
    crossvenue_snapshot_output_path: str | None
    kalshi_snapshot_output_path: str | None
    basket_snapshot_output_path: str | None
    error: str | None


def load_prediction_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    return load_yaml(path)


def _paths(config: dict[str, Any]) -> dict[str, Path]:
    raw = config.get("paths", {})
    scanner_cfg = config.get("scanner", {})
    return {
        "run_log_path": Path(str(raw.get("run_log_path", "logs/prediction_monitor_runs.jsonl"))),
        "opportunity_log_path": Path(
            str(raw.get("opportunity_log_path", "logs/prediction_monitor_opportunities.jsonl"))
        ),
        "ranked_snapshot_path": Path(
            str(
                raw.get(
                    "ranked_snapshot_path",
                    scanner_cfg.get(
                        "ranked_snapshot_path",
                        "artifacts/outputs/prediction_monitor_ranked_latest.json",
                    ),
                )
            )
        ),
    }


def _safe_parquet_row_count(path: str | Path) -> int:
    p = Path(path)
    if not p.exists():
        return 0

    try:
        return int(len(pd.read_parquet(p)))
    except Exception:
        return 0


def _safe_unique_parquet_count(path: str | Path | None, column: str) -> int:
    if path is None:
        return 0

    p = Path(path)
    if not p.exists():
        return 0

    try:
        df = pd.read_parquet(p, columns=[column])
    except Exception:
        return 0

    if column not in df.columns:
        return 0
    return int(df[column].astype(str).nunique())


def _detector_name(flag: dict[str, Any]) -> str:
    flag_type = str(flag.get("flag_type") or "")
    if flag_type == "cross_venue_divergence":
        return "crossvenue_divergence"
    if flag_type == "basket_constraint":
        return "basket_constraint"

    venue = str(flag.get("venue_a") or "")
    if venue == "polymarket":
        return "polymarket_complement"
    if venue == "kalshi":
        return "kalshi_complement"
    return flag_type or "prediction_monitor"


def rank_flags(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _key(flag: dict[str, Any]) -> tuple[float, float]:
        details = flag.get("details", {})
        if not isinstance(details, dict):
            return (float("-inf"), float("-inf"))
        return (
            float(details.get("net_edge", float("-inf"))),
            float(details.get("net_edge_bps", float("-inf"))),
        )

    return sorted(flags, key=_key, reverse=True)


def _write_ranked_snapshot(flags: list[dict[str, Any]], path: Path) -> None:
    ensure_dir(path.parent)
    payload = {
        "ranked": [
            {
                "rank": idx,
                "detector": _detector_name(flag),
                "flag_type": flag.get("flag_type"),
                "market_id": flag.get("market_id"),
                "venue_a": flag.get("venue_a"),
                "venue_b": flag.get("venue_b"),
                "target_size": flag.get("target_size"),
                "net_edge": flag.get("details", {}).get("net_edge"),
                "net_edge_bps": flag.get("details", {}).get("net_edge_bps"),
            }
            for idx, flag in enumerate(rank_flags(flags), start=1)
        ]
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _display_ranked(flags: list[dict[str, Any]], config: dict[str, Any]) -> None:
    top_n = int(config.get("scanner", {}).get("ranked_console_top_n", 15))
    ranked = rank_flags(flags)[:top_n]
    if not ranked:
        print("[INFO] Prediction monitor: no flags this cycle.")
        return

    print(f"[INFO] Prediction monitor ranked opportunities (showing up to {top_n})")
    for idx, flag in enumerate(ranked, start=1):
        details = flag.get("details", {})
        print(
            f"  {idx:2d}. {_detector_name(flag)} | {flag.get('market_id')} | "
            f"{flag.get('venue_a')} -> {flag.get('venue_b')} | "
            f"net_edge={details.get('net_edge')} | net_edge_bps={details.get('net_edge_bps')}"
        )


def _log_flags(
    flags: list[dict[str, Any]],
    *,
    path: Path,
    cycle_index: int,
    source: str,
    polymarket_snapshot_output_path: str | None,
    crossvenue_snapshot_output_path: str | None,
    kalshi_snapshot_output_path: str | None,
    basket_snapshot_output_path: str | None,
) -> None:
    for flag in flags:
        detected_ts_utc = utc_now_iso()
        payload = dict(flag)
        flag_type = str(payload.get("flag_type") or "")
        venue_a = str(payload.get("venue_a") or "")
        if flag_type == "cross_venue_divergence":
            snapshot_output_path = crossvenue_snapshot_output_path or polymarket_snapshot_output_path
        elif flag_type == "basket_constraint":
            snapshot_output_path = basket_snapshot_output_path
        elif flag_type == "complement_sanity" and venue_a == "kalshi":
            snapshot_output_path = kalshi_snapshot_output_path
        else:
            snapshot_output_path = polymarket_snapshot_output_path
        append_jsonl(
            path,
            {
                "timestamp": detected_ts_utc,
                "detected_ts_utc": detected_ts_utc,
                "source": source,
                "monitor": "prediction_market",
                "detector": _detector_name(flag),
                "snapshot_cycle_index": cycle_index,
                "snapshot_output_path": snapshot_output_path,
                "snapshot_refs": {
                    "polymarket_complement_snapshot": polymarket_snapshot_output_path,
                    "crossvenue_snapshot": crossvenue_snapshot_output_path,
                    "kalshi_snapshot": kalshi_snapshot_output_path,
                    "basket_snapshot": basket_snapshot_output_path,
                },
                **payload,
            },
        )


def _run_live_cycle(config: dict[str, Any], cycle_start_utc: str) -> dict[str, Any]:
    retries = int(config.get("retry_attempts", 3))
    backoff_seconds = float(config.get("retry_backoff_seconds", 2.0))
    backoff_multiplier = float(config.get("retry_backoff_multiplier", 2.0))

    polymarket_page_limit = int(config.get("polymarket_current_page_limit", 500))
    polymarket_current_max_markets = int(config.get("polymarket_current_max_markets", 2500))
    polymarket_current_paginate = bool(config.get("polymarket_current_paginate", True))
    crossvenue_polymarket_page_limit = int(
        config.get("crossvenue_polymarket_current_page_limit", polymarket_page_limit)
    )
    crossvenue_polymarket_max_markets = int(
        config.get("crossvenue_polymarket_current_max_markets", polymarket_current_max_markets)
    )
    crossvenue_polymarket_paginate = bool(
        config.get("crossvenue_polymarket_current_paginate", polymarket_current_paginate)
    )

    kalshi_limit = int(config.get("kalshi_limit", 1000))
    kalshi_max_pages = int(config.get("kalshi_max_pages", 5))
    kalshi_max_markets = int(config.get("kalshi_max_markets", 5000))
    crossvenue_kalshi_limit = int(config.get("crossvenue_kalshi_limit", kalshi_limit))
    crossvenue_kalshi_max_pages = int(config.get("crossvenue_kalshi_max_pages", kalshi_max_pages))
    crossvenue_kalshi_max_markets = int(config.get("crossvenue_kalshi_max_markets", kalshi_max_markets))

    scanner_cfg = config.get("scanner", {})
    crossvenue_target_size = float(scanner_cfg.get("default_target_size", 100.0))
    crossvenue_threshold_bps = float(scanner_cfg.get("min_edge_bps", 100.0))
    polymarket_complement_target_size = float(
        config.get("polymarket_complement_target_size", crossvenue_target_size)
    )
    polymarket_complement_threshold_bps = float(
        config.get("polymarket_complement_threshold_bps", crossvenue_threshold_bps)
    )
    kalshi_complement_target_size = float(
        config.get("kalshi_complement_target_size", crossvenue_target_size)
    )
    kalshi_complement_threshold_bps = float(
        config.get("kalshi_complement_threshold_bps", crossvenue_threshold_bps)
    )
    polymarket_complement_limit_markets = int(
        config.get(
            "polymarket_complement_limit_markets",
            max(50, int(config.get("polymarket_orderbook_limit_markets", 100))),
        )
    )
    basket_target_size = float(config.get("basket_target_size", 1.0))
    basket_threshold_bps = float(config.get("basket_threshold_bps", 0.0))
    basket_family_specs = config.get("basket_family_specs", [])

    retry_call(
        lambda: run_polymarket_current_ingestion(
            limit=crossvenue_polymarket_page_limit,
            max_markets=crossvenue_polymarket_max_markets,
            paginate=crossvenue_polymarket_paginate,
        ),
        retries=retries,
        backoff_seconds=backoff_seconds,
        backoff_multiplier=backoff_multiplier,
    )
    kalshi_ingestion = retry_call(
        lambda: run_kalshi_current_ingestion(
            limit=crossvenue_kalshi_limit,
            max_pages=crossvenue_kalshi_max_pages,
            max_markets=crossvenue_kalshi_max_markets,
            snapshot_ts_utc=cycle_start_utc,
            persist_snapshot_copy=True,
        ),
        retries=retries,
        backoff_seconds=backoff_seconds,
        backoff_multiplier=backoff_multiplier,
    )
    kalshi_snapshot_output_path = (
        str(kalshi_ingestion.get("snapshot_output_path"))
        if kalshi_ingestion.get("snapshot_output_path")
        else None
    )

    high_confidence, manual_review, source_info = discover_candidate_pairs()
    write_outputs(high_confidence, manual_review, source_info)
    matched_pairs = load_matched_prediction_pairs(MATCHED_PREDICTION_MARKETS_PATH)
    matched_market_ids = sorted({str(pair["polymarket"]["market_id"]) for pair in matched_pairs})

    polymarket_ingestion = retry_call(
        lambda: run_polymarket_orderbook_ingestion(
            limit_markets=polymarket_complement_limit_markets,
            snapshot_ts_utc=cycle_start_utc,
            snapshot_label="complement",
            persist_snapshot_copy=True,
        ),
        retries=retries,
        backoff_seconds=backoff_seconds,
        backoff_multiplier=backoff_multiplier,
    )
    polymarket_snapshot_output_path = (
        str(polymarket_ingestion.get("snapshot_output_path"))
        if polymarket_ingestion.get("snapshot_output_path")
        else None
    )
    polymarket_flags, _ = scan_polymarket_complements(
        path=Path(polymarket_snapshot_output_path),
        target_size=polymarket_complement_target_size,
        threshold_bps=polymarket_complement_threshold_bps,
        fee_config=FEE_CONFIG,
    )

    kalshi_flags, _ = scan_kalshi_complements(
        target_size=kalshi_complement_target_size,
        threshold_bps=kalshi_complement_threshold_bps,
        fee_config=FEE_CONFIG,
    )

    crossvenue_snapshot_output_path: str | None = None
    crossvenue_flags: list[dict[str, Any]] = []
    if matched_market_ids:
        crossvenue_ingestion = retry_call(
            lambda: run_polymarket_orderbook_ingestion(
                limit_markets=None,
                market_ids=matched_market_ids,
                snapshot_ts_utc=cycle_start_utc,
                snapshot_label="crossvenue",
                persist_snapshot_copy=True,
            ),
            retries=retries,
            backoff_seconds=backoff_seconds,
            backoff_multiplier=backoff_multiplier,
        )
        crossvenue_snapshot_output_path = (
            str(crossvenue_ingestion.get("snapshot_output_path"))
            if crossvenue_ingestion.get("snapshot_output_path")
            else None
        )
        crossvenue_flags, _ = scan_matched_crossvenue_pairs(
            polymarket_orderbooks_path=Path(crossvenue_snapshot_output_path),
            target_size=crossvenue_target_size,
            threshold_bps=crossvenue_threshold_bps,
            fee_config=FEE_CONFIG,
        )

    basket_snapshot_output_path: str | None = None
    basket_flags: list[dict[str, Any]] = []
    basket_families = discover_basket_families(
        basket_family_specs if isinstance(basket_family_specs, list) else []
    )
    basket_market_ids = sorted(
        {
            str(market["market_id"])
            for family in basket_families
            for market in family.get("markets", [])
            if isinstance(market, dict) and market.get("market_id") is not None
        }
    )
    if basket_market_ids:
        basket_ingestion = retry_call(
            lambda: run_polymarket_orderbook_ingestion(
                limit_markets=None,
                market_ids=basket_market_ids,
                snapshot_ts_utc=cycle_start_utc,
                snapshot_label="basket",
                persist_snapshot_copy=True,
            ),
            retries=retries,
            backoff_seconds=backoff_seconds,
            backoff_multiplier=backoff_multiplier,
        )
        basket_snapshot_output_path = (
            str(basket_ingestion.get("snapshot_output_path"))
            if basket_ingestion.get("snapshot_output_path")
            else None
        )
        basket_flags, _ = scan_polymarket_basket_constraints(
            orderbooks_path=Path(basket_snapshot_output_path),
            families=basket_families,
            target_size=basket_target_size,
            threshold_bps=basket_threshold_bps,
            fee_config=FEE_CONFIG,
        )

    return {
        "flags": polymarket_flags + kalshi_flags + crossvenue_flags + basket_flags,
        "polymarket_current_markets": _safe_parquet_row_count(POLYMARKET_CURRENT_PATH),
        "polymarket_orderbook_markets": _safe_unique_parquet_count(
            polymarket_snapshot_output_path,
            "market_id",
        ),
        "kalshi_current_markets": _safe_parquet_row_count(KALSHI_CURRENT_PATH),
        "matched_pairs_total": len(matched_pairs),
        "polymarket_complement_flags": len(polymarket_flags),
        "kalshi_complement_flags": len(kalshi_flags),
        "crossvenue_flags": len(crossvenue_flags),
        "basket_flags": len(basket_flags),
        "polymarket_snapshot_output_path": polymarket_snapshot_output_path,
        "crossvenue_snapshot_output_path": crossvenue_snapshot_output_path,
        "kalshi_snapshot_output_path": kalshi_snapshot_output_path,
        "basket_snapshot_output_path": basket_snapshot_output_path,
    }


def run_monitor_cycle(
    config: dict[str, Any],
    *,
    cycle_index: int,
    mode: str,
    synthetic_flags: list[dict[str, Any]] | None = None,
) -> PredictionRunEvent:
    paths = _paths(config)
    cycle_start_utc = utc_now_iso()
    started = time.perf_counter()

    flags: list[dict[str, Any]] = []
    polymarket_current_markets = 0
    polymarket_orderbook_markets = 0
    kalshi_current_markets = 0
    matched_pairs_total = 0
    polymarket_complement_flags = 0
    kalshi_complement_flags = 0
    crossvenue_flags = 0
    basket_flags = 0
    polymarket_snapshot_output_path: str | None = None
    crossvenue_snapshot_output_path: str | None = None
    kalshi_snapshot_output_path: str | None = None
    basket_snapshot_output_path: str | None = None
    error_msg = None

    try:
        if synthetic_flags is not None:
            flags = list(synthetic_flags)
        else:
            live = _run_live_cycle(config, cycle_start_utc)
            flags = live["flags"]
            polymarket_current_markets = int(live["polymarket_current_markets"])
            polymarket_orderbook_markets = int(live["polymarket_orderbook_markets"])
            kalshi_current_markets = int(live["kalshi_current_markets"])
            matched_pairs_total = int(live["matched_pairs_total"])
            polymarket_complement_flags = int(live["polymarket_complement_flags"])
            kalshi_complement_flags = int(live["kalshi_complement_flags"])
            crossvenue_flags = int(live["crossvenue_flags"])
            basket_flags = int(live["basket_flags"])
            polymarket_snapshot_output_path = live["polymarket_snapshot_output_path"]
            crossvenue_snapshot_output_path = live["crossvenue_snapshot_output_path"]
            kalshi_snapshot_output_path = live["kalshi_snapshot_output_path"]
            basket_snapshot_output_path = live["basket_snapshot_output_path"]

        if flags:
            _write_ranked_snapshot(flags, paths["ranked_snapshot_path"])
        _display_ranked(flags, config)
        _log_flags(
            flags,
            path=paths["opportunity_log_path"],
            cycle_index=cycle_index,
            source=mode,
            polymarket_snapshot_output_path=polymarket_snapshot_output_path,
            crossvenue_snapshot_output_path=crossvenue_snapshot_output_path,
            kalshi_snapshot_output_path=kalshi_snapshot_output_path,
            basket_snapshot_output_path=basket_snapshot_output_path,
        )
    except Exception as exc:
        error_msg = str(exc)

    combined_market_coverage = polymarket_current_markets + kalshi_current_markets
    coverage_target_met = combined_market_coverage >= int(
        config.get("prediction_market_min_total_markets", 50)
    )
    cycle_end_utc = utc_now_iso()

    event = PredictionRunEvent(
        ts_utc=cycle_end_utc,
        cycle_index=cycle_index,
        mode=mode,
        cycle_start_utc=cycle_start_utc,
        cycle_end_utc=cycle_end_utc,
        duration_seconds=round(time.perf_counter() - started, 3),
        polymarket_current_markets=polymarket_current_markets,
        polymarket_orderbook_markets=polymarket_orderbook_markets,
        kalshi_current_markets=kalshi_current_markets,
        combined_market_coverage=combined_market_coverage,
        coverage_target_met=coverage_target_met,
        matched_pairs_total=matched_pairs_total,
        polymarket_complement_flags=polymarket_complement_flags,
        kalshi_complement_flags=kalshi_complement_flags,
        crossvenue_flags=crossvenue_flags,
        basket_flags=basket_flags,
        flags_emitted=len(flags),
        polymarket_snapshot_output_path=polymarket_snapshot_output_path,
        crossvenue_snapshot_output_path=crossvenue_snapshot_output_path,
        kalshi_snapshot_output_path=kalshi_snapshot_output_path,
        basket_snapshot_output_path=basket_snapshot_output_path,
        error=error_msg,
    )
    append_jsonl(paths["run_log_path"], asdict(event))
    return event


def run_prediction_monitor(*, mode: str) -> None:
    config = load_prediction_config(CONFIG_PATH)

    if mode == "synthetic":
        print("[INFO] Starting prediction monitor in synthetic mode")
        event = run_monitor_cycle(
            config,
            cycle_index=1,
            mode="prediction_synthetic",
            synthetic_flags=build_synthetic_flags(),
        )
        print(f"[INFO] Synthetic prediction cycle complete | flags_emitted={event.flags_emitted}")
        if event.error:
            print(f"[WARN] {event.error}")
        return

    if mode == "live_once":
        event = run_monitor_cycle(
            config,
            cycle_index=1,
            mode="prediction_live_once",
        )
        print(
            f"[INFO] Live prediction cycle complete | flags_emitted={event.flags_emitted} | "
            f"market_coverage={event.combined_market_coverage}"
        )
        if event.error:
            print(f"[WARN] {event.error}")
        return

    if mode != "live_loop":
        raise ValueError(f"Unknown mode: {mode}")

    loop_interval_seconds = int(config.get("loop_interval_seconds", 60))
    max_cycles = int(config.get("max_cycles", 20))
    print("[INFO] Starting prediction monitor in live_loop mode")

    for cycle_index in range(1, max_cycles + 1):
        event = run_monitor_cycle(
            config,
            cycle_index=cycle_index,
            mode="prediction_live_loop",
        )
        print(
            f"[INFO] Cycle {cycle_index}/{max_cycles} | flags_emitted={event.flags_emitted} | "
            f"market_coverage={event.combined_market_coverage} | "
            f"duration_seconds={event.duration_seconds}"
        )
        if event.error:
            print(f"[WARN] {event.error}")
        if cycle_index < max_cycles:
            time.sleep(loop_interval_seconds)
