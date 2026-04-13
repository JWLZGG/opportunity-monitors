import shutil
import uuid
from pathlib import Path

from opportunity_monitors.common import ensure_dir, write_json
from opportunity_monitors.reporting.weekly_report import generate_weekly_report


def test_generate_weekly_report():
    scratch = Path("test_tmp_local") / f"weekly_{uuid.uuid4().hex}"
    try:
        logs_dir = ensure_dir(scratch / "logs")
        artifacts_dir = ensure_dir(scratch / "artifacts" / "outputs")
        reports_dir = ensure_dir(scratch / "reports")

        (logs_dir / "crypto_arb_opportunities.jsonl").write_text(
            '{"pair_id":"BTC/USDT","details":{"net_edge":1.25,"net_edge_bps":12.5,"confidence_score":0.8}}\n',
            encoding="utf-8",
        )
        (logs_dir / "prediction_monitor_opportunities.jsonl").write_text(
            '{"market_id":"btc-above-100k","flag_type":"cross_venue_divergence","details":{"net_edge":0.22,"net_edge_bps":220.0}}\n',
            encoding="utf-8",
        )
        (logs_dir / "prediction_monitor_runs.jsonl").write_text(
            '{"combined_market_coverage":60,"coverage_target_met":true,"matched_pairs_total":7,"polymarket_orderbook_markets":50}\n',
            encoding="utf-8",
        )
        write_json(
            artifacts_dir / "replay_crypto_summary.json",
            {
                "replayable_rows": 5,
                "half_life_seconds": 1.0,
                "by_latency": [{"latency_seconds": 1.0, "false_positive_rate": 0.2}],
            },
        )
        write_json(
            artifacts_dir / "replay_prediction_summary.json",
            {
                "replayable_rows": 4,
                "half_life_seconds": 5.0,
                "by_latency": [{"latency_seconds": 1.0, "false_positive_rate": 0.1}],
            },
        )

        config_path = scratch / "opportunity_monitors.yaml"
        config_path.write_text(
            """
report_output_path: reports/opportunity_monitors_weekly.md
crypto:
  opportunity_log_path: logs/crypto_arb_opportunities.jsonl
  replay_summary_path: artifacts/outputs/replay_crypto_summary.json
prediction:
  opportunity_log_path: logs/prediction_monitor_opportunities.jsonl
  run_log_path: logs/prediction_monitor_runs.jsonl
  replay_summary_path: artifacts/outputs/replay_prediction_summary.json
horizon_one_decisions:
  - id: expand_crypto_universe
    prompt: Should we expand?
  - id: deepen_prediction_capture
    prompt: Should we deepen prediction capture?
  - id: tighten_monitor_thresholds
    prompt: Should we tighten thresholds?
recommendation_rules:
  min_replayable_rows: 2
  max_false_positive_rate: 0.25
  min_prediction_market_coverage: 50
  min_prediction_flag_types: 1
""".strip(),
            encoding="utf-8",
        )

        report_path = generate_weekly_report(
            config_path=config_path,
            output_path=reports_dir / "weekly.md",
        )

        text = report_path.read_text(encoding="utf-8")
        assert "Opportunity Monitors Weekly Report" in text
        assert "Crypto flags" in text
        assert "Prediction-market monitor" in text
        assert "Cross-venue flags" in text
        assert "Prediction replayable rows: 4" in text
        assert "Should we expand?" in text
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
