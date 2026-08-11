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

DEFAULT_BLOCK_FILE = "JJCG5%+BXCG1Y.blk"
DEFAULT_BASE_REASON = "TDX_BLOCK:基金持股5%+北向持股1亿"


def parse_tdx_block_codes(path: Path) -> list[str]:
    """Parse TDX custom block files with 7-digit market-prefixed stock codes."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    seen: set[str] = set()
    codes: list[str] = []
    for line in text.replace("\r", "\n").split("\n"):
        item = line.strip()
        if not item:
            continue
        match = re.fullmatch(r"\d(\d{6})", item) or re.fullmatch(r"(\d{6})", item)
        if not match:
            continue
        code = match.group(1)
        if code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def main() -> int:
    parser = argparse.ArgumentParser(description="Import base stocks from a TDX custom block .blk file.")
    parser.add_argument(
        "input",
        nargs="?",
        default=None,
        help="Custom block .blk path. Defaults to T0002/blocknew/JJCG5%%+BXCG1Y.blk under --tdxdir.",
    )
    parser.add_argument("--tdxdir", default=str(DEFAULT_TDX_DIR), help="Tongdaxin root directory.")
    parser.add_argument("--base-reason", default=DEFAULT_BASE_REASON, help="base_reason value to write.")
    parser.add_argument(
        "--output",
        default=str(ANALYSIS_DIR / "base_stock_set.parquet"),
        help="Output parquet path consumed by refresh_analysis.py.",
    )
    args = parser.parse_args()

    ensure_data_dirs()
    tdxdir = Path(args.tdxdir)
    input_path = Path(args.input) if args.input else tdxdir / "T0002" / "blocknew" / DEFAULT_BLOCK_FILE
    codes = parse_tdx_block_codes(input_path)
    if not codes:
        raise RuntimeError(f"No stock codes found in {input_path}")

    manual = pd.DataFrame({"code": codes})
    universe = universe_frame(tdxdir)[["code", "market", "name"]].drop_duplicates("code")
    out = manual.merge(universe, on="code", how="left")
    out["is_base_stock"] = True
    out["base_reason"] = args.base_reason
    out["source_file"] = str(input_path)
    out["updated_at"] = datetime.now().isoformat(timespec="seconds")
    out = out[["code", "market", "name", "is_base_stock", "base_reason", "source_file", "updated_at"]]

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output_path, index=False)

    missing_universe = int(out["market"].isna().sum())
    print(
        "tdx custom block base stock list imported: "
        f"input_codes={len(codes)}, output_rows={len(out)}, "
        f"missing_universe={missing_universe}, output={output_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
