import json
import shutil
import uuid
from pathlib import Path

import opportunity_monitors.prediction.runtime as prediction_runtime
from opportunity_monitors.common import read_jsonl
from opportunity_monitors.prediction.runtime import run_monitor_cycle


def test_prediction_synthetic_cycle_writes_logs_and_ranked_snapshot():
    scratch = Path("test_tmp_local") / f"prediction_{uuid.uuid4().hex}"
    try:
        run_log_path = scratch / "logs" / "prediction_runs.jsonl"
        opportunity_log_path = scratch / "logs" / "prediction_flags.jsonl"
        ranked_snapshot_path = scratch / "artifacts" / "prediction_ranked_latest.json"

        config = {
            "prediction_market_min_total_markets": 50,
            "paths": {
                "run_log_path": str(run_log_path),
                "opportunity_log_path": str(opportunity_log_path),
                "ranked_snapshot_path": str(ranked_snapshot_path),
            },
            "scanner": {
                "ranked_console_top_n": 10,
            },
        }
        synthetic_flags = [
            {
                "flag_type": "cross_venue_divergence",
                "market_id": "btc-above-100k",
                "venue_a": "polymarket",
                "venue_b": "kalshi",
                "target_size": 100.0,
                "threshold_bps": 10.0,
                "details": {
                    "net_edge": 3.25,
                    "net_edge_bps": 325.0,
                },
                "inputs": {
                    "buy_asks": [{"price": 0.6, "size": 100.0}],
                    "sell_bids": [{"price": 0.64, "size": 100.0}],
                },
            }
        ]

        event = run_monitor_cycle(
            config,
            cycle_index=1,
            mode="prediction_synthetic",
            synthetic_flags=synthetic_flags,
        )

        assert event.flags_emitted == 1
        assert event.error is None

        run_rows = read_jsonl(run_log_path)
        flag_rows = read_jsonl(opportunity_log_path)

        assert len(run_rows) == 1
        assert len(flag_rows) == 1
        assert flag_rows[0]["detector"] == "crossvenue_divergence"
        assert ranked_snapshot_path.exists()

        ranked_payload = json.loads(ranked_snapshot_path.read_text(encoding="utf-8"))
        assert ranked_payload["ranked"][0]["market_id"] == "btc-above-100k"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_run_live_cycle_uses_crossvenue_specific_ingest_settings(monkeypatch):
    calls: dict[str, dict[str, object]] = {}

    def fake_run_polymarket_current_ingestion(*, limit, max_markets, paginate):
        calls["polymarket"] = {
            "limit": limit,
            "max_markets": max_markets,
            "paginate": paginate,
        }

    def fake_run_kalshi_current_ingestion(
        *,
        limit,
        max_pages,
        max_markets,
        snapshot_ts_utc,
        persist_snapshot_copy,
    ):
        calls["kalshi"] = {
            "limit": limit,
            "max_pages": max_pages,
            "max_markets": max_markets,
            "snapshot_ts_utc": snapshot_ts_utc,
            "persist_snapshot_copy": persist_snapshot_copy,
        }
        return {
            "current_output_path": "data/processed/kalshi_markets_current.parquet",
            "snapshot_output_path": "data/processed/kalshi_markets_current_snapshots/kalshi_markets_current_20260331T000000Z.parquet",
        }

    monkeypatch.setattr(
        prediction_runtime,
        "run_polymarket_current_ingestion",
        fake_run_polymarket_current_ingestion,
    )
    monkeypatch.setattr(
        prediction_runtime,
        "run_kalshi_current_ingestion",
        fake_run_kalshi_current_ingestion,
    )
    monkeypatch.setattr(
        prediction_runtime,
        "discover_candidate_pairs",
        lambda: ([], [], {"polymarket_source": None, "kalshi_source": None}),
    )
    monkeypatch.setattr(prediction_runtime, "write_outputs", lambda *args, **kwargs: None)
    monkeypatch.setattr(prediction_runtime, "load_matched_prediction_pairs", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        prediction_runtime,
        "run_polymarket_orderbook_ingestion",
        lambda **kwargs: {"snapshot_output_path": "artifacts/outputs/nonexistent_crossvenue.parquet"},
    )
    monkeypatch.setattr(prediction_runtime, "scan_polymarket_complements", lambda **kwargs: ([], {}))
    monkeypatch.setattr(prediction_runtime, "scan_kalshi_complements", lambda **kwargs: ([], {}))
    monkeypatch.setattr(prediction_runtime, "scan_matched_crossvenue_pairs", lambda **kwargs: ([], {}))

    config = {
        "retry_attempts": 1,
        "retry_backoff_seconds": 0.0,
        "retry_backoff_multiplier": 1.0,
        "polymarket_current_page_limit": 500,
        "polymarket_current_max_markets": 2500,
        "polymarket_current_paginate": True,
        "crossvenue_polymarket_current_page_limit": 750,
        "crossvenue_polymarket_current_max_markets": 9000,
        "crossvenue_polymarket_current_paginate": False,
        "kalshi_limit": 1000,
        "kalshi_max_pages": 5,
        "kalshi_max_markets": 3000,
        "crossvenue_kalshi_limit": 1500,
        "crossvenue_kalshi_max_pages": 9,
        "crossvenue_kalshi_max_markets": 12000,
        "scanner": {},
    }

    prediction_runtime._run_live_cycle(config, "2026-03-31T00:00:00Z")

    assert calls["polymarket"] == {
        "limit": 750,
        "max_markets": 9000,
        "paginate": False,
    }
    assert calls["kalshi"] == {
        "limit": 1500,
        "max_pages": 9,
        "max_markets": 12000,
        "snapshot_ts_utc": "2026-03-31T00:00:00Z",
        "persist_snapshot_copy": True,
    }
