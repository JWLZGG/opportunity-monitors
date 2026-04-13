from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pandas as pd

from src.ingest.polymarket_orderbook import run_polymarket_orderbook_ingestion


def test_run_polymarket_orderbook_ingestion_filters_to_market_ids(monkeypatch):
    markets_df = pd.DataFrame(
        [
            {
                "market_id": "m1",
                "question": "Q1",
                "raw_market": {"clobTokenIds": ["yes-1", "no-1"]},
            },
            {
                "market_id": "m2",
                "question": "Q2",
                "raw_market": {"clobTokenIds": ["yes-2", "no-2"]},
            },
        ]
    )

    written = {}
    token_calls: list[str] = []

    def fake_read_parquet(path):
        return markets_df.copy()

    def fake_fetch_orderbook(token_id):
        token_calls.append(token_id)
        return {
            "bids": [{"price": 0.4, "size": 10}],
            "asks": [{"price": 0.6, "size": 10}],
        }

    monkeypatch.setattr("src.ingest.polymarket_orderbook.pd.read_parquet", fake_read_parquet)
    monkeypatch.setattr("src.ingest.polymarket_orderbook.fetch_orderbook", fake_fetch_orderbook)
    monkeypatch.setattr("src.ingest.polymarket_orderbook.ensure_dir", lambda path: None)
    monkeypatch.setattr("src.ingest.polymarket_orderbook.write_json", lambda data, path: None)
    monkeypatch.setattr(
        "src.ingest.polymarket_orderbook.write_parquet",
        lambda df, path: written.setdefault("rows", len(df)),
    )

    result = run_polymarket_orderbook_ingestion(
        limit_markets=None,
        market_ids=["m2"],
        persist_snapshot_copy=False,
    )

    assert token_calls == ["yes-2", "no-2"]
    assert written["rows"] == 2
    assert result["current_output_path"].endswith("polymarket_orderbooks_current.parquet")


def test_run_polymarket_orderbook_ingestion_uses_snapshot_label(monkeypatch):
    scratch = Path("test_tmp_local") / f"polymarket_orderbook_{uuid.uuid4().hex}"
    try:
        markets_df = pd.DataFrame(
            [
                {
                    "market_id": "m1",
                    "question": "Q1",
                    "raw_market": {"clobTokenIds": ["yes-1", "no-1"]},
                }
            ]
        )

        monkeypatch.setattr("src.ingest.polymarket_orderbook.pd.read_parquet", lambda path: markets_df.copy())
        monkeypatch.setattr(
            "src.ingest.polymarket_orderbook.fetch_orderbook",
            lambda token_id: {"bids": [{"price": 0.4, "size": 10}], "asks": [{"price": 0.6, "size": 10}]},
        )
        monkeypatch.setattr("src.ingest.polymarket_orderbook.RAW_DIR", scratch / "raw")
        monkeypatch.setattr("src.ingest.polymarket_orderbook.PROCESSED_PATH", scratch / "current.parquet")
        monkeypatch.setattr("src.ingest.polymarket_orderbook.SNAPSHOT_DIR", scratch / "snapshots")

        result = run_polymarket_orderbook_ingestion(
            limit_markets=None,
            snapshot_ts_utc="2026-04-10T00:00:00Z",
            snapshot_label="basket",
            persist_snapshot_copy=True,
        )

        assert result["snapshot_output_path"].endswith("polymarket_orderbooks_20260410T000000Z_basket.parquet")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
