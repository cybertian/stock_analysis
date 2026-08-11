from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.tdx_paths import ANALYSIS_DIR, DEFAULT_TDX_DIR, ensure_data_dirs
from src.universe import universe_frame


def parse_codes_from_text(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    codes = re.findall(r"(?<!\d)(\d{6})(?!\d)", text)
    seen: set[str] = set()
    ordered = []
    for code in codes:
        if code not in seen:
            seen.add(code)
            ordered.append(code)
    return ordered


def main() -> int:
    parser = argparse.ArgumentParser(description="Import a manually supplied base stock code list.")
    parser.add_argument("input", help="Text/CSV export containing 6-digit stock codes.")
    parser.add_argument(
        "--output",
        default=str(ANALYSIS_DIR / "base_stock_set.parquet"),
        help="Output parquet path consumed by refresh_analysis.py.",
    )
    args = parser.parse_args()

    ensure_data_dirs()
    input_path = Path(args.input)
    codes = parse_codes_from_text(input_path)
    if not codes:
        raise RuntimeError(f"No 6-digit stock codes found in {input_path}")

    manual = pd.DataFrame({"code": codes})
    universe = universe_frame(DEFAULT_TDX_DIR)[["code", "market", "name"]].drop_duplicates("code")
    out = manual.merge(universe, on="code", how="left")
    out["is_base_stock"] = True
    out["base_reason"] = "MANUAL"
    out["source_file"] = str(input_path)
    out["updated_at"] = datetime.now().isoformat(timespec="seconds")
    out = out[["code", "market", "name", "is_base_stock", "base_reason", "source_file", "updated_at"]]

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output_path, index=False)

    missing_universe = int(out["market"].isna().sum())
    print(
        "manual base stock list imported: "
        f"input_codes={len(codes)}, output_rows={len(out)}, "
        f"missing_universe={missing_universe}, output={output_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
