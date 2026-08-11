from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.market_indexes import refresh_market_indexes
from src.tdx_paths import DEFAULT_START_DATE, DEFAULT_TDX_DIR


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Refresh long-history market index daily data."
    )
    parser.add_argument("--tdxdir", default=str(DEFAULT_TDX_DIR))
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--end-date")
    parser.add_argument("--no-tencent-fallback", action="store_true")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return non-zero when any configured index remains unavailable.",
    )
    args = parser.parse_args()

    universe, summary = refresh_market_indexes(
        args.tdxdir,
        start_date=args.start_date,
        end_date=args.end_date,
        allow_tencent_fallback=not args.no_tencent_fallback,
    )
    missing = summary[summary["status"] != "ok"]
    print(
        "market indexes refresh finished: "
        f"configured={len(universe)}, "
        f"available={len(summary) - len(missing)}, "
        f"missing={','.join(missing['index_code'].astype(str)) or 'none'}"
    )
    print(
        summary[
            ["index_code", "index_name", "action", "source", "rows", "last_date", "error"]
        ].to_string(index=False)
    )
    return 1 if args.strict and not missing.empty else 0


if __name__ == "__main__":
    raise SystemExit(main())
