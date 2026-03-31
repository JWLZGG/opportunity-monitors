from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from src.backtest.replay_pred import replay_flags
from src.detect.logging_runner import build_synthetic_flags
from src.detect.opportunity_ranking import rank_flags


POLY_COMPLEMENT_RUNS_PATH = Path("logs/polymarket_complement_runs.jsonl")
POLY_COMPLEMENT_FLAGS_PATH = Path("logs/polymarket_complement_flags.jsonl")
GENERIC_FLAGS_PATH = Path("logs/prediction_scanner_flags.jsonl")
GENERIC_RUNS_PATH = Path("logs/prediction_scanner_runs.jsonl")
MATCHED_CONFIG_PATH = Path("configs/matched_prediction_markets.yaml")
SCANNER_CONFIG_PATH = Path("configs/prediction_scanner.yaml")
STABILITY_SUMMARY_PATH = Path("reports/12h_stability_run_summary.md")
REAL_FLAG_STATUS_PATH = Path("reports/real_flag_generation_status.md")
MATCHED_PAIR_REPORT_PATH = Path("reports/matched_pair_candidates.md")
REPLAY_SUMMARY_PATH = Path("reports/replay_pred_summary.md")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _read_markdown(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def load_scanner_config(path: Path = SCANNER_CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_complement_runs(path: Path = POLY_COMPLEMENT_RUNS_PATH) -> pd.DataFrame:
    df = pd.DataFrame(_read_jsonl(path))
    if df.empty:
        return df

    for col in ("cycle_start_utc", "cycle_end_utc", "ts_utc"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], utc=True, errors="coerce")

    if "duration_seconds" in df.columns:
        df["duration_seconds"] = pd.to_numeric(df["duration_seconds"], errors="coerce")
    if "flags_emitted" in df.columns:
        df["flags_emitted"] = pd.to_numeric(df["flags_emitted"], errors="coerce").fillna(0)

    return df.sort_values("cycle_start_utc").reset_index(drop=True)


def summarize_complement_runs(df: pd.DataFrame | None = None) -> dict[str, Any]:
    if df is None:
        df = load_complement_runs()
    if df.empty:
        return {
            "cycles": 0,
            "successful_cycles": 0,
            "failed_cycles": 0,
            "total_flags": 0,
            "wall_hours": 0.0,
            "mean_duration_seconds": None,
        }

    start_ts = df["cycle_start_utc"].min()
    end_ts = df["cycle_end_utc"].max()
    wall_hours = 0.0
    if pd.notna(start_ts) and pd.notna(end_ts):
        wall_hours = (end_ts - start_ts).total_seconds() / 3600.0

    error_series = df["error"] if "error" in df.columns else pd.Series([None] * len(df))
    failed_cycles = int(error_series.fillna("").astype(str).str.len().gt(0).sum())
    successful_cycles = int(len(df) - failed_cycles)

    return {
        "cycles": int(len(df)),
        "successful_cycles": successful_cycles,
        "failed_cycles": failed_cycles,
        "total_flags": int(df.get("flags_emitted", pd.Series(dtype=float)).fillna(0).sum()),
        "wall_hours": round(wall_hours, 3),
        "mean_duration_seconds": round(float(df["duration_seconds"].dropna().mean()), 3)
        if "duration_seconds" in df.columns and not df["duration_seconds"].dropna().empty
        else None,
    }


def complement_timeline(df: pd.DataFrame | None = None) -> pd.DataFrame:
    if df is None:
        df = load_complement_runs()
    if df.empty:
        return pd.DataFrame(columns=["cycle_start_utc", "duration_seconds", "flags_emitted", "cumulative_cycles"])

    out = df.copy()
    out["cumulative_cycles"] = range(1, len(out) + 1)
    out["cumulative_flags"] = out["flags_emitted"].cumsum() if "flags_emitted" in out.columns else 0
    return out


def load_flag_logs() -> pd.DataFrame:
    rows = _read_jsonl(POLY_COMPLEMENT_FLAGS_PATH) + _read_jsonl(GENERIC_FLAGS_PATH)
    df = pd.DataFrame(rows)
    if df.empty:
        return df

    for col in ("detected_ts_utc", "timestamp"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], utc=True, errors="coerce")
    if "target_size" in df.columns:
        df["target_size"] = pd.to_numeric(df["target_size"], errors="coerce")
    return df


def summarize_flag_logs(df: pd.DataFrame | None = None) -> pd.DataFrame:
    if df is None:
        df = load_flag_logs()
    if df.empty:
        return pd.DataFrame(columns=["source", "flag_type", "rows"])

    out = (
        df.groupby(["source", "flag_type"], dropna=False)
        .size()
        .reset_index(name="rows")
        .sort_values(["rows", "source", "flag_type"], ascending=[False, True, True])
        .reset_index(drop=True)
    )
    return out


def synthetic_flag_table() -> pd.DataFrame:
    flags = rank_flags(build_synthetic_flags())
    rows: list[dict[str, Any]] = []
    for idx, flag in enumerate(flags, start=1):
        details = flag.get("details", {})
        rows.append(
            {
                "rank": idx,
                "flag_type": flag.get("flag_type"),
                "market_id": flag.get("market_id"),
                "venue_a": flag.get("venue_a"),
                "venue_b": flag.get("venue_b"),
                "target_size": flag.get("target_size"),
                "gross_edge": details.get("gross_edge"),
                "total_cost": details.get("total_cost"),
                "net_edge": details.get("net_edge"),
                "net_edge_bps": details.get("net_edge_bps"),
            }
        )
    return pd.DataFrame(rows)


def replay_delivery_bundle() -> dict[str, Any]:
    flags = _read_jsonl(POLY_COMPLEMENT_FLAGS_PATH) + _read_jsonl(GENERIC_FLAGS_PATH)
    replay_rows, summary = replay_flags(flags)
    replay_df = pd.DataFrame([asdict(row) for row in replay_rows])
    by_latency_df = pd.DataFrame(summary.by_latency)
    by_size_latency_df = pd.DataFrame(summary.by_size_and_latency)
    return {
        "summary": asdict(summary),
        "replay_rows": replay_df,
        "by_latency": by_latency_df,
        "by_size_latency": by_size_latency_df,
    }


def matched_pair_delivery() -> dict[str, Any]:
    payload: dict[str, Any] = {"pairs": [], "candidate_pairs_manual_review": []}
    if MATCHED_CONFIG_PATH.exists():
        with MATCHED_CONFIG_PATH.open("r", encoding="utf-8") as f:
            payload = yaml.safe_load(f) or payload

    pairs = payload.get("pairs", [])
    candidates = payload.get("candidate_pairs_manual_review", [])
    return {
        "pairs": pd.DataFrame(pairs),
        "manual_review": pd.DataFrame(candidates),
        "pair_count": len(pairs),
        "manual_review_count": len(candidates),
        "report_markdown": _read_markdown(MATCHED_PAIR_REPORT_PATH),
    }


def requirement_status_table() -> pd.DataFrame:
    rows = [
        {
            "requirement": "Repo bootstrapped + config-driven",
            "status": "Met",
            "evidence": "Structured src/configs/reports layout and config-driven scanner runtime.",
        },
        {
            "requirement": "Pulls and stores snapshots without crashing for 30 minutes",
            "status": "Met",
            "evidence": "Complement run logs and snapshot directory show long-running snapshot retention.",
        },
        {
            "requirement": "Executable pricing module passes unit tests",
            "status": "Met",
            "evidence": "Synthetic executable-pricing tests pass in the repo test suite.",
        },
        {
            "requirement": "Fee model applied correctly",
            "status": "Met",
            "evidence": "Fee module is unit-tested and used in scanner core and replay.",
        },
        {
            "requirement": "Scanner runs for 12 hours without crash",
            "status": "Mostly met",
            "evidence": "Operationally stable with zero cycle-level errors; clean single-session proof still has a log-hygiene caveat.",
        },
        {
            "requirement": "Logs opportunity events with full reproducibility",
            "status": "Partially met",
            "evidence": "Structured JSONL logs and observed-state replay path exist, but live replayable prediction-market flags remain sparse.",
        },
        {
            "requirement": "Shows ranked list",
            "status": "Met",
            "evidence": "Ranked monitor outputs and scanner ranking utilities are in place.",
        },
        {
            "requirement": "Replay tool runs end-to-end on logged data",
            "status": "Met",
            "evidence": "Replay writes CSV/JSON/Markdown outputs from logged scanner flags.",
        },
        {
            "requirement": "10+ real executable prediction-market flags with full logs",
            "status": "Not demonstrated",
            "evidence": "Current live Polymarket/Kalshi overlap and complement scans have not produced 10+ real executable flags.",
        },
    ]
    return pd.DataFrame(rows)


def delivery_notes() -> dict[str, str]:
    return {
        "stability_summary": _read_markdown(STABILITY_SUMMARY_PATH),
        "real_flag_status": _read_markdown(REAL_FLAG_STATUS_PATH),
        "replay_summary": _read_markdown(REPLAY_SUMMARY_PATH),
        "matched_pair_report": _read_markdown(MATCHED_PAIR_REPORT_PATH),
    }
