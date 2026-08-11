from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.pipeline import build_all  # noqa: E402
from src.tdx_paths import DEFAULT_START_DATE, DEFAULT_TDX_DIR  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Build local TDX qfq parquet files.")
    parser.add_argument("--tdxdir", default=str(DEFAULT_TDX_DIR))
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--code", default=None)
    args = parser.parse_args()

    summary = build_all(
        tdxdir=args.tdxdir,
        start_date=args.start_date,
        limit=args.limit,
        only_code=args.code,
    )
    ok = int((summary["status"] == "ok").sum()) if not summary.empty else 0
    errors = int((summary["status"] != "ok").sum()) if not summary.empty else 0
    print(f"build finished: ok={ok}, errors={errors}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
