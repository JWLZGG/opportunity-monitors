import shutil
import uuid
from pathlib import Path

import pandas as pd

from opportunity_monitors.prediction.dataset import build_prediction_ingestion_dataset
from src.features.build_market_table_recent import build_market_table_recent


def _write_recent_markets(path: Path) -> None:
    df = pd.DataFrame(
        [
            {
                "market_id": "m1",
                "question": "Will Donald Trump win the election?",
                "category": None,
                "closed": True,
                "created_at": "2026-01-01T00:00:00Z",
                "end_date": "2026-01-02T00:00:00Z",
                "outcomes": '["Yes", "No"]',
                "outcome_prices": "[1.0, 0.0]",
                "volume": "5000",
                "liquidity": "1000",
                "raw_market": {"clobTokenIds": '["1", "2"]'},
            },
            {
                "market_id": "m2",
                "question": "Will Bitcoin hit 150k?",
                "category": None,
                "closed": True,
                "created_at": "2026-01-03T00:00:00Z",
                "end_date": "2026-01-04T00:00:00Z",
                "outcomes": '["Yes", "No"]',
                "outcome_prices": "[0.0, 1.0]",
                "volume": "6000",
                "liquidity": "1200",
                "raw_market": {"clobTokenIds": '["3", "4"]'},
            },
            {
                "market_id": "m3",
                "question": "Will the Lakers win the championship?",
                "category": None,
                "closed": True,
                "created_at": "2026-01-05T00:00:00Z",
                "end_date": "2026-01-06T00:00:00Z",
                "outcomes": '["Yes", "No"]',
                "outcome_prices": "[1.0, 0.0]",
                "volume": "7000",
                "liquidity": "1400",
                "raw_market": {"clobTokenIds": '["5", "6"]'},
            },
            {
                "market_id": "m4",
                "question": "Will OpenAI launch new hardware?",
                "category": None,
                "closed": True,
                "created_at": "2026-01-07T00:00:00Z",
                "end_date": "2026-01-08T00:00:00Z",
                "outcomes": '["Yes", "No"]',
                "outcome_prices": "[0.0, 1.0]",
                "volume": "8000",
                "liquidity": "1600",
                "raw_market": {"clobTokenIds": '["7", "8"]'},
            },
        ]
    )
    df.to_parquet(path, index=False)


def test_build_market_table_recent_writes_stratified_output():
    scratch_dir = Path("artifacts/test_tmp") / f"prediction_dataset_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    raw_input = scratch_dir / "polymarket_markets_recent.parquet"
    output = scratch_dir / "markets_recent.parquet"
    stratified_output = scratch_dir / "markets_recent_stratified.parquet"

    try:
        _write_recent_markets(raw_input)
        summary = build_market_table_recent(
            raw_input=raw_input,
            output=output,
            stratified_output=stratified_output,
            min_volume_threshold=1000,
            target_stratified_sample_size=4,
            random_state=7,
        )

        assert output.exists()
        assert stratified_output.exists()
        assert summary["filtered_rows"] == 4
        assert summary["stratified_rows"] == 4
        assert set(summary["stratified_category_breakdown"]) == {
            "Politics",
            "Crypto",
            "Sports",
            "Business/Tech",
        }
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


def test_build_prediction_ingestion_dataset_can_skip_ingestion():
    scratch_dir = Path("artifacts/test_tmp") / f"prediction_dataset_cli_{uuid.uuid4().hex}"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    raw_input = scratch_dir / "polymarket_markets_recent.parquet"
    output = scratch_dir / "markets_recent.parquet"
    stratified_output = scratch_dir / "markets_recent_stratified.parquet"
    summary_md = scratch_dir / "prediction_ingestion_summary.md"
    summary_json = scratch_dir / "prediction_ingestion_summary.json"

    try:
        _write_recent_markets(raw_input)

        md_path, json_path, summary = build_prediction_ingestion_dataset(
            run_ingestion=False,
            raw_input_path=raw_input,
            market_table_path=output,
            stratified_output_path=stratified_output,
            summary_md_path=summary_md,
            summary_json_path=summary_json,
        )

        assert md_path == summary_md
        assert json_path == summary_json
        assert summary.run_ingestion is False
        assert summary.filtered_rows == 4
        assert summary.stratified_rows == 4
        assert summary_md.exists()
        assert summary_json.exists()
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
