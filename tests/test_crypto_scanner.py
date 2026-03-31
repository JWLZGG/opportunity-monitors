from opportunity_monitors.crypto.scanner import evaluate_opportunity, scan_snapshot_rows


TEST_CONFIG = {
    "trade_sizes_usd": [200.0],
    "scanner": {
        "min_edge_bps": 5.0,
        "min_confidence_score": 0.0,
        "max_data_age_seconds": 10.0,
        "depth_full_multiple": 2.0,
        "spread_stability_scale_bps": 5.0,
        "confidence_weights": {
            "freshness": 0.4,
            "depth_adequacy": 0.35,
            "spread_stability": 0.25,
        },
    },
    "venues": {
        "coinbase": {
            "taker_fee_bps": 0.0,
            "slippage_buffer_bps": 0.0,
            "fixed_buffer": 0.0,
        },
        "kraken": {
            "taker_fee_bps": 0.0,
            "slippage_buffer_bps": 0.0,
            "fixed_buffer": 0.0,
        },
    },
}


def make_book(venue: str, *, best_bid: float, best_ask: float) -> dict:
    return {
        "pair_id": "BTC/USDT",
        "venue": venue,
        "exchange_symbol": "BTC-USDT",
        "snapshot_ts_utc": "2026-03-30T00:00:00+00:00",
        "received_ts_utc": "2026-03-30T00:00:00+00:00",
        "source_ts_utc": "2026-03-30T00:00:00+00:00",
        "bids": [
            {"price": best_bid, "size": 3.0},
            {"price": best_bid - 1.0, "size": 3.0},
        ],
        "asks": [
            {"price": best_ask, "size": 3.0},
            {"price": best_ask + 1.0, "size": 3.0},
        ],
    }


def test_evaluate_opportunity_positive_edge():
    evaluation = evaluate_opportunity(
        pair_id="BTC/USDT",
        buy_book=make_book("coinbase", best_bid=99.0, best_ask=100.0),
        sell_book=make_book("kraken", best_bid=101.5, best_ask=102.0),
        trade_size=200.0,
        config=TEST_CONFIG,
        detected_ts_utc="2026-03-30T00:00:00+00:00",
        spread_history={("BTC/USDT", "coinbase"): [4.0, 4.2], ("BTC/USDT", "kraken"): [4.1, 4.3]},
    )

    assert evaluation["executable"] is True
    assert evaluation["net_edge"] > 0
    assert evaluation["net_edge_bps"] > 0
    assert 0.0 <= evaluation["confidence_score"] <= 1.0


def test_scan_snapshot_rows_emits_flag():
    rows = [
        make_book("coinbase", best_bid=99.0, best_ask=100.0),
        make_book("kraken", best_bid=101.5, best_ask=102.0),
    ]

    flags, stats = scan_snapshot_rows(
        rows,
        config=TEST_CONFIG,
        detected_ts_utc="2026-03-30T00:00:00+00:00",
        spread_history={("BTC/USDT", "coinbase"): [4.0, 4.2], ("BTC/USDT", "kraken"): [4.1, 4.3]},
    )

    assert stats["pairs_total"] == 1
    assert stats["flags_emitted"] >= 1
    assert flags[0]["flag_type"] == "crypto_cross_exchange_arb"
