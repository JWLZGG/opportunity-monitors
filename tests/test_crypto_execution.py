import math

from opportunity_monitors.crypto.execution import (
    walk_asks_for_quote_notional,
    walk_bids_for_base_size,
)


def test_walk_asks_for_quote_notional_across_levels():
    asks = [
        {"price": 100.0, "size": 1.0},
        {"price": 110.0, "size": 1.0},
    ]

    result = walk_asks_for_quote_notional(asks, quote_notional=150.0)

    assert result.executable is True
    assert math.isclose(result.quote_spent, 150.0, rel_tol=1e-9)
    assert math.isclose(result.base_filled, 1.4545454545, rel_tol=1e-9)
    assert math.isclose(result.avg_price, 103.125, rel_tol=1e-9)
    assert result.levels_used == 2


def test_walk_bids_for_base_size_across_levels():
    bids = [
        {"price": 101.0, "size": 1.0},
        {"price": 100.0, "size": 2.0},
    ]

    result = walk_bids_for_base_size(bids, base_size=2.0)

    assert result.executable is True
    assert math.isclose(result.quote_proceeds, 201.0, rel_tol=1e-9)
    assert math.isclose(result.avg_price, 100.5, rel_tol=1e-9)
    assert result.levels_used == 2
