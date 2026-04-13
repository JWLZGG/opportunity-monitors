from pathlib import Path

import pandas as pd

from src.detect.polymarket_live_basket import (
    discover_basket_families,
    scan_polymarket_basket_constraints,
)
from src.config.scanner_fee_config import get_default_fee_config


def test_discover_basket_families_filters_matching_questions(monkeypatch):
    markets_df = pd.DataFrame(
        [
            {
                "market_id": "m1",
                "question": "Will Alice win the 2028 Democratic presidential nomination?",
                "liquidity": 100.0,
            },
            {
                "market_id": "m2",
                "question": "Will Bob win the 2028 Democratic presidential nomination?",
                "liquidity": 200.0,
            },
            {
                "market_id": "m3",
                "question": "Will Carol win the 2028 Republican presidential nomination?",
                "liquidity": 300.0,
            },
        ]
    )

    monkeypatch.setattr(
        "src.detect.polymarket_live_basket._load_current_markets",
        lambda path=Path("unused"): markets_df.copy(),
    )

    families = discover_basket_families(
        [
            {
                "family_id": "dem_nom_2028",
                "label": "Dem Nomination",
                "question_regex": r"^Will .+ win the 2028 Democratic presidential nomination\?$",
            }
        ]
    )

    assert len(families) == 1
    assert families[0]["family_id"] == "dem_nom_2028"
    assert [market["market_id"] for market in families[0]["markets"]] == ["m2", "m1"]


def test_scan_polymarket_basket_constraints_emits_flag(monkeypatch):
    orderbooks_df = pd.DataFrame(
        [
            {
                "market_id": "m1",
                "question": "Will Alice win the 2028 Democratic presidential nomination?",
                "token_side": "yes",
                "asks": [{"price": 0.45, "size": 10.0}],
            },
            {
                "market_id": "m1",
                "question": "Will Alice win the 2028 Democratic presidential nomination?",
                "token_side": "no",
                "asks": [{"price": 0.6, "size": 10.0}],
            },
            {
                "market_id": "m2",
                "question": "Will Bob win the 2028 Democratic presidential nomination?",
                "token_side": "yes",
                "asks": [{"price": 0.45, "size": 10.0}],
            },
            {
                "market_id": "m2",
                "question": "Will Bob win the 2028 Democratic presidential nomination?",
                "token_side": "no",
                "asks": [{"price": 0.6, "size": 10.0}],
            },
        ]
    )

    monkeypatch.setattr(
        "src.detect.polymarket_live_basket.load_polymarket_orderbooks",
        lambda path: orderbooks_df.copy(),
    )

    flags, stats = scan_polymarket_basket_constraints(
        orderbooks_path=Path("unused.parquet"),
        families=[
            {
                "family_id": "dem_nom_2028",
                "label": "Dem Nomination",
                "markets": [
                    {"market_id": "m1", "question": "Will Alice win the 2028 Democratic presidential nomination?"},
                    {"market_id": "m2", "question": "Will Bob win the 2028 Democratic presidential nomination?"},
                ],
            }
        ],
        target_size=1.0,
        threshold_bps=0.0,
        fee_config=get_default_fee_config(),
    )

    assert stats["families_with_complete_books"] == 1
    assert stats["flags_emitted"] == 1
    assert flags[0]["flag_type"] == "basket_constraint"
    assert flags[0]["details"]["net_edge"] > 0.0
