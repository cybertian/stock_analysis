from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.group_analysis import GroupAnalysisConfig, build_group_analysis_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description="Build group/ETF RPS analysis dataset.")
    parser.add_argument("--store-days", type=int, default=30, help="Number of recent trading days to keep.")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=80,
        help="Number of recent trading days to read before trimming; must cover RPS50.",
    )
    args = parser.parse_args()

    summary = build_group_analysis_dataset(
        GroupAnalysisConfig(store_days=args.store_days, lookback_days=args.lookback_days)
    )
    latest_date = summary["latest_date"]
    latest_text = latest_date.date().isoformat() if hasattr(latest_date, "date") else str(latest_date)
    print(
        "group analysis refresh finished: "
        f"latest_date={latest_text}, "
        f"factor_rows={summary['factor_rows']}, "
        f"latest_rows={summary['latest_rows']}, "
        f"group_count={summary['group_count']}, "
        f"rps_windows={summary['rps_windows']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
