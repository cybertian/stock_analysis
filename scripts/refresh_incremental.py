from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.pipeline import refresh_all_incremental  # noqa: E402
from src.tdx_paths import DEFAULT_START_DATE, DEFAULT_TDX_DIR  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh local TDX qfq parquet files.")
    parser.add_argument("--tdxdir", default=str(DEFAULT_TDX_DIR))
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--code", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--force-full", action="store_true")
    args = parser.parse_args()

    summary = refresh_all_incremental(
        tdxdir=args.tdxdir,
        start_date=args.start_date,
        limit=args.limit,
        only_code=args.code,
        force_full=args.force_full,
    )
    ok = int((summary["status"] == "ok").sum()) if not summary.empty else 0
    errors = int((summary["status"] != "ok").sum()) if not summary.empty else 0
    actions = summary["action"].value_counts().to_dict() if not summary.empty else {}
    new_rows = int(summary["new_rows"].fillna(0).sum()) if not summary.empty and "new_rows" in summary else 0
    updated_rows = int(summary["updated_rows"].fillna(0).sum()) if not summary.empty and "updated_rows" in summary else 0
    print(f"refresh finished: ok={ok}, errors={errors}, new_rows={new_rows}, updated_rows={updated_rows}, actions={actions}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
