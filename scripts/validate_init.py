from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.tdx_paths import METADATA_DIR  # noqa: E402
from src.tencent_validate import validate_many  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate local qfq parquet files with Tencent Finance.")
    parser.add_argument("--sample-size", type=int, default=50)
    parser.add_argument("--per-stock-dates", type=int, default=20)
    parser.add_argument(
        "--random-seed",
        type=int,
        default=None,
        help="Optional seed for reproducible stock sampling; omitted means a new random sample.",
    )
    parser.add_argument("--code", default=None)
    args = parser.parse_args()

    universe_path = METADATA_DIR / "stock_universe.parquet"
    if not universe_path.exists():
        raise FileNotFoundError(f"Missing universe file: {universe_path}")
    universe = pd.read_parquet(universe_path)
    if args.code:
        universe = universe[universe["code"] == args.code]
        if universe.empty:
            raise ValueError(f"Code not found in universe: {args.code}")
    result = validate_many(
        universe,
        sample_size=args.sample_size,
        per_stock_dates=args.per_stock_dates,
        random_state=args.random_seed,
    )
    passed = int(result["passed"].fillna(False).sum()) if not result.empty and "passed" in result else 0
    total = len(result)
    print(f"validation finished: passed_rows={passed}/{total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
