import ccxt

from opportunity_monitors.crypto.ingest import (
    _fetch_ccxt_orderbook,
    _resolve_ccxt_symbol,
    build_snapshot_rows,
)


class _FakeExchange:
    def __init__(self):
        self.id = "fake"
        self.has = {"fetchL2OrderBook": False}
        self.markets = {}
        self.markets_by_id = {}

    def iso8601(self, value):
        return f"iso-{value}"


def test_resolve_ccxt_symbol_uses_market_id_mapping():
    exchange = _FakeExchange()
    exchange.markets = {"BTC/USDT": {"symbol": "BTC/USDT"}}
    exchange.markets_by_id = {"BTCUSDT": {"symbol": "BTC/USDT"}}

    assert _resolve_ccxt_symbol(exchange, "BTCUSDT") == "BTC/USDT"


def test_resolve_ccxt_symbol_normalizes_xbt_pairs():
    exchange = _FakeExchange()
    exchange.markets = {"BTC/USDT": {"symbol": "BTC/USDT"}}

    assert _resolve_ccxt_symbol(exchange, "XBT/USDT") == "BTC/USDT"


def test_fetch_ccxt_orderbook_retries_on_rate_limit(monkeypatch):
    calls = {"count": 0}

    class _RateLimitedExchange(_FakeExchange):
        def fetch_order_book(self, symbol, depth_levels):
            calls["count"] += 1
            if calls["count"] == 1:
                raise ccxt.RateLimitExceeded("slow down")
            return {
                "bids": [[100.0, 1.0]],
                "asks": [[101.0, 1.0]],
                "timestamp": 1,
            }

    monkeypatch.setattr("opportunity_monitors.crypto.ingest.time.sleep", lambda _: None)

    payload = _fetch_ccxt_orderbook(
        _RateLimitedExchange(),
        symbol="BTC/USDT",
        depth_levels=20,
        retries=2,
        backoff_seconds=1.0,
        backoff_multiplier=2.0,
    )

    assert payload["bids"][0][0] == 100.0
    assert calls["count"] == 2


def test_build_snapshot_rows_uses_ccxt_exchange_clients(monkeypatch):
    config = {
        "book_depth_levels": 20,
        "request_timeout_seconds": 10,
        "retry_attempts": 3,
        "retry_backoff_seconds": 1.0,
        "retry_backoff_multiplier": 2.0,
        "venues": {
            "coinbase": {"api_type": "coinbase", "ccxt_id": "coinbaseexchange"},
            "kraken": {"api_type": "kraken", "ccxt_id": "kraken"},
        },
        "pairs": [
            {
                "pair_id": "BTC/USDT",
                "base": "BTC",
                "quote": "USDT",
                "symbols": {"coinbase": "BTC-USDT", "kraken": "XBT/USDT"},
            }
        ],
    }

    seen_symbols = []

    def fake_fetch_exchange_orderbook(**kwargs):
        seen_symbols.append((kwargs["venue_name"], kwargs["exchange_symbol"]))
        return (
            {"bids": [[100.0, 1.0]], "asks": [[101.0, 1.0]], "timestamp": 1},
            [{"price": 100.0, "size": 1.0}],
            [{"price": 101.0, "size": 1.0}],
            "2026-03-30T00:00:00+00:00",
            "123",
        )

    monkeypatch.setattr(
        "opportunity_monitors.crypto.ingest.fetch_exchange_orderbook",
        fake_fetch_exchange_orderbook,
    )

    rows, raw_payloads = build_snapshot_rows(
        config,
        snapshot_ts_utc="2026-03-30T00:00:00+00:00",
        exchange_clients={"coinbase": _FakeExchange(), "kraken": _FakeExchange()},
    )

    assert len(rows) == 2
    assert len(raw_payloads) == 2
    assert seen_symbols == [("coinbase", "BTC-USDT"), ("kraken", "XBT/USDT")]
    assert rows[0]["pair_id"] == "BTC/USDT"
