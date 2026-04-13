from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

from opportunity_monitors.common import load_yaml, read_json, read_jsonl

CONFIG_PATH = Path("configs/opportunity_monitors.yaml")


def _operational_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if "synthetic" not in str(row.get("mode") or row.get("source") or "").lower()
    ]


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = int(round((len(ordered) - 1) * pct))
    return ordered[idx]


def _edge_summary(flags: list[dict[str, Any]]) -> dict[str, Any]:
    net_edges: list[float] = []
    net_edge_bps: list[float] = []
    confidence_scores: list[float] = []
    by_market: dict[str, int] = {}

    for flag in flags:
        details = flag.get("details", {})
        if not isinstance(details, dict):
            continue

        market_id = str(flag.get("pair_id") or flag.get("market_id") or "unknown")
        by_market[market_id] = by_market.get(market_id, 0) + 1

        if details.get("net_edge") is not None:
            net_edges.append(float(details["net_edge"]))
        if details.get("net_edge_bps") is not None:
            net_edge_bps.append(float(details["net_edge_bps"]))
        if details.get("confidence_score") is not None:
            confidence_scores.append(float(details["confidence_score"]))

    return {
        "flag_count": len(flags),
        "avg_net_edge": round(sum(net_edges) / len(net_edges), 6) if net_edges else None,
        "median_net_edge": round(median(net_edges), 6) if net_edges else None,
        "p95_net_edge": round(_percentile(net_edges, 0.95), 6) if net_edges else None,
        "avg_net_edge_bps": round(sum(net_edge_bps) / len(net_edge_bps), 4) if net_edge_bps else None,
        "median_confidence": round(median(confidence_scores), 6) if confidence_scores else None,
        "top_markets": sorted(by_market.items(), key=lambda x: (-x[1], x[0]))[:5],
    }


def _prediction_summary(flags: list[dict[str, Any]], run_events: list[dict[str, Any]]) -> dict[str, Any]:
    summary = _edge_summary(flags)
    flag_types: dict[str, int] = {}
    coverage_values: list[int] = []
    orderbook_values: list[int] = []
    matched_pairs_values: list[int] = []
    coverage_target_met_runs = 0

    for flag in flags:
        flag_type = str(flag.get("flag_type") or "unknown")
        flag_types[flag_type] = flag_types.get(flag_type, 0) + 1

    for event in run_events:
        coverage = event.get("combined_market_coverage")
        if coverage is not None:
            coverage_values.append(int(coverage))

        orderbook_markets = event.get("polymarket_orderbook_markets")
        if orderbook_markets is not None:
            orderbook_values.append(int(orderbook_markets))

        matched_pairs = event.get("matched_pairs_total")
        if matched_pairs is not None:
            matched_pairs_values.append(int(matched_pairs))

        if bool(event.get("coverage_target_met")):
            coverage_target_met_runs += 1

    summary.update(
        {
            "run_count": len(run_events),
            "crossvenue_flags": flag_types.get("cross_venue_divergence", 0),
            "complement_flags": flag_types.get("complement_sanity", 0),
            "flag_type_breakdown": sorted(flag_types.items(), key=lambda item: (-item[1], item[0])),
            "flag_type_count": len(flag_types),
            "latest_market_coverage": coverage_values[-1] if coverage_values else None,
            "max_market_coverage": max(coverage_values) if coverage_values else None,
            "latest_polymarket_orderbook_markets": orderbook_values[-1] if orderbook_values else None,
            "latest_matched_pairs_total": matched_pairs_values[-1] if matched_pairs_values else None,
            "coverage_target_met_runs": coverage_target_met_runs,
        }
    )
    return summary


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


def build_weekly_report(config: dict[str, Any]) -> str:
    base_dir = Path(str(config.get("_base_dir", ".")))
    crypto_cfg = config.get("crypto", {})
    crypto_flags = read_jsonl(base_dir / str(crypto_cfg.get("opportunity_log_path", "logs/crypto_arb_opportunities.jsonl")))
    crypto_replay = read_json(base_dir / str(crypto_cfg.get("replay_summary_path", "artifacts/outputs/replay_crypto_summary.json")))
    prediction_cfg = config.get("prediction", {})
    prediction_flags = read_jsonl(
        base_dir / str(prediction_cfg.get("opportunity_log_path", "logs/prediction_monitor_opportunities.jsonl"))
    )
    prediction_runs = _operational_rows(read_jsonl(
        base_dir / str(prediction_cfg.get("run_log_path", "logs/prediction_monitor_runs.jsonl"))
    ))
    prediction_replay = read_json(
        base_dir / str(
            prediction_cfg.get(
                "replay_summary_path",
                "artifacts/outputs/replay_prediction_summary.json",
            )
        )
    )

    crypto = _edge_summary(crypto_flags)
    crypto["replayable_rows"] = crypto_replay.get("replayable_rows") if crypto_replay else 0
    crypto["half_life_seconds"] = crypto_replay.get("half_life_seconds") if crypto_replay else None
    crypto["false_positive_rate_1s"] = _nearest_false_positive_rate(crypto_replay)
    prediction = _prediction_summary(prediction_flags, prediction_runs)
    prediction["replayable_rows"] = prediction_replay.get("replayable_rows") if prediction_replay else 0
    prediction["half_life_seconds"] = prediction_replay.get("half_life_seconds") if prediction_replay else None
    prediction["false_positive_rate_1s"] = _nearest_false_positive_rate(prediction_replay)

    rules = config.get("recommendation_rules", {})
    min_replayable_rows = int(rules.get("min_replayable_rows", 20))
    max_false_positive_rate = float(rules.get("max_false_positive_rate", 0.25))
    min_prediction_market_coverage = int(rules.get("min_prediction_market_coverage", 50))
    min_prediction_flag_types = int(rules.get("min_prediction_flag_types", 2))

    recommendation_lines: list[str] = []
    for decision in config.get("horizon_one_decisions", []):
        if not isinstance(decision, dict):
            continue
        decision_id = str(decision.get("id"))
        prompt = str(decision.get("prompt"))

        if decision_id == "expand_crypto_universe":
            if crypto["replayable_rows"] < min_replayable_rows:
                recommendation = (
                    "Hold the crypto universe stable until replay coverage improves."
                )
            elif crypto["false_positive_rate_1s"] is not None and crypto["false_positive_rate_1s"] <= max_false_positive_rate:
                recommendation = (
                    "Expand selectively because the 1-second false-positive rate is within tolerance."
                )
            else:
                recommendation = (
                    "Do not expand yet because replay quality is still too noisy."
                )
        elif decision_id == "deepen_prediction_capture":
            if (prediction["max_market_coverage"] or 0) < min_prediction_market_coverage:
                recommendation = (
                    "Yes. Increase prediction-market coverage until the scanner consistently covers at least 50 live markets."
                )
            elif (prediction["latest_matched_pairs_total"] or 0) == 0:
                recommendation = (
                    "Yes. Market capture is broad, but matched-pair discovery still needs work before adding more prediction detectors."
                )
            elif prediction["flag_type_count"] < min_prediction_flag_types:
                recommendation = (
                    "Yes. Keep enriching capture because only one prediction detector family is consistently appearing in the logs."
                )
            else:
                recommendation = (
                    "No. Current prediction capture is broad enough to add another detector without sacrificing the existing feeds."
                )
        else:
            if crypto["false_positive_rate_1s"] is None:
                recommendation = "Keep thresholds unchanged until replay evidence is richer."
            elif crypto["false_positive_rate_1s"] > max_false_positive_rate:
                recommendation = "Tighten thresholds because replay is breaching the false-positive tolerance."
            else:
                recommendation = "Keep thresholds where they are for now."

        recommendation_lines.append(f"- {prompt} Recommendation: {recommendation}")

    report_date = datetime.now(UTC).strftime("%Y-%m-%d")
    lines = [
        "# Opportunity Monitors Weekly Report",
        "",
        f"Report date: {report_date} UTC",
        "",
        "## Executive summary",
        "",
        f"- Crypto flags: {crypto['flag_count']}",
        f"- Crypto replayable rows: {crypto['replayable_rows']}",
        f"- Crypto false-positive rate near 1 second: {crypto['false_positive_rate_1s']}",
        f"- Prediction flags: {prediction['flag_count']}",
        f"- Prediction max market coverage: {prediction['max_market_coverage']}",
        f"- Prediction latest matched pairs: {prediction['latest_matched_pairs_total']}",
        f"- Prediction replayable rows: {prediction['replayable_rows']}",
        "",
        "## Crypto arbitrage monitor",
        "",
        f"- Avg net edge: {crypto['avg_net_edge']}",
        f"- P95 net edge: {crypto['p95_net_edge']}",
        f"- Avg net edge bps: {crypto['avg_net_edge_bps']}",
        f"- Median confidence: {crypto['median_confidence']}",
        f"- Opportunity half-life (seconds): {crypto['half_life_seconds']}",
        f"- Top pairs by flags: {crypto['top_markets']}",
        "",
        "## Prediction-market monitor",
        "",
        f"- Avg net edge: {prediction['avg_net_edge']}",
        f"- P95 net edge: {prediction['p95_net_edge']}",
        f"- Cross-venue flags: {prediction['crossvenue_flags']}",
        f"- Complement flags: {prediction['complement_flags']}",
        f"- Latest market coverage: {prediction['latest_market_coverage']}",
        f"- Latest Polymarket orderbook markets: {prediction['latest_polymarket_orderbook_markets']}",
        f"- Coverage-target-met runs: {prediction['coverage_target_met_runs']} of {prediction['run_count']}",
        f"- False-positive rate near 1 second: {prediction['false_positive_rate_1s']}",
        f"- Opportunity half-life (seconds): {prediction['half_life_seconds']}",
        f"- Flag types: {prediction['flag_type_breakdown']}",
        f"- Top markets by flags: {prediction['top_markets']}",
        "",
        "## Horizon One decisions",
        "",
        *recommendation_lines,
        "",
        "## Notes",
        "",
        "- Crypto false-positive rate and half-life come from replayed crypto order book snapshots.",
        "- Prediction false-positive rate and half-life come from replayed prediction monitor snapshots when replayable rows exist.",
        "- Horizon One decision prompts are editable in `configs/opportunity_monitors.yaml`.",
        "",
    ]
    return "\n".join(lines)


def generate_weekly_report(
    *,
    config_path: str | Path = CONFIG_PATH,
    output_path: str | Path | None = None,
) -> Path:
    config_file = Path(config_path)
    config = load_yaml(config_file)
    base_dir = config_file.parent.parent if config_file.parent.name == "configs" else config_file.parent
    config["_base_dir"] = str(base_dir)
    final_path = Path(output_path) if output_path is not None else Path(
        str(config.get("report_output_path", "reports/opportunity_monitors_weekly.md"))
    )
    if not final_path.is_absolute():
        final_path = base_dir / final_path
    final_path.parent.mkdir(parents=True, exist_ok=True)
    final_path.write_text(build_weekly_report(config), encoding="utf-8")
    return final_path
