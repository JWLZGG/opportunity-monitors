from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from opportunity_monitors.common import load_yaml, parse_ts, read_json, read_jsonl, write_json

CONFIG_PATH = Path("configs/opportunity_monitors.yaml")


def _mean_int(values: list[int]) -> float | None:
    if not values:
        return None
    return round(mean(values), 3)


def _latest_value(rows: list[dict[str, Any]], key: str) -> Any:
    for row in reversed(rows):
        value = row.get(key)
        if value is not None:
            return value
    return None


def _sorted_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: parse_ts(row.get("ts_utc"))
        or parse_ts(row.get("cycle_end_utc"))
        or parse_ts(row.get("detected_ts_utc"))
        or datetime.min.replace(tzinfo=UTC),
    )


def _operational_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if "synthetic" not in str(row.get("mode") or row.get("source") or "").lower()
    ]


def _success_counts(rows: list[dict[str, Any]]) -> tuple[int, int]:
    successful = sum(1 for row in rows if not row.get("error"))
    failed = len(rows) - successful
    return successful, failed


def _successful_crypto_cycles(rows: list[dict[str, Any]]) -> tuple[int, int]:
    successful = sum(
        1
        for row in rows
        if not row.get("error") and int(row.get("books_total") or 0) > 0
    )
    failed = len(rows) - successful
    return successful, failed


def _successful_prediction_cycles(rows: list[dict[str, Any]]) -> tuple[int, int]:
    successful = sum(
        1
        for row in rows
        if not row.get("error") and int(row.get("combined_market_coverage") or 0) > 0
    )
    failed = len(rows) - successful
    return successful, failed


def _nearest_false_positive_rate(summary: dict[str, Any] | None, target_latency: float = 1.0) -> float | None:
    if not summary:
        return None

    best_value = None
    best_distance = None
    for item in summary.get("by_latency", []):
        if not isinstance(item, dict):
            continue
        latency = item.get("latency_seconds")
        value = item.get("false_positive_rate")
        if latency is None or value is None:
            continue
        distance = abs(float(latency) - target_latency)
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_value = float(value)
    return round(best_value, 6) if best_value is not None else None


def _bool_status(ok: bool) -> str:
    return "PASS" if ok else "HOLD"


def _crypto_readiness(base_dir: Path, config: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    crypto_cfg = config.get("crypto", {})
    run_rows = _operational_rows(
        _sorted_rows(
        read_jsonl(base_dir / str(crypto_cfg.get("run_log_path", "logs/crypto_arb_runs.jsonl")))
        )
    )
    flag_rows = read_jsonl(
        base_dir / str(crypto_cfg.get("opportunity_log_path", "logs/crypto_arb_opportunities.jsonl"))
    )
    replay_summary = read_json(
        base_dir / str(crypto_cfg.get("replay_summary_path", "artifacts/outputs/replay_crypto_summary.json"))
    )

    successful_cycles, failed_cycles = _successful_crypto_cycles(run_rows)
    books_totals = [int(row.get("books_total", 0)) for row in run_rows if row.get("books_total") is not None]
    flags_per_cycle = [int(row.get("flags_emitted", 0)) for row in run_rows if row.get("flags_emitted") is not None]

    replayable_rows = int((replay_summary or {}).get("replayable_rows", 0))
    false_positive_rate_1s = _nearest_false_positive_rate(replay_summary)
    half_life_seconds = (replay_summary or {}).get("half_life_seconds")

    min_successful_cycles = int(rules.get("crypto_min_successful_cycles", 3))
    min_books_per_cycle = int(rules.get("crypto_min_books_per_cycle", 15))
    min_replayable_rows = int(rules.get("crypto_min_replayable_rows", 20))

    run_evidence_ready = (
        successful_cycles >= min_successful_cycles
        and max(books_totals, default=0) >= min_books_per_cycle
    )
    replay_evidence_ready = replayable_rows >= min_replayable_rows

    return {
        "cycles_total": len(run_rows),
        "successful_cycles": successful_cycles,
        "failed_cycles": failed_cycles,
        "flags_total": len(flag_rows),
        "latest_cycle_ts_utc": _latest_value(run_rows, "ts_utc"),
        "latest_books_total": _latest_value(run_rows, "books_total"),
        "avg_books_total": _mean_int(books_totals),
        "avg_flags_per_cycle": _mean_int(flags_per_cycle),
        "replayable_rows": replayable_rows,
        "false_positive_rate_1s": false_positive_rate_1s,
        "half_life_seconds": half_life_seconds,
        "run_evidence_ready": run_evidence_ready,
        "replay_evidence_ready": replay_evidence_ready,
        "ready_for_execution_validation": run_evidence_ready and replay_evidence_ready,
        "targets": {
            "min_successful_cycles": min_successful_cycles,
            "min_books_per_cycle": min_books_per_cycle,
            "min_replayable_rows": min_replayable_rows,
        },
    }


def _prediction_readiness(base_dir: Path, config: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    prediction_cfg = config.get("prediction", {})
    run_rows = _operational_rows(
        _sorted_rows(
        read_jsonl(base_dir / str(prediction_cfg.get("run_log_path", "logs/prediction_monitor_runs.jsonl")))
        )
    )
    flag_rows = read_jsonl(
        base_dir / str(prediction_cfg.get("opportunity_log_path", "logs/prediction_monitor_opportunities.jsonl"))
    )
    replay_summary = read_json(
        base_dir / str(
            prediction_cfg.get(
                "replay_summary_path",
                "artifacts/outputs/replay_prediction_summary.json",
            )
        )
    )

    successful_cycles, failed_cycles = _successful_prediction_cycles(run_rows)
    coverage_values = [
        int(row.get("combined_market_coverage", 0))
        for row in run_rows
        if row.get("combined_market_coverage") is not None
    ]
    matched_pair_values = [
        int(row.get("matched_pairs_total", 0))
        for row in run_rows
        if row.get("matched_pairs_total") is not None
    ]
    flag_types: dict[str, int] = {}
    for row in flag_rows:
        flag_type = str(row.get("flag_type") or "unknown")
        flag_types[flag_type] = flag_types.get(flag_type, 0) + 1

    min_successful_cycles = int(rules.get("prediction_min_successful_cycles", 1))
    min_market_coverage = int(rules.get("prediction_min_market_coverage", 50))
    min_detector_types = int(rules.get("prediction_min_detector_types", 2))
    min_matched_pairs = int(rules.get("prediction_min_matched_pairs", 1))
    min_replayable_rows = int(rules.get("prediction_min_replayable_rows", 1))

    replayable_rows = int((replay_summary or {}).get("replayable_rows", 0))
    false_positive_rate_1s = _nearest_false_positive_rate(replay_summary)
    half_life_seconds = (replay_summary or {}).get("half_life_seconds")

    run_evidence_ready = successful_cycles >= min_successful_cycles
    coverage_ready = max(coverage_values, default=0) >= min_market_coverage
    detector_diversity_ready = len(flag_types) >= min_detector_types
    matched_pairs_ready = max(matched_pair_values, default=0) >= min_matched_pairs
    replay_evidence_ready = replayable_rows >= min_replayable_rows

    return {
        "cycles_total": len(run_rows),
        "successful_cycles": successful_cycles,
        "failed_cycles": failed_cycles,
        "flags_total": len(flag_rows),
        "latest_cycle_ts_utc": _latest_value(run_rows, "ts_utc"),
        "latest_market_coverage": _latest_value(run_rows, "combined_market_coverage"),
        "max_market_coverage": max(coverage_values, default=0),
        "latest_matched_pairs_total": _latest_value(run_rows, "matched_pairs_total"),
        "max_matched_pairs_total": max(matched_pair_values, default=0),
        "flag_type_count": len(flag_types),
        "flag_type_breakdown": sorted(flag_types.items(), key=lambda item: (-item[1], item[0])),
        "replayable_rows": replayable_rows,
        "false_positive_rate_1s": false_positive_rate_1s,
        "half_life_seconds": half_life_seconds,
        "run_evidence_ready": run_evidence_ready,
        "coverage_ready": coverage_ready,
        "matched_pairs_ready": matched_pairs_ready,
        "detector_diversity_ready": detector_diversity_ready,
        "replay_evidence_ready": replay_evidence_ready,
        "ready_for_capture_validation": (
            run_evidence_ready
            and coverage_ready
            and matched_pairs_ready
            and detector_diversity_ready
            and replay_evidence_ready
        ),
        "targets": {
            "min_successful_cycles": min_successful_cycles,
            "min_market_coverage": min_market_coverage,
            "min_detector_types": min_detector_types,
            "min_matched_pairs": min_matched_pairs,
            "min_replayable_rows": min_replayable_rows,
        },
    }


def _next_actions(crypto: dict[str, Any], prediction: dict[str, Any]) -> list[str]:
    actions: list[str] = []

    if not crypto["run_evidence_ready"]:
        actions.append(
            "Run the crypto monitor long enough to produce at least "
            f"{crypto['targets']['min_successful_cycles']} successful cycles with full venue coverage."
        )
    if not crypto["replay_evidence_ready"]:
        actions.append(
            "Generate more replayable crypto evidence and rerun replay until replayable rows reach at least "
            f"{crypto['targets']['min_replayable_rows']}."
        )
    if not prediction["coverage_ready"]:
        actions.append(
            "Run the prediction monitor live until combined live-market coverage reaches at least "
            f"{prediction['targets']['min_market_coverage']} markets."
        )
    if not prediction["matched_pairs_ready"]:
        actions.append(
            "Improve matched-pair discovery so the live run consistently finds at least "
            f"{prediction['targets']['min_matched_pairs']} matched cross-venue pair."
        )
    if not prediction["replay_evidence_ready"]:
        actions.append(
            "Generate replayable prediction evidence and rerun prediction replay until replayable rows reach at least "
            f"{prediction['targets']['min_replayable_rows']}."
        )
    if not prediction["detector_diversity_ready"]:
        actions.append(
            "Keep prediction capture live until at least "
            f"{prediction['targets']['min_detector_types']} detector families appear in the logs."
        )

    if not actions:
        actions.append("Continue live validation and threshold tuning; the current evidence clears the configured readiness gates.")
    return actions


def build_readiness_payload(config: dict[str, Any]) -> dict[str, Any]:
    base_dir = Path(str(config.get("_base_dir", ".")))
    rules = config.get("readiness_rules", {})
    crypto = _crypto_readiness(base_dir, config, rules)
    prediction = _prediction_readiness(base_dir, config, rules)

    overall_ready = crypto["ready_for_execution_validation"] and prediction["ready_for_capture_validation"]

    return {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "overall": {
            "status": _bool_status(overall_ready),
            "definition_of_done_tracking": overall_ready,
        },
        "crypto": crypto,
        "prediction": prediction,
        "next_actions": _next_actions(crypto, prediction),
    }


def build_readiness_markdown(payload: dict[str, Any]) -> str:
    crypto = payload["crypto"]
    prediction = payload["prediction"]
    overall = payload["overall"]

    lines = [
        "# Opportunity Monitors Readiness Report",
        "",
        f"Generated at: {payload['generated_at_utc']}",
        "",
        "## Overall",
        "",
        f"- Status: {overall['status']}",
        f"- Definition of done tracking: {overall['definition_of_done_tracking']}",
        "",
        "## Crypto",
        "",
        f"- Status: {_bool_status(crypto['ready_for_execution_validation'])}",
        f"- Successful cycles: {crypto['successful_cycles']} / {crypto['cycles_total']}",
        f"- Latest books total: {crypto['latest_books_total']}",
        f"- Avg books total: {crypto['avg_books_total']}",
        f"- Replayable rows: {crypto['replayable_rows']}",
        f"- False-positive rate near 1 second: {crypto['false_positive_rate_1s']}",
        f"- Opportunity half-life (seconds): {crypto['half_life_seconds']}",
        "",
        "## Prediction",
        "",
        f"- Status: {_bool_status(prediction['ready_for_capture_validation'])}",
        f"- Successful cycles: {prediction['successful_cycles']} / {prediction['cycles_total']}",
        f"- Latest market coverage: {prediction['latest_market_coverage']}",
        f"- Max market coverage: {prediction['max_market_coverage']}",
        f"- Latest matched pairs: {prediction['latest_matched_pairs_total']}",
        f"- Replayable rows: {prediction['replayable_rows']}",
        f"- False-positive rate near 1 second: {prediction['false_positive_rate_1s']}",
        f"- Opportunity half-life (seconds): {prediction['half_life_seconds']}",
        f"- Flag types: {prediction['flag_type_breakdown']}",
        "",
        "## Gates",
        "",
        f"- Crypto run evidence: {_bool_status(crypto['run_evidence_ready'])}",
        f"- Crypto replay evidence: {_bool_status(crypto['replay_evidence_ready'])}",
        f"- Prediction run evidence: {_bool_status(prediction['run_evidence_ready'])}",
        f"- Prediction coverage: {_bool_status(prediction['coverage_ready'])}",
        f"- Prediction matched pairs: {_bool_status(prediction['matched_pairs_ready'])}",
        f"- Prediction replay evidence: {_bool_status(prediction['replay_evidence_ready'])}",
        f"- Prediction detector diversity: {_bool_status(prediction['detector_diversity_ready'])}",
        "",
        "## Next Actions",
        "",
    ]

    lines.extend(f"- {action}" for action in payload["next_actions"])
    lines.append("")
    return "\n".join(lines)


def generate_readiness_report(
    *,
    config_path: str | Path = CONFIG_PATH,
    output_path: str | Path | None = None,
    json_output_path: str | Path | None = None,
) -> tuple[Path, Path]:
    config_file = Path(config_path)
    config = load_yaml(config_file)
    base_dir = config_file.parent.parent if config_file.parent.name == "configs" else config_file.parent
    config["_base_dir"] = str(base_dir)

    md_path = Path(output_path) if output_path is not None else Path(
        str(config.get("readiness_report_output_path", "reports/opportunity_monitors_readiness.md"))
    )
    json_path = Path(json_output_path) if json_output_path is not None else Path(
        str(config.get("readiness_json_output_path", "artifacts/outputs/opportunity_monitors_readiness.json"))
    )

    if not md_path.is_absolute():
        md_path = base_dir / md_path
    if not json_path.is_absolute():
        json_path = base_dir / json_path

    payload = build_readiness_payload(config)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(build_readiness_markdown(payload), encoding="utf-8")
    write_json(json_path, payload)
    return md_path, json_path
