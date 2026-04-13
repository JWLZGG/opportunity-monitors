from __future__ import annotations

import argparse

from opportunity_monitors.crypto.replay import run_crypto_replay
from opportunity_monitors.crypto.runtime import run_crypto_monitor
from opportunity_monitors.prediction.dataset import build_prediction_ingestion_dataset
from opportunity_monitors.prediction.replay import run_prediction_replay
from opportunity_monitors.prediction.runtime import run_prediction_monitor
from opportunity_monitors.reporting.readiness_report import generate_readiness_report
from opportunity_monitors.reporting.weekly_report import generate_weekly_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "run-crypto",
            "run-prediction",
            "replay-crypto",
            "replay-prediction",
            "weekly-report",
            "readiness-report",
            "build-prediction-dataset",
        ],
    )
    parser.add_argument(
        "--mode",
        choices=["live_once", "live_loop", "synthetic"],
        default="live_once",
    )
    parser.add_argument("--limit", type=int, default=20000)
    parser.add_argument("--offset", type=int, default=10000)
    parser.add_argument("--skip-ingestion", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()

    if args.command == "run-crypto":
        run_crypto_monitor(mode=args.mode)
    elif args.command == "run-prediction":
        run_prediction_monitor(mode=args.mode)
    elif args.command == "replay-crypto":
        run_crypto_replay()
    elif args.command == "replay-prediction":
        run_prediction_replay()
    elif args.command == "weekly-report":
        output_path = generate_weekly_report()
        print(f"[OK] Wrote weekly report to {output_path}")
    elif args.command == "readiness-report":
        md_path, json_path = generate_readiness_report()
        print(f"[OK] Wrote readiness report to {md_path}")
        print(f"[OK] Wrote readiness payload to {json_path}")
    elif args.command == "build-prediction-dataset":
        md_path, json_path, summary = build_prediction_ingestion_dataset(
            limit=args.limit,
            offset=args.offset,
            run_ingestion=not args.skip_ingestion,
        )
        print(f"[OK] Wrote prediction ingestion summary to {md_path}")
        print(f"[OK] Wrote prediction ingestion payload to {json_path}")
        print(
            f"[INFO] Filtered rows={summary.filtered_rows} | "
            f"stratified_rows={summary.stratified_rows}"
        )


if __name__ == "__main__":
    main()
