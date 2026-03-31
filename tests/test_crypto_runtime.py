import shutil
import uuid
from pathlib import Path

import pandas as pd

from opportunity_monitors.common import read_jsonl
from opportunity_monitors.crypto.runtime import _log_flags, run_monitor_cycle


def test_run_monitor_cycle_surfaces_empty_live_ingestion(monkeypatch):
    scratch = Path("test_tmp_local") / f"crypto_runtime_{uuid.uuid4().hex}"
    try:
        config = {
            "paths": {
                "run_log_path": str(scratch / "logs" / "crypto_runs.jsonl"),
                "book_log_path": str(scratch / "logs" / "crypto_books.jsonl"),
                "opportunity_log_path": str(scratch / "logs" / "crypto_flags.jsonl"),
            },
            "scanner": {
                "ranked_snapshot_path": str(scratch / "artifacts" / "crypto_ranked.json"),
                "stability_window": 8,
            },
        }

        monkeypatch.setattr(
            "opportunity_monitors.crypto.runtime.run_orderbook_ingestion",
            lambda **kwargs: {
                "rows": 0,
                "expected_books": 15,
                "error_count": 15,
                "current_output_path": str(scratch / "empty.parquet"),
                "snapshot_output_path": str(scratch / "snap.parquet"),
                "raw_payload_path": str(scratch / "raw.json"),
            },
        )
        monkeypatch.setattr("pandas.read_parquet", lambda *args, **kwargs: pd.DataFrame())

        event = run_monitor_cycle(
            config,
            cycle_index=1,
            mode="crypto_arb_live_once",
            spread_history={},
        )

        assert event.books_total == 0
        assert event.error is not None
        assert "returned 0 books" in event.error
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_log_flags_preserves_runtime_source():
    scratch = Path("test_tmp_local") / f"crypto_runtime_{uuid.uuid4().hex}"
    try:
        log_path = scratch / "logs" / "crypto_flags.jsonl"
        _log_flags(
            [
                {
                    "source": None,
                    "pair_id": "BTC/USDT",
                    "details": {"net_edge": 1.0},
                }
            ],
            path=log_path,
            cycle_index=7,
            source="synthetic_crypto_arb",
            snapshot_output_path="snapshots/example.parquet",
        )

        rows = read_jsonl(log_path)
        assert rows[0]["source"] == "synthetic_crypto_arb"
        assert rows[0]["snapshot_cycle_index"] == 7
        assert rows[0]["snapshot_output_path"] == "snapshots/example.parquet"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
