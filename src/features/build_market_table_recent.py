from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.utils.io import read_parquet, write_parquet
from src.utils.time_utils import to_utc_timestamp

RAW_INPUT = Path("data/processed/polymarket_markets_recent.parquet")
OUTPUT = Path("data/processed/markets_recent.parquet")
STRATIFIED_OUTPUT = Path("data/processed/markets_recent_stratified.parquet")

MIN_VOLUME_THRESHOLD = 1000
TARGET_STRATIFIED_SAMPLE_SIZE = 120


def parse_json_list(value: Any) -> list[Any] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except Exception:
            return None
        return parsed if isinstance(parsed, list) else None
    return None


def classify_terminal_prices(prices: Any, eps: float = 1e-3) -> str:
    if prices is None:
        return "invalid"

    try:
        vals = [float(p) for p in prices]
    except Exception:
        return "invalid"

    if len(vals) != 2:
        return "invalid"
    if abs(vals[0] - 1.0) < eps and abs(vals[1] - 0.0) < eps:
        return "yes_won"
    if abs(vals[0] - 0.0) < eps and abs(vals[1] - 1.0) < eps:
        return "no_won"
    if vals[0] == 0.0 and vals[1] == 0.0:
        return "double_zero"
    return "ambiguous"


def infer_resolved_outcome_from_status(label_status: str) -> int | None:
    if label_status == "yes_won":
        return 1
    if label_status == "no_won":
        return 0
    return None


def infer_category_from_question(question: str) -> str:
    q = (question or "").lower()

    if any(
        word in q
        for word in (
            "trump",
            "biden",
            "election",
            "senate",
            "president",
            "congress",
            "supreme court",
            "republican",
            "democrat",
            "harris",
            "kamala",
            "rfk",
            "poll",
            "vote",
        )
    ):
        return "Politics"
    if any(
        word in q
        for word in (
            "bitcoin",
            "btc",
            "eth",
            "ethereum",
            "sol",
            "crypto",
            "airdrop",
            "defi",
            "token",
            "coinbase",
            "eigenlayer",
            "usde",
            "fdv",
            "market cap",
            "xrp",
        )
    ):
        return "Crypto"
    if any(
        word in q
        for word in (
            "nba",
            "nfl",
            "mlb",
            "soccer",
            "football",
            "tennis",
            "ufc",
            "fight",
            "olympics",
            "championship",
            "super bowl",
            "starship",
            "launches",
            "warriors",
            "lakers",
        )
    ):
        return "Sports"
    if any(
        word in q
        for word in (
            "apple",
            "google",
            "openai",
            "gpt",
            "twitter",
            "x remove",
            "tesla",
            "spacex",
            "company",
            "airbnb",
        )
    ):
        return "Business/Tech"
    if any(
        word in q
        for word in (
            "bond",
            "drake",
            "rihanna",
            "movie",
            "album",
            "celebrity",
            "logan paul",
            "james bond",
            "cosmo jarvis",
            "tom hardy",
        )
    ):
        return "Culture/Entertainment"
    if any(word in q for word in ("covid", "coronavirus", "vaccine", "cases", "health", "science")):
        return "Science/Health"
    return "Other"


def build_stratified_sample(
    df: pd.DataFrame,
    target_n: int,
    random_state: int = 42,
) -> pd.DataFrame:
    if df.empty:
        return df.copy()

    df = df[df["category_fallback"].notna()].copy()
    if df.empty:
        return df

    bucket_counts = df["category_fallback"].value_counts(dropna=False)
    per_bucket = max(1, target_n // max(1, len(bucket_counts)))

    sampled_parts: list[pd.DataFrame] = []
    used_market_ids: set[str] = set()

    for bucket in bucket_counts.index:
        bucket_df = df[df["category_fallback"] == bucket].copy()
        take_n = min(len(bucket_df), per_bucket)
        if take_n <= 0:
            continue
        part = bucket_df.sample(n=take_n, random_state=random_state)
        sampled_parts.append(part)
        used_market_ids.update(part["market_id"].astype(str).tolist())

    sampled = pd.concat(sampled_parts, ignore_index=True) if sampled_parts else df.head(0).copy()

    if len(sampled) < target_n:
        remaining = df[~df["market_id"].astype(str).isin(used_market_ids)].copy()
        needed = target_n - len(sampled)
        if not remaining.empty and needed > 0:
            top_up = remaining.sample(n=min(len(remaining), needed), random_state=random_state)
            sampled = pd.concat([sampled, top_up], ignore_index=True)

    return sampled.reset_index(drop=True)


def build_market_table_recent(
    *,
    raw_input: Path = RAW_INPUT,
    output: Path = OUTPUT,
    stratified_output: Path = STRATIFIED_OUTPUT,
    min_volume_threshold: int = MIN_VOLUME_THRESHOLD,
    target_stratified_sample_size: int = TARGET_STRATIFIED_SAMPLE_SIZE,
    random_state: int = 42,
) -> dict[str, Any]:
    df = read_parquet(raw_input).copy()
    raw_rows = int(len(df))

    df = df[df["closed"] == True].copy()
    closed_rows = int(len(df))

    df["platform"] = "polymarket"
    df["open_ts"] = df["created_at"].apply(to_utc_timestamp)
    df["close_ts"] = df["end_date"].apply(to_utc_timestamp)
    df["parsed_outcomes"] = df["outcomes"].apply(parse_json_list)
    df["parsed_outcome_prices"] = df["outcome_prices"].apply(parse_json_list)
    df["parsed_token_ids"] = df["raw_market"].apply(
        lambda m: parse_json_list(m.get("clobTokenIds")) if isinstance(m, dict) else None
    )
    df["label_status"] = df["parsed_outcome_prices"].apply(classify_terminal_prices)
    df["resolved_outcome"] = df["label_status"].apply(infer_resolved_outcome_from_status)
    df["duration_hours"] = (df["close_ts"] - df["open_ts"]).dt.total_seconds() / 3600.0
    df["volume_num"] = pd.to_numeric(df["volume"], errors="coerce")
    df["liquidity_num"] = pd.to_numeric(df["liquidity"], errors="coerce")

    df = df[
        df["open_ts"].notna()
        & df["close_ts"].notna()
        & (df["close_ts"] > df["open_ts"])
    ].copy()
    timestamp_sane_rows = int(len(df))

    df = df[df["resolved_outcome"].notna()].copy()
    resolved_rows = int(len(df))

    df = df[df["volume_num"].fillna(0) >= min_volume_threshold].copy()
    filtered_rows = int(len(df))

    df["category_fallback"] = df["question"].apply(infer_category_from_question)

    keep_cols = [
        "market_id",
        "platform",
        "question",
        "category",
        "category_fallback",
        "open_ts",
        "close_ts",
        "duration_hours",
        "parsed_outcomes",
        "parsed_outcome_prices",
        "parsed_token_ids",
        "label_status",
        "resolved_outcome",
        "volume",
        "liquidity",
        "volume_num",
        "liquidity_num",
    ]

    market_df = df[keep_cols].copy()
    stratified_df = build_stratified_sample(
        market_df,
        target_n=target_stratified_sample_size,
        random_state=random_state,
    )

    write_parquet(market_df, output)
    write_parquet(stratified_df, stratified_output)

    return {
        "raw_input_path": str(raw_input),
        "market_table_path": str(output),
        "stratified_output_path": str(stratified_output),
        "raw_rows": raw_rows,
        "closed_rows": closed_rows,
        "timestamp_sane_rows": timestamp_sane_rows,
        "resolved_rows": resolved_rows,
        "filtered_rows": filtered_rows,
        "stratified_rows": int(len(stratified_df)),
        "min_volume_threshold": int(min_volume_threshold),
        "target_stratified_sample_size": int(target_stratified_sample_size),
        "category_breakdown": {
            str(key): int(value)
            for key, value in market_df["category_fallback"].value_counts(dropna=False).to_dict().items()
        },
        "stratified_category_breakdown": {
            str(key): int(value)
            for key, value in stratified_df["category_fallback"].value_counts(dropna=False).to_dict().items()
        },
    }


if __name__ == "__main__":
    summary = build_market_table_recent()
    print(f"[OK] Saved cleaned recent market table to {summary['market_table_path']}")
    print(f"[OK] Saved stratified sample to {summary['stratified_output_path']}")
    print(f"[INFO] Filtered rows: {summary['filtered_rows']}")
    print(f"[INFO] Stratified rows: {summary['stratified_rows']}")
