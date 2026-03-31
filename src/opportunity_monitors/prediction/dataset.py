from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from opportunity_monitors.common import ensure_dir, write_json
from src.features.build_market_table_recent import (
    OUTPUT as MARKET_TABLE_OUTPUT,
    RAW_INPUT as RAW_INPUT_PATH,
    STRATIFIED_OUTPUT,
    build_market_table_recent,
)
from src.ingest.polymarket import run_polymarket_ingestion

RAW_JSON_NAME = "resolved_markets_recent.json"
SUMMARY_JSON_PATH = Path("artifacts/outputs/prediction_ingestion_summary.json")
SUMMARY_MD_PATH = Path("reports/prediction_ingestion_summary.md")


@dataclass
class PredictionDatasetBuildSummary:
    raw_input_path: str
    raw_json_name: str
    market_table_path: str
    stratified_output_path: str
    run_ingestion: bool
    ingest_limit: int
    ingest_offset: int
    raw_rows: int
    closed_rows: int
    timestamp_sane_rows: int
    resolved_rows: int
    filtered_rows: int
    stratified_rows: int
    min_volume_threshold: int
    target_stratified_sample_size: int
    category_breakdown: dict[str, int]
    stratified_category_breakdown: dict[str, int]


def _write_summary_outputs(
    summary: PredictionDatasetBuildSummary,
    *,
    summary_md_path: Path,
    summary_json_path: Path,
) -> tuple[Path, Path]:
    ensure_dir(summary_json_path.parent)
    ensure_dir(summary_md_path.parent)
    write_json(summary_json_path, asdict(summary))

    lines = [
        "# Prediction Ingestion Summary",
        "",
        f"- Raw input parquet: `{summary.raw_input_path}`",
        f"- Cleaned market table: `{summary.market_table_path}`",
        f"- Stratified output: `{summary.stratified_output_path}`",
        f"- Ingestion run this command: {summary.run_ingestion}",
        f"- Ingestion limit: {summary.ingest_limit}",
        f"- Ingestion offset: {summary.ingest_offset}",
        f"- Raw rows: {summary.raw_rows}",
        f"- Closed rows: {summary.closed_rows}",
        f"- Timestamp-sane rows: {summary.timestamp_sane_rows}",
        f"- Resolved rows: {summary.resolved_rows}",
        f"- Volume-filtered rows: {summary.filtered_rows}",
        f"- Stratified rows: {summary.stratified_rows}",
        "",
        "## Stratified Category Breakdown",
        "",
    ]
    if not summary.stratified_category_breakdown:
        lines.append("No stratified rows were produced.")
    else:
        lines.extend(
            [
                "| Category | Rows |",
                "|---|---:|",
            ]
        )
        for category, count in sorted(summary.stratified_category_breakdown.items()):
            lines.append(f"| {category} | {count} |")

    summary_md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary_md_path, summary_json_path


def build_prediction_ingestion_dataset(
    *,
    limit: int = 20000,
    offset: int = 10000,
    run_ingestion: bool = True,
    raw_input_path: Path = RAW_INPUT_PATH,
    raw_json_name: str = RAW_JSON_NAME,
    market_table_path: Path = MARKET_TABLE_OUTPUT,
    stratified_output_path: Path = STRATIFIED_OUTPUT,
    summary_md_path: Path = SUMMARY_MD_PATH,
    summary_json_path: Path = SUMMARY_JSON_PATH,
) -> tuple[Path, Path, PredictionDatasetBuildSummary]:
    if run_ingestion:
        run_polymarket_ingestion(
            limit=limit,
            offset=offset,
            output_name=raw_input_path.name,
            raw_name=raw_json_name,
        )
    elif not raw_input_path.exists():
        raise FileNotFoundError(
            f"Missing recent-market parquet for --skip-ingestion: {raw_input_path}. "
            "Run without --skip-ingestion first."
        )

    table_summary: dict[str, Any] = build_market_table_recent(
        raw_input=raw_input_path,
        output=market_table_path,
        stratified_output=stratified_output_path,
    )

    summary = PredictionDatasetBuildSummary(
        raw_input_path=str(raw_input_path),
        raw_json_name=raw_json_name,
        market_table_path=str(market_table_path),
        stratified_output_path=str(stratified_output_path),
        run_ingestion=bool(run_ingestion),
        ingest_limit=int(limit),
        ingest_offset=int(offset),
        raw_rows=int(table_summary["raw_rows"]),
        closed_rows=int(table_summary["closed_rows"]),
        timestamp_sane_rows=int(table_summary["timestamp_sane_rows"]),
        resolved_rows=int(table_summary["resolved_rows"]),
        filtered_rows=int(table_summary["filtered_rows"]),
        stratified_rows=int(table_summary["stratified_rows"]),
        min_volume_threshold=int(table_summary["min_volume_threshold"]),
        target_stratified_sample_size=int(table_summary["target_stratified_sample_size"]),
        category_breakdown=dict(table_summary["category_breakdown"]),
        stratified_category_breakdown=dict(table_summary["stratified_category_breakdown"]),
    )

    md_path, json_path = _write_summary_outputs(
        summary,
        summary_md_path=summary_md_path,
        summary_json_path=summary_json_path,
    )
    return md_path, json_path, summary
