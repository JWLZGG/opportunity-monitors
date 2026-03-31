from src.ingest.kalshi_current import fetch_current_markets, filter_candidate_markets


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_fetch_current_markets_excludes_multivariate(monkeypatch):
    calls = []

    def fake_get(url, params, timeout):
        calls.append(params.copy())
        return _FakeResponse({"markets": [], "cursor": None})

    monkeypatch.setattr("src.ingest.kalshi_current.requests.get", fake_get)

    markets = fetch_current_markets(limit=10, max_pages=1, max_markets=10)

    assert markets == []
    assert calls[0]["mve_filter"] == "exclude"
    assert calls[0]["status"] == "open"


def test_filter_candidate_markets_removes_combo_rows():
    import pandas as pd

    df = pd.DataFrame(
        [
            {
                "ticker": "KXMVECROSSCATEGORY-ABC",
                "question": "yes Team A,yes Team B",
                "yes_ask": 0.5,
                "yes_bid": 0.4,
                "no_ask": 0.6,
                "no_bid": 0.5,
            },
            {
                "ticker": "KXBTC-20260331-100K",
                "question": "Will Bitcoin be above $100,000 on Mar 31, 2026?",
                "yes_ask": 0.5,
                "yes_bid": 0.4,
                "no_ask": 0.6,
                "no_bid": 0.5,
            },
        ]
    )

    filtered = filter_candidate_markets(df)

    assert len(filtered) == 1
    assert filtered.iloc[0]["ticker"] == "KXBTC-20260331-100K"
