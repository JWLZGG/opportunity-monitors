from datetime import datetime
from pathlib import Path

import pytest

import opportunity_monitors.prediction.replay as replay_module
from opportunity_monitors.prediction.replay import replay_flag


def _polymarket_complement_flag() -> dict:
    return {
        "source": "prediction_live_once",
        "flag_type": "complement_sanity",
        "market_id": "poly-market-1",
        "venue_a": "polymarket",
        "target_size": 10.0,
        "detected_ts_utc": "2026-04-10T00:00:00+00:00",
        "snapshot_output_path": "data/processed/polymarket_orderbooks_current_snapshots/orig_poly.parquet",
        "snapshot_refs": {
            "polymarket_complement_snapshot": "data/processed/polymarket_orderbooks_current_snapshots/orig_poly.parquet",
            "crossvenue_snapshot": None,
            "kalshi_snapshot": None,
        },
        "details": {
            "net_edge": 0.02,
            "net_edge_bps": 200.0,
        },
    }


def _kalshi_complement_flag() -> dict:
    return {
        "source": "prediction_live_once",
        "flag_type": "complement_sanity",
        "market_id": "KXBTC-20260410-100K",
        "venue_a": "kalshi",
        "target_size": 100.0,
        "detected_ts_utc": "2026-04-10T00:00:00+00:00",
        "snapshot_output_path": "data/processed/kalshi_markets_current_snapshots/orig_kalshi.parquet",
        "snapshot_refs": {
            "polymarket_complement_snapshot": None,
            "crossvenue_snapshot": None,
            "kalshi_snapshot": "data/processed/kalshi_markets_current_snapshots/orig_kalshi.parquet",
        },
        "details": {
            "net_edge": 0.015,
            "net_edge_bps": 150.0,
        },
    }


def _crossvenue_flag() -> dict:
    return {
        "source": "prediction_live_once",
        "flag_type": "cross_venue_divergence",
        "market_id": "btc-above-100k",
        "pair_id": "btc-above-100k",
        "pair_metadata": {
            "pair_id": "btc-above-100k",
            "polymarket": {"market_id": "poly-market-1", "side": "yes"},
            "kalshi": {"ticker": "KXBTC-20260410-100K", "side": "yes"},
        },
        "venue_a": "polymarket",
        "venue_b": "kalshi",
        "target_size": 100.0,
        "detected_ts_utc": "2026-04-10T00:00:00+00:00",
        "snapshot_output_path": "data/processed/polymarket_orderbooks_current_snapshots/orig_crossvenue.parquet",
        "snapshot_refs": {
            "polymarket_complement_snapshot": None,
            "crossvenue_snapshot": "data/processed/polymarket_orderbooks_current_snapshots/orig_crossvenue.parquet",
            "kalshi_snapshot": "data/processed/kalshi_markets_current_snapshots/orig_kalshi.parquet",
        },
        "details": {
            "net_edge": 0.02,
            "net_edge_bps": 200.0,
        },
    }


def _basket_flag() -> dict:
    return {
        "source": "prediction_live_once",
        "flag_type": "basket_constraint",
        "market_id": "dem_nom_2028",
        "pair_id": "dem_nom_2028",
        "venue_a": "polymarket",
        "venue_b": None,
        "target_size": 1.0,
        "detected_ts_utc": "2026-04-10T00:00:00+00:00",
        "snapshot_output_path": "data/processed/polymarket_orderbooks_current_snapshots/orig_basket.parquet",
        "snapshot_refs": {
            "polymarket_complement_snapshot": None,
            "crossvenue_snapshot": None,
            "kalshi_snapshot": None,
            "basket_snapshot": "data/processed/polymarket_orderbooks_current_snapshots/orig_basket.parquet",
        },
        "details": {
            "family_label": "Dem Nomination",
            "net_edge": 0.02,
            "net_edge_bps": 200.0,
        },
        "inputs": {
            "components": [
                {"market_id": "m1", "question": "Will Alice win the 2028 Democratic presidential nomination?"},
                {"market_id": "m2", "question": "Will Bob win the 2028 Democratic presidential nomination?"},
            ]
        },
    }


def test_polymarket_complement_replay_uses_later_snapshot(monkeypatch: pytest.MonkeyPatch):
    later_path = Path("later_poly.parquet")

    monkeypatch.setattr(
        replay_module,
        "_find_later_snapshot",
        lambda **kwargs: (
            later_path,
            datetime.fromisoformat("2026-04-10T00:00:01+00:00"),
        ),
    )
    monkeypatch.setattr(
        replay_module,
        "_load_paired_polymarket_books",
        lambda snapshot_path_str: {
            "poly-market-1": {
                "market_id": "poly-market-1",
                "yes_asks": [{"price": 0.49, "size": 10.0}],
                "no_asks": [{"price": 0.49, "size": 10.0}],
            }
        },
    )

    row = replay_flag(_polymarket_complement_flag(), latency_seconds=1.0)

    assert row.replay_mode == "observed_latency_replay"
    assert row.replay_status == "still_positive"
    assert row.replayable is True
    assert row.later_polymarket_snapshot_path == str(later_path)
    assert row.later_kalshi_snapshot_path is None
    assert row.replayed_buy_price == pytest.approx(0.98)
    assert row.still_positive is True


def test_kalshi_complement_replay_uses_later_snapshot(monkeypatch: pytest.MonkeyPatch):
    later_path = Path("later_kalshi.parquet")

    monkeypatch.setattr(
        replay_module,
        "_find_later_snapshot",
        lambda **kwargs: (
            later_path,
            datetime.fromisoformat("2026-04-10T00:00:01+00:00"),
        ),
    )
    monkeypatch.setattr(
        replay_module,
        "_load_kalshi_snapshot_tops",
        lambda snapshot_path_str: {
            "KXBTC-20260410-100K": {
                "market_id": "KXBTC-20260410-100K",
                "yes_asks": [{"price": 0.47, "size": 100.0}],
                "no_asks": [{"price": 0.5, "size": 100.0}],
            }
        },
    )

    row = replay_flag(_kalshi_complement_flag(), latency_seconds=1.0)

    assert row.replay_mode == "observed_latency_replay"
    assert row.replay_status == "still_positive"
    assert row.replayable is True
    assert row.later_kalshi_snapshot_path == str(later_path)
    assert row.later_polymarket_snapshot_path is None
    assert row.still_positive is True


def test_crossvenue_replay_uses_later_snapshots(monkeypatch: pytest.MonkeyPatch):
    later_poly_path = Path("later_cross_poly.parquet")
    later_kalshi_path = Path("later_cross_kalshi.parquet")

    def fake_find_later_snapshot(*, kind, **kwargs):
        if kind == "polymarket":
            return later_poly_path, datetime.fromisoformat("2026-04-10T00:00:01+00:00")
        if kind == "kalshi":
            return later_kalshi_path, datetime.fromisoformat("2026-04-10T00:00:01+00:00")
        raise AssertionError(f"unexpected kind: {kind}")

    monkeypatch.setattr(replay_module, "_find_later_snapshot", fake_find_later_snapshot)
    monkeypatch.setattr(replay_module, "_load_polymarket_crossvenue_books", lambda path: "poly_df")
    monkeypatch.setattr(replay_module, "_load_kalshi_crossvenue_books", lambda path: "kalshi_df")
    monkeypatch.setattr(
        replay_module,
        "extract_polymarket_side_books",
        lambda df, market_id, side: {
            "asks": [{"price": 0.47, "size": 100.0}],
            "bids": [{"price": 0.52, "size": 100.0}],
        },
    )
    monkeypatch.setattr(
        replay_module,
        "extract_kalshi_side_books",
        lambda df, ticker, side: {
            "asks": [{"price": 0.5, "size": 100.0}],
            "bids": [{"price": 0.54, "size": 100.0}],
        },
    )

    row = replay_flag(_crossvenue_flag(), latency_seconds=1.0)

    assert row.replay_mode == "observed_latency_replay"
    assert row.replay_status == "still_positive"
    assert row.replayable is True
    assert row.later_polymarket_snapshot_path == str(later_poly_path)
    assert row.later_kalshi_snapshot_path == str(later_kalshi_path)
    assert row.replayed_buy_price == pytest.approx(0.47)
    assert row.replayed_sell_price == pytest.approx(0.54)
    assert row.still_positive is True


def test_basket_replay_uses_later_snapshot(monkeypatch: pytest.MonkeyPatch):
    later_path = Path("later_basket.parquet")

    monkeypatch.setattr(
        replay_module,
        "_find_later_snapshot",
        lambda **kwargs: (
            later_path,
            datetime.fromisoformat("2026-04-10T00:00:01+00:00"),
        ),
    )
    monkeypatch.setattr(
        replay_module,
        "_load_paired_polymarket_books",
        lambda snapshot_path_str: {
            "m1": {"market_id": "m1", "yes_asks": [{"price": 0.45, "size": 5.0}], "no_asks": []},
            "m2": {"market_id": "m2", "yes_asks": [{"price": 0.45, "size": 5.0}], "no_asks": []},
        },
    )

    row = replay_flag(_basket_flag(), latency_seconds=1.0)

    assert row.replay_mode == "observed_latency_replay"
    assert row.replay_status == "still_positive"
    assert row.replayable is True
    assert row.later_polymarket_snapshot_path == str(later_path)
    assert row.replayed_buy_price == pytest.approx(0.9)
    assert row.still_positive is True
