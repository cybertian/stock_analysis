from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.screen_final_signal_enhanced_vcp import (
    OUTPUT_DIR,
    QFQ_DIR,
    SIGNALS_PATH,
    VcpParams,
    scan_window,
    to_pattern_frame,
)
from src.vcp_structure_quality import VcpStructureParams, evaluate_vcp_structure


TEST_OUTPUT_DIR = OUTPUT_DIR.parent / "vcp_structure_quality_test"


def latest_trading_dates(count: int) -> list[pd.Timestamp]:
    dates = pd.read_parquet(SIGNALS_PATH, columns=["date"])
    unique = sorted(pd.to_datetime(dates["date"]).drop_duplicates())
    return [pd.Timestamp(value).normalize() for value in unique[-count:]]


def run_test(days: int, threshold: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = latest_trading_dates(days)
    diagnostics = scan_window(
        dates[0],
        dates[-1],
        VcpParams(),
        bars_left=6,
        bars_right=6,
        eligibility_lookback_days=60,
        min_recent_final_signal_days=20,
        secondary_eligibility_lookback_days=30,
        min_secondary_recent_final_signal_days=5,
        candidate_pool="is_base_stock",
    )

    structure_rows = []
    for row in diagnostics.itertuples(index=False):
        qfq_path = QFQ_DIR / f"{row.code}.parquet"
        history = to_pattern_frame(pd.read_parquet(qfq_path))
        result = evaluate_vcp_structure(
            history,
            VcpStructureParams(),
            evaluation_date=row.signal_date,
        )
        result["vcp_structure_components"] = json.dumps(
            result.get("vcp_structure_components", {}), ensure_ascii=False
        )
        result["vcp_contractions"] = json.dumps(
            result.get("vcp_contractions", []), ensure_ascii=False
        )
        structure_rows.append(result)

    structure = pd.DataFrame(structure_rows, index=diagnostics.index)
    combined = pd.concat([diagnostics, structure], axis=1)
    combined["structure_quality_pass"] = (
        combined["vcp_structure_score_complete"].fillna(False)
        & combined["vcp_structure_score"].ge(threshold)
    )
    combined["existing_vcp_pass"] = combined["combined_vcp"].fillna(False)
    combined["test_union_vcp"] = (
        combined["existing_vcp_pass"] | combined["structure_quality_pass"]
    )
    combined["test_result_source"] = ""
    combined.loc[combined["existing_vcp_pass"], "test_result_source"] = "EXISTING_VCP"
    combined.loc[combined["structure_quality_pass"], "test_result_source"] = (
        "STRUCTURE_QUALITY"
    )
    both = combined["existing_vcp_pass"] & combined["structure_quality_pass"]
    combined.loc[both, "test_result_source"] = "BOTH"
    return combined, combined[combined["test_union_vcp"]].copy()


def main() -> int:
    parser = argparse.ArgumentParser(description="Test the VCP structure-quality channel.")
    parser.add_argument("--days", type=int, default=2)
    parser.add_argument("--threshold", type=float, default=85.0)
    parser.add_argument("--output-dir", type=Path, default=TEST_OUTPUT_DIR)
    args = parser.parse_args()

    diagnostics, candidates = run_test(args.days, args.threshold)
    dates = sorted(diagnostics["signal_date"].unique())
    label = f"{dates[0]}_{dates[-1]}" if dates else "empty"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    diagnostics_path = args.output_dir / f"{label}_structure_quality_diagnostics.csv"
    candidates_path = args.output_dir / f"{label}_structure_quality_union.csv"
    diagnostics.to_csv(diagnostics_path, index=False, encoding="utf-8-sig")
    candidates.to_csv(candidates_path, index=False, encoding="utf-8-sig")

    summary = (
        diagnostics.groupby("signal_date")
        .agg(
            eligible=("code", "size"),
            existing=("existing_vcp_pass", "sum"),
            structure_quality=("structure_quality_pass", "sum"),
            union=("test_union_vcp", "sum"),
        )
        .reset_index()
    )
    print(summary.to_string(index=False))
    print("\nstructure-quality candidates:")
    selected = diagnostics[diagnostics["structure_quality_pass"]][
        [
            "signal_date",
            "code",
            "name",
            "vcp_structure_score",
            "vcp_structure_type",
            "vcp_contraction_depths_pct",
            "vcp_contraction_ratios",
            "existing_vcp_pass",
            "test_result_source",
        ]
    ].sort_values(["signal_date", "vcp_structure_score"], ascending=[True, False])
    print(selected.to_string(index=False) if not selected.empty else "none")
    print(f"diagnostics={diagnostics_path}")
    print(f"union={candidates_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
