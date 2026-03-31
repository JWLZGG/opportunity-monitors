from __future__ import annotations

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
