import json
import shutil
import uuid
from pathlib import Path

from opportunity_monitors.common import ensure_dir, write_json
from opportunity_monitors.reporting.readiness_report import generate_readiness_report


def test_generate_readiness_report():
    scratch = Path("test_tmp_local") / f"readiness_{uuid.uuid4().hex}"
    try:
        logs_dir = ensure_dir(scratch / "logs")
        artifacts_dir = ensure_dir(scratch / "artifacts" / "outputs")
        reports_dir = ensure_dir(scratch / "reports")

        (logs_dir / "crypto_arb_runs.jsonl").write_text(
            "\n".join(
                [
                    '{"ts_utc":"2026-03-30T00:00:00+00:00","books_total":15,"flags_emitted":2,"error":null}',
                    '{"ts_utc":"2026-03-30T00:01:00+00:00","books_total":15,"flags_emitted":1,"error":null}',
                    '{"ts_utc":"2026-03-30T00:02:00+00:00","books_total":15,"flags_emitted":0,"error":null}',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (logs_dir / "crypto_arb_opportunities.jsonl").write_text(
            '{"pair_id":"BTC/USDT","details":{"net_edge":1.1,"net_edge_bps":11.0}}\n',
            encoding="utf-8",
        )
        write_json(
            artifacts_dir / "replay_crypto_summary.json",
            {
                "replayable_rows": 25,
                "half_life_seconds": 1.0,
                "by_latency": [{"latency_seconds": 1.0, "false_positive_rate": 0.15}],
            },
        )

        (logs_dir / "prediction_monitor_runs.jsonl").write_text(
            "\n".join(
                [
                    '{"ts_utc":"2026-03-30T00:02:30+00:00","mode":"prediction_synthetic","combined_market_coverage":0,"matched_pairs_total":0,"error":null}',
                    '{"ts_utc":"2026-03-30T00:03:00+00:00","mode":"prediction_live_once","combined_market_coverage":60,"matched_pairs_total":4,"error":null}',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (logs_dir / "prediction_monitor_opportunities.jsonl").write_text(
            "\n".join(
                [
                    '{"flag_type":"cross_venue_divergence","market_id":"m1","details":{"net_edge":0.2,"net_edge_bps":20.0}}',
                    '{"flag_type":"complement_sanity","market_id":"m2","details":{"net_edge":0.1,"net_edge_bps":10.0}}',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        write_json(
            artifacts_dir / "replay_prediction_summary.json",
            {
                "replayable_rows": 3,
                "half_life_seconds": 5.0,
                "by_latency": [{"latency_seconds": 1.0, "false_positive_rate": 0.2}],
            },
        )

        config_path = scratch / "opportunity_monitors.yaml"
        config_path.write_text(
            """
report_output_path: reports/opportunity_monitors_weekly.md
readiness_report_output_path: reports/readiness.md
readiness_json_output_path: artifacts/outputs/readiness.json
crypto:
  run_log_path: logs/crypto_arb_runs.jsonl
  opportunity_log_path: logs/crypto_arb_opportunities.jsonl
  replay_summary_path: artifacts/outputs/replay_crypto_summary.json
prediction:
  run_log_path: logs/prediction_monitor_runs.jsonl
  opportunity_log_path: logs/prediction_monitor_opportunities.jsonl
  replay_summary_path: artifacts/outputs/replay_prediction_summary.json
readiness_rules:
  crypto_min_successful_cycles: 3
  crypto_min_books_per_cycle: 15
  crypto_min_replayable_rows: 20
  prediction_min_successful_cycles: 1
  prediction_min_market_coverage: 50
  prediction_min_detector_types: 2
  prediction_min_matched_pairs: 1
  prediction_min_replayable_rows: 1
""".strip(),
            encoding="utf-8",
        )

        md_path, json_path = generate_readiness_report(
            config_path=config_path,
            output_path=reports_dir / "readiness.md",
            json_output_path=artifacts_dir / "readiness.json",
        )

        text = md_path.read_text(encoding="utf-8")
        payload = json.loads(json_path.read_text(encoding="utf-8"))

        assert "Opportunity Monitors Readiness Report" in text
        assert "Status: PASS" in text
        assert payload["overall"]["definition_of_done_tracking"] is True
        assert payload["crypto"]["ready_for_execution_validation"] is True
        assert payload["prediction"]["ready_for_capture_validation"] is True
        assert payload["prediction"]["replay_evidence_ready"] is True
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
