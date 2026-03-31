from opportunity_monitors.crypto.replay import (
    build_book_index,
    estimate_half_life_seconds,
    replay_flag,
)


TEST_CONFIG = {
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
        "coinbase": {"taker_fee_bps": 0.0, "slippage_buffer_bps": 0.0, "fixed_buffer": 0.0},
        "kraken": {"taker_fee_bps": 0.0, "slippage_buffer_bps": 0.0, "fixed_buffer": 0.0},
    },
}


def make_book(venue: str, ts: str, *, best_bid: float, best_ask: float) -> dict:
    return {
        "pair_id": "BTC/USDT",
        "venue": venue,
        "snapshot_ts_utc": ts,
        "received_ts_utc": ts,
        "source_ts_utc": ts,
        "bids": [{"price": best_bid, "size": 3.0}],
        "asks": [{"price": best_ask, "size": 3.0}],
    }


def test_replay_flag_can_become_false_positive():
    flag = {
        "pair_id": "BTC/USDT",
        "venue_a": "coinbase",
        "venue_b": "kraken",
        "target_size": 200.0,
        "detected_ts_utc": "2026-03-30T00:00:00+00:00",
        "details": {"net_edge": 2.0, "net_edge_bps": 100.0, "confidence_score": 0.9},
    }
    book_rows = [
        make_book("coinbase", "2026-03-30T00:00:00+00:00", best_bid=99.0, best_ask=100.0),
        make_book("kraken", "2026-03-30T00:00:00+00:00", best_bid=101.5, best_ask=102.0),
        make_book("coinbase", "2026-03-30T00:00:01.100000+00:00", best_bid=100.5, best_ask=101.0),
        make_book("kraken", "2026-03-30T00:00:01.100000+00:00", best_bid=99.5, best_ask=100.0),
    ]

    row = replay_flag(
        flag,
        book_index=build_book_index(book_rows),
        config=TEST_CONFIG,
        latency_seconds=1.0,
    )

    assert row.replay_status == "false_positive"
    assert row.replayable is True
    assert row.false_positive is True


def test_estimate_half_life_seconds():
    rows = [
        type("Row", (), {"replayable": True, "latency_seconds": 0.25, "still_positive": True})(),
        type("Row", (), {"replayable": True, "latency_seconds": 1.0, "still_positive": False})(),
        type("Row", (), {"replayable": True, "latency_seconds": 1.0, "still_positive": False})(),
    ]

    assert estimate_half_life_seconds(rows) == 1.0
