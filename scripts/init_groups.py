from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.group_pipeline import init_groups  # noqa: E402
from src.tdx_paths import DEFAULT_TDX_DIR  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize board + ETF daily data.")
    parser.add_argument("--tdxdir", default=str(DEFAULT_TDX_DIR))
    parser.add_argument("--days", type=int, default=100)
    parser.add_argument("--update-mapping", action="store_true")
    parser.add_argument("--skip-etf-mapping", action="store_true")
    args = parser.parse_args()

    universe, daily_summary, mapping = init_groups(
        tdxdir=args.tdxdir,
        days=args.days,
        update_mapping=args.update_mapping,
        include_etf_mapping=not args.skip_etf_mapping,
    )
    ok = int((daily_summary["status"] == "ok").sum()) if not daily_summary.empty else 0
    errors = int((daily_summary["status"] != "ok").sum()) if not daily_summary.empty else 0
    mapping_rows = 0 if mapping is None else len(mapping)
    print(f"groups init finished: universe={len(universe)}, ok={ok}, errors={errors}, mapping_rows={mapping_rows}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
