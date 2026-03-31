import shutil
import uuid
from pathlib import Path

import pandas as pd
import yaml

from src.utils.discover_matched_prediction_pairs import discover_candidate_pairs, write_outputs
from src.utils.matched_markets import load_matched_prediction_pairs


def test_discover_candidate_pairs_matches_broader_wording():
    scratch_dir = Path("artifacts/test_tmp") / f"discover_pairs_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    poly_path = scratch_dir / "polymarket.parquet"
    kalshi_path = scratch_dir / "kalshi.parquet"

    try:
        pd.DataFrame(
            [
                {
                    "market_id": "PM1",
                    "question": "Will Donald Trump win the 2028 presidential election?",
                }
            ]
        ).to_parquet(poly_path, index=False)
        pd.DataFrame(
            [
                {
                    "ticker": "KAL1",
                    "question": "Donald Trump 2028 presidential election winner",
                    "subtitle": "",
                    "volume": 10,
                    "open_interest": 5,
                }
            ]
        ).to_parquet(kalshi_path, index=False)

        high_confidence, manual_review, source_info = discover_candidate_pairs(
            polymarket_paths=(poly_path,),
            kalshi_paths=(kalshi_path,),
        )

        assert source_info["polymarket_source"] == str(poly_path)
        assert source_info["kalshi_source"] == str(kalshi_path)
        assert len(high_confidence) == 1
        assert high_confidence[0].polymarket_market_id == "PM1"
        assert high_confidence[0].kalshi_ticker == "KAL1"
        assert manual_review == []
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_discover_candidate_pairs_keeps_kalshi_rows_with_blank_liquidity_fields():
    scratch_dir = Path("artifacts/test_tmp") / f"discover_pairs_blank_liq_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    poly_path = scratch_dir / "polymarket.parquet"
    kalshi_path = scratch_dir / "kalshi.parquet"

    try:
        pd.DataFrame(
            [
                {
                    "market_id": "PM1",
                    "question": "Will Donald Trump win the 2028 presidential election?",
                }
            ]
        ).to_parquet(poly_path, index=False)
        pd.DataFrame(
            [
                {
                    "ticker": "KAL1",
                    "question": "Donald Trump 2028 presidential election winner",
                    "subtitle": "",
                    "volume": None,
                    "open_interest": None,
                }
            ]
        ).to_parquet(kalshi_path, index=False)

        high_confidence, manual_review, _ = discover_candidate_pairs(
            polymarket_paths=(poly_path,),
            kalshi_paths=(kalshi_path,),
        )

        assert len(high_confidence) == 1
        assert manual_review == []
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_discover_candidate_pairs_rejects_player_prop_vs_season_future():
    scratch_dir = Path("artifacts/test_tmp") / f"discover_pairs_shape_reject_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    poly_path = scratch_dir / "polymarket.parquet"
    kalshi_path = scratch_dir / "kalshi.parquet"

    try:
        pd.DataFrame(
            [
                {
                    "market_id": "PM1",
                    "question": "Will Shai Gilgeous-Alexander lead the NBA in assists during the 2025-26 NBA season?",
                }
            ]
        ).to_parquet(poly_path, index=False)
        pd.DataFrame(
            [
                {
                    "ticker": "KAL1",
                    "question": "Shai Gilgeous-Alexander: 8+ assists",
                    "subtitle": "",
                    "volume": None,
                    "open_interest": None,
                }
            ]
        ).to_parquet(kalshi_path, index=False)

        high_confidence, manual_review, _ = discover_candidate_pairs(
            polymarket_paths=(poly_path,),
            kalshi_paths=(kalshi_path,),
        )

        assert high_confidence == []
        assert manual_review == []
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_discover_candidate_pairs_rejects_quoted_phrase_vs_noun_overlap():
    scratch_dir = Path("artifacts/test_tmp") / f"discover_pairs_quote_reject_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    poly_path = scratch_dir / "polymarket.parquet"
    kalshi_path = scratch_dir / "kalshi.parquet"

    try:
        pd.DataFrame(
            [
                {
                    "market_id": "PM1",
                    "question": "Will Donald Trump win the Nobel Peace Prize in 2026?",
                }
            ]
        ).to_parquet(poly_path, index=False)
        pd.DataFrame(
            [
                {
                    "ticker": "KAL1",
                    "question": 'Will Trump say "Nobel" before Apr 6, 2026?',
                    "subtitle": "",
                    "volume": None,
                    "open_interest": None,
                }
            ]
        ).to_parquet(kalshi_path, index=False)

        high_confidence, manual_review, _ = discover_candidate_pairs(
            polymarket_paths=(poly_path,),
            kalshi_paths=(kalshi_path,),
        )

        assert high_confidence == []
        assert manual_review == []
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_write_outputs_preserves_seed_pairs():
    scratch_dir = Path("artifacts/test_tmp") / f"seed_pairs_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    config_path = scratch_dir / "matched.yaml"
    report_path = scratch_dir / "matched.md"

    try:
        config_path.write_text(
            yaml.safe_dump(
                {
                    "seed_pairs": [
                        {
                            "pair_id": "seeded_pair",
                            "label": "Seeded pair",
                            "polymarket": {"market_id": "PM-SEED", "side": "yes"},
                            "kalshi": {"ticker": "KAL-SEED", "side": "yes"},
                        }
                    ],
                    "pairs": [],
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        write_outputs(
            high_confidence=[],
            manual_review=[],
            source_info={"polymarket_source": None, "kalshi_source": None},
            output_config_path=config_path,
            output_report_path=report_path,
        )

        pairs = load_matched_prediction_pairs(config_path)
        assert len(pairs) == 1
        assert pairs[0]["pair_id"] == "seeded_pair"
        assert "Seeded pairs preserved: 1" in report_path.read_text(encoding="utf-8")
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
