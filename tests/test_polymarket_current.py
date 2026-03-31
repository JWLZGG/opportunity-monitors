from __future__ import annotations

from src.ingest.polymarket_current import fetch_current_markets


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


def test_fetch_current_markets_paginates_and_truncates(monkeypatch):
    calls = []

    def fake_get(url, params, timeout):
        calls.append(params.copy())
        offset = int(params["offset"])
        if offset == 0:
            return _FakeResponse([{"id": "1"}, {"id": "2"}])
        if offset == 2:
            return _FakeResponse([{"id": "3"}, {"id": "4"}])
        return _FakeResponse([])

    monkeypatch.setattr("src.ingest.polymarket_current.requests.get", fake_get)

    rows = fetch_current_markets(limit=2, paginate=True, max_markets=3)

    assert [row["id"] for row in rows] == ["1", "2", "3"]
    assert calls == [
        {"limit": 2, "offset": 0, "active": "true", "closed": "false", "archived": "false"},
        {"limit": 2, "offset": 2, "active": "true", "closed": "false", "archived": "false"},
    ]
