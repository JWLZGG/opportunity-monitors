from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from statistics import median
from typing import Any

from opportunity_monitors.common import ensure_dir, load_yaml, parse_ts, read_jsonl, round_float, write_json
from opportunity_monitors.crypto.scanner import evaluate_opportunity

CONFIG_PATH = Path("configs/crypto_arb_monitor.yaml")


@dataclass
class ReplayRow:
    pair_id: str
    buy_venue: str
    sell_venue: str
    target_size: float
    size_bucket: str
    latency_seconds: float
    source: str | None
    detected_ts_utc: str | None
    original_net_edge: float | None
    original_net_edge_bps: float | None
    original_confidence_score: float | None
    replay_status: str
    later_buy_ts_utc: str | None
    later_sell_ts_utc: str | None
    observed_state_found: bool
    replayable: bool
    later_state_executable: bool
    replayed_net_edge: float | None
    replayed_net_edge_bps: float | None
    replayed_confidence_score: float | None
    still_positive: bool
    false_positive: bool


def load_crypto_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    return load_yaml(path)


def _paths(config: dict[str, Any]) -> dict[str, Path]:
    raw = config.get("paths", {})
    return {
        "opportunity_log_path": Path(
            str(raw.get("opportunity_log_path", "logs/crypto_arb_opportunities.jsonl"))
        ),
        "book_log_path": Path(str(raw.get("book_log_path", "logs/crypto_arb_books.jsonl"))),
        "rows_csv": Path("artifacts/outputs/replay_crypto_rows.csv"),
        "summary_json": Path("artifacts/outputs/replay_crypto_summary.json"),
        "summary_md": Path("reports/replay_crypto_summary.md"),
    }


def size_bucket(target_size: float) -> str:
    if target_size <= 100.0:
        return "small"
    if target_size <= 500.0:
        return "medium"
    return "large"


def build_book_index(book_rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in book_rows:
        key = (str(row.get("pair_id")), str(row.get("venue")))
        index.setdefault(key, []).append(row)

    for key, rows in index.items():
        rows.sort(
            key=lambda row: parse_ts(row.get("received_ts_utc"))
            or parse_ts(row.get("snapshot_ts_utc"))
        )
    return index


def find_later_book(
    index: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    pair_id: str,
    venue: str,
    target_ts_utc: str,
) -> dict[str, Any] | None:
    target_ts = parse_ts(target_ts_utc)
    if target_ts is None:
        return None

    for row in index.get((pair_id, venue), []):
        row_ts = parse_ts(row.get("received_ts_utc")) or parse_ts(row.get("snapshot_ts_utc"))
        if row_ts is None:
            continue
        if row_ts >= target_ts:
            return row
    return None


def replay_flag(
    flag: dict[str, Any],
    *,
    book_index: dict[tuple[str, str], list[dict[str, Any]]],
    config: dict[str, Any],
    latency_seconds: float,
) -> ReplayRow:
    details = flag.get("details", {})
    if not isinstance(details, dict):
        details = {}

    pair_id = str(flag.get("pair_id") or flag.get("market_id") or "unknown")
    buy_venue = str(flag.get("venue_a") or "")
    sell_venue = str(flag.get("venue_b") or "")
    detected_ts = parse_ts(flag.get("detected_ts_utc") or flag.get("timestamp"))
    target_size = float(flag.get("target_size", 0.0))

    base = {
        "pair_id": pair_id,
        "buy_venue": buy_venue,
        "sell_venue": sell_venue,
        "target_size": target_size,
        "size_bucket": size_bucket(target_size),
        "latency_seconds": float(latency_seconds),
        "source": str(flag.get("source")) if flag.get("source") is not None else None,
        "detected_ts_utc": detected_ts.isoformat() if detected_ts is not None else None,
        "original_net_edge": round_float(details.get("net_edge")),
        "original_net_edge_bps": round_float(details.get("net_edge_bps")),
        "original_confidence_score": round_float(details.get("confidence_score")),
    }

    if detected_ts is None or not buy_venue or not sell_venue:
        return ReplayRow(
            replay_status="missing_detection_metadata",
            later_buy_ts_utc=None,
            later_sell_ts_utc=None,
            observed_state_found=False,
            replayable=False,
            later_state_executable=False,
            replayed_net_edge=None,
            replayed_net_edge_bps=None,
            replayed_confidence_score=None,
            still_positive=False,
            false_positive=False,
            **base,
        )

    later_ts_utc = (detected_ts + timedelta(seconds=float(latency_seconds))).isoformat()
    later_buy = find_later_book(index=book_index, pair_id=pair_id, venue=buy_venue, target_ts_utc=later_ts_utc)
    later_sell = find_later_book(index=book_index, pair_id=pair_id, venue=sell_venue, target_ts_utc=later_ts_utc)

    if later_buy is None or later_sell is None:
        return ReplayRow(
            replay_status="missing_later_snapshot",
            later_buy_ts_utc=later_buy.get("received_ts_utc") if later_buy else None,
            later_sell_ts_utc=later_sell.get("received_ts_utc") if later_sell else None,
            observed_state_found=False,
            replayable=False,
            later_state_executable=False,
            replayed_net_edge=None,
            replayed_net_edge_bps=None,
            replayed_confidence_score=None,
            still_positive=False,
            false_positive=False,
            **base,
        )

    evaluation = evaluate_opportunity(
        pair_id=pair_id,
        buy_book=later_buy,
        sell_book=later_sell,
        trade_size=target_size,
        config=config,
        detected_ts_utc=max(
            later_buy.get("received_ts_utc") or later_buy.get("snapshot_ts_utc"),
            later_sell.get("received_ts_utc") or later_sell.get("snapshot_ts_utc"),
        ),
        spread_history=None,
    )

    if not evaluation.get("executable"):
        return ReplayRow(
            replay_status="insufficient_later_liquidity",
            later_buy_ts_utc=later_buy.get("received_ts_utc"),
            later_sell_ts_utc=later_sell.get("received_ts_utc"),
            observed_state_found=True,
            replayable=False,
            later_state_executable=False,
            replayed_net_edge=None,
            replayed_net_edge_bps=None,
            replayed_confidence_score=None,
            still_positive=False,
            false_positive=False,
            **base,
        )

    replayed_net_edge = float(evaluation.get("net_edge", 0.0))
    original_net_edge = float(details.get("net_edge", 0.0))
    still_positive = replayed_net_edge > 0.0
    false_positive = original_net_edge > 0.0 and replayed_net_edge <= 0.0

    return ReplayRow(
        replay_status="still_positive" if still_positive else "false_positive",
        later_buy_ts_utc=later_buy.get("received_ts_utc"),
        later_sell_ts_utc=later_sell.get("received_ts_utc"),
        observed_state_found=True,
        replayable=True,
        later_state_executable=True,
        replayed_net_edge=round_float(replayed_net_edge),
        replayed_net_edge_bps=round_float(evaluation.get("net_edge_bps")),
        replayed_confidence_score=round_float(evaluation.get("confidence_score")),
        still_positive=still_positive,
        false_positive=false_positive,
        **base,
    )


def estimate_half_life_seconds(replay_rows: list[ReplayRow]) -> float | None:
    replayable_rows = [row for row in replay_rows if row.replayable]
    if not replayable_rows:
        return None

    for latency in sorted({row.latency_seconds for row in replayable_rows}):
        subset = [row for row in replayable_rows if row.latency_seconds == latency]
        share_lost = sum(1 for row in subset if not row.still_positive) / len(subset)
        if share_lost >= 0.5:
            return latency
    return None


def build_summary(replay_rows: list[ReplayRow]) -> dict[str, Any]:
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
            "replayable_rows": len(replayable),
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
    replay_rows: list[ReplayRow],
    summary: dict[str, Any],
    *,
    config: dict[str, Any],
) -> None:
    paths = _paths(config)
    ensure_dir(paths["rows_csv"].parent)
    ensure_dir(paths["summary_json"].parent)
    ensure_dir(paths["summary_md"].parent)

    with paths["rows_csv"].open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(ReplayRow.__annotations__.keys()))
        writer.writeheader()
        for row in replay_rows:
            writer.writerow(asdict(row))

    write_json(paths["summary_json"], summary)

    lines = [
        "# Crypto Replay Summary",
        "",
        f"- Replay rows: {summary['replay_rows']}",
        f"- Replayable rows: {summary['replayable_rows']}",
        f"- Latency scenarios: {summary['latency_scenarios']}",
        f"- Estimated half-life (seconds): {summary['half_life_seconds']}",
        "",
        "## By latency",
        "",
        "| Latency (s) | Rows | Replayable rows | False positive rate | Still positive rate | Avg replayed net edge |",
        "|---:|---:|---:|---:|---:|---:|",
    ]

    for item in summary["by_latency"]:
        lines.append(
            f"| {item['latency_seconds']} | {item['rows']} | {item['replayable_rows']} | "
            f"{item['false_positive_rate']} | {item['still_positive_rate']} | "
            f"{item['avg_replayed_net_edge']} |"
        )

    paths["summary_md"].write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_crypto_replay() -> None:
    config = load_crypto_config(CONFIG_PATH)
    paths = _paths(config)
    flags = read_jsonl(paths["opportunity_log_path"])
    book_rows = read_jsonl(paths["book_log_path"])
    book_index = build_book_index(book_rows)
    latencies = [float(x) for x in config.get("latency_scenarios_seconds", [0.25, 1.0, 3.0])]

    replay_rows = [
        replay_flag(flag, book_index=book_index, config=config, latency_seconds=latency)
        for flag in flags
        for latency in latencies
    ]
    summary = build_summary(replay_rows)
    summary["flags_input"] = len(flags)
    write_outputs(replay_rows, summary, config=config)

    print(f"[INFO] Crypto replay rows: {summary['replay_rows']}")
    print(f"[INFO] Crypto replayable rows: {summary['replayable_rows']}")
