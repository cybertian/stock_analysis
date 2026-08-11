from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.screen_cold_start_rps import (
    FACTOR_HIGH_COLUMNS as COLD_FACTOR_HIGH_COLUMNS,
    READ_COLUMNS as COLD_SIGNAL_COLUMNS,
    screen_candidates as screen_cold_start_candidates,
)
from scripts.screen_gap_up_rps import (
    FACTOR_COLUMNS as GAP_FACTOR_COLUMNS,
    SIGNAL_COLUMNS as GAP_SIGNAL_COLUMNS,
    screen_candidates as screen_gap_up_candidates,
)
from scripts.screen_price_utils import fill_latest_change_pct


DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs" / "activation"

TAG_PRIORITY = {
    "gap_up": 0,
    "cold_start": 1,
}


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and value == ""


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    if _is_missing(value):
        return False
    return bool(value)


def _date_value(value: Any) -> pd.Timestamp | None:
    if _is_missing(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return pd.Timestamp(parsed)


def _event_date(row: dict[str, Any]) -> str | None:
    candidates = []
    for column in ["latest_gap_up_date"]:
        parsed = _date_value(row.get(column))
        if parsed is not None:
            candidates.append(parsed)
    new_high_dates = str(row.get("recent_new_high_dates") or "")
    for value in new_high_dates.split("|"):
        parsed = _date_value(value)
        if parsed is not None:
            candidates.append(parsed)
    if not candidates:
        return None
    return max(candidates).date().isoformat()


def _date_tokens(value: Any) -> set[str]:
    if _is_missing(value):
        return set()
    return {item.strip() for item in str(value).split("|") if item.strip()}


def _source_frame(frame: pd.DataFrame, tag: str) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=["code", "_activation_tag", "_source_priority"])
    work = frame.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["_activation_tag"] = tag
    work["_source_priority"] = TAG_PRIORITY[tag]
    if "current_final_signal" not in work.columns and "final_signal" in work.columns:
        work["current_final_signal"] = work["final_signal"]
    if "final_signal" not in work.columns and "current_final_signal" in work.columns:
        work["final_signal"] = work["current_final_signal"]
    if "current_rps20_or30_max" not in work.columns:
        rps_cols = [column for column in ["rps_20", "rps_30"] if column in work.columns]
        if rps_cols:
            work["current_rps20_or30_max"] = work[rps_cols].max(axis=1)
    return work


def _numeric_series(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def merge_activation_candidates(
    cold_start: pd.DataFrame,
    gap_up: pd.DataFrame,
    primary_rps_threshold: float = 95.0,
) -> pd.DataFrame:
    frames = [
        _source_frame(gap_up, "gap_up"),
        _source_frame(cold_start, "cold_start"),
    ]
    combined = pd.concat(frames, ignore_index=True, sort=False)
    if combined.empty:
        return pd.DataFrame()

    if "rank" in combined.columns:
        combined["_rank_sort"] = pd.to_numeric(combined["rank"], errors="coerce")
    else:
        combined["_rank_sort"] = pd.NA
    combined = combined.sort_values(["code", "_source_priority", "_rank_sort"], na_position="last")

    rows: list[dict[str, Any]] = []
    all_columns = [column for column in combined.columns if not column.startswith("_")]
    for code, stock in combined.groupby("code", sort=False):
        row: dict[str, Any] = {"code": code}
        for column in all_columns:
            if column == "code":
                continue
            for value in stock[column].tolist():
                if not _is_missing(value):
                    row[column] = value
                    break

        tags = sorted(set(stock["_activation_tag"].dropna().astype(str)), key=lambda item: TAG_PRIORITY.get(item, 99))
        row["activation_tags"] = "|".join(tags)
        row["current_final_signal"] = any(_as_bool(value) for value in stock.get("current_final_signal", []))
        row["final_signal"] = row["current_final_signal"]
        rps_values = _numeric_series(stock, "current_rps20_or30_max")
        if rps_values.notna().any():
            row["current_rps20_or30_max"] = float(rps_values.max())
        current_rps = row.get("current_rps20_or30_max")
        is_primary = bool(row["current_final_signal"]) or (
            current_rps is not None and pd.notna(current_rps) and float(current_rps) >= primary_rps_threshold
        )
        row["tier"] = "primary" if is_primary else "watch"
        row["tier_rank"] = 0 if is_primary else 1
        row["primary_rps_threshold"] = primary_rps_threshold
        row["as_of_date"] = _date_value(row.get("date")).date().isoformat() if _date_value(row.get("date")) else None
        row["setup_event_date"] = _event_date(row)
        row["event_date"] = row["setup_event_date"]
        row["gap_rps_same_day"] = bool(
            _date_tokens(row.get("recent_rps_hit_dates"))
            & _date_tokens(row.get("recent_gap_up_dates"))
        )
        gap_midpoint = None
        if not _is_missing(row.get("latest_gap_low")) and not _is_missing(row.get("latest_gap_high")):
            gap_midpoint = (float(row["latest_gap_low"]) + float(row["latest_gap_high"])) / 2.0
        row["latest_gap_midpoint"] = gap_midpoint
        row["current_gap_hold_midpoint"] = bool(
            gap_midpoint is not None
            and not _is_missing(row.get("qfq_close"))
            and float(row["qfq_close"]) >= gap_midpoint
        )
        if row["current_final_signal"]:
            reason = "today_final"
        elif current_rps is not None and pd.notna(current_rps) and float(current_rps) >= primary_rps_threshold:
            reason = f"rps20_or_30>={primary_rps_threshold:g}"
        else:
            reason = "weak_observation"
        row["activation_reason"] = f"{row['activation_tags']}:{reason}"
        gap_pct = _numeric_series(stock, "max_gap_up_pct_recent")
        row["activation_score"] = (
            (100.0 if row["current_final_signal"] else 0.0)
            + (float(current_rps) if current_rps is not None and pd.notna(current_rps) else 0.0)
            + (float(gap_pct.max()) if gap_pct.notna().any() else 0.0)
        )
        row["setup_tier"] = row["tier"]
        row["setup_score"] = min(
            100.0,
            (25.0 if row["current_final_signal"] else 0.0)
            + min(30.0, max(0.0, (float(current_rps or 0.0) - 80.0) * 1.5))
            + (20.0 if "cold_start" in tags else 0.0)
            + (8.0 if row["gap_rps_same_day"] else 0.0)
            + (6.0 if row["current_gap_hold_midpoint"] else 0.0)
            + min(
                6.0,
                max(
                    0.0,
                    (0.0 if _is_missing(row.get("latest_gap_volume_ratio20")) else float(row["latest_gap_volume_ratio20"])) * 3.0,
                ),
            ),
        )
        rows.append(row)

    out = pd.DataFrame(rows)
    out["_event_sort"] = pd.to_datetime(out["event_date"], errors="coerce")
    out = out.sort_values(
        ["tier_rank", "_event_sort", "activation_score", "current_rps20_or30_max"],
        ascending=[True, False, False, False],
        na_position="last",
    ).drop(columns=["_event_sort"])
    out = out.reset_index(drop=True)
    out.insert(0, "activation_rank", range(1, len(out) + 1))
    return out


def build_candidates(
    data_dir: Path = DATA_DIR,
    as_of_date: str | None = "latest",
    primary_rps_threshold: float = 95.0,
    cold_rps_threshold: float = 90.0,
    gap_recent_days: int = 4,
    gap_threshold_pct: float = 3.9,
) -> tuple[pd.Timestamp, dict[str, Any], pd.DataFrame]:
    analysis_dir = data_dir / "analysis"
    signals_path = analysis_dir / "stock_daily_signals.parquet"
    factors_path = analysis_dir / "stock_daily_factors.parquet"

    cold_signals = pd.read_parquet(signals_path, columns=COLD_SIGNAL_COLUMNS)
    highs = pd.read_parquet(factors_path, columns=COLD_FACTOR_HIGH_COLUMNS)
    cold_latest, cold_windows, cold_candidates = screen_cold_start_candidates(
        cold_signals,
        high_frame=highs,
        as_of_date=as_of_date,
        rps_threshold=cold_rps_threshold,
    )

    gap_factors = pd.read_parquet(factors_path, columns=GAP_FACTOR_COLUMNS)
    gap_signals = pd.read_parquet(signals_path, columns=GAP_SIGNAL_COLUMNS)
    gap_latest, gap_windows, gap_candidates = screen_gap_up_candidates(
        gap_factors,
        gap_signals,
        as_of_date=as_of_date,
        recent_days=gap_recent_days,
        gap_threshold_pct=gap_threshold_pct,
    )

    latest_date = max(pd.Timestamp(cold_latest), pd.Timestamp(gap_latest))
    candidates = merge_activation_candidates(
        cold_candidates,
        gap_candidates,
        primary_rps_threshold=primary_rps_threshold,
    )
    candidates = fill_latest_change_pct(candidates, gap_factors, latest_date)
    factor_work = gap_factors.copy()
    factor_work["code"] = factor_work["code"].astype(str).str.zfill(6)
    factor_work["date"] = pd.to_datetime(factor_work["date"], errors="coerce")
    factor_work = factor_work[factor_work["date"].le(pd.Timestamp(latest_date))].sort_values(["code", "date"])
    factor_work["ema21"] = factor_work.groupby("code", sort=False)["qfq_close"].transform(
        lambda values: values.ewm(span=21, adjust=False, min_periods=21).mean()
    )
    latest_ema = factor_work[factor_work["date"].eq(pd.Timestamp(latest_date))][["code", "ema21"]].drop_duplicates("code", keep="last")
    candidates = candidates.merge(latest_ema, on="code", how="left")
    candidates["extension_from_ema21_pct"] = (
        candidates["qfq_close"] / candidates["ema21"] - 1.0
    ) * 100.0
    event_dates = pd.to_datetime(candidates["setup_event_date"], errors="coerce")
    trading_index = {pd.Timestamp(value).normalize(): index for index, value in enumerate(sorted(factor_work["date"].dropna().unique()))}
    latest_index = trading_index.get(pd.Timestamp(latest_date).normalize())
    candidates["setup_age_days"] = event_dates.map(
        lambda value: latest_index - trading_index.get(pd.Timestamp(value).normalize(), latest_index)
        if latest_index is not None and pd.notna(value)
        else pd.NA
    )
    candidates["extension_flag"] = candidates["extension_from_ema21_pct"].gt(12.0) | candidates["change_pct"].ge(9.5)
    for column, default in {
        "gap_rps_same_day": False,
        "current_gap_hold_midpoint": False,
        "latest_gap_volume_ratio20": pd.NA,
    }.items():
        if column not in candidates.columns:
            candidates[column] = default
    gap_quality = (
        candidates["gap_rps_same_day"].fillna(False)
        & candidates["current_gap_hold_midpoint"].fillna(False)
        & pd.to_numeric(candidates.get("latest_gap_volume_ratio20"), errors="coerce").ge(1.0)
    )
    cold_quality = candidates["activation_tags"].astype(str).str.contains("cold_start", na=False)
    candidates["setup_status"] = "watch"
    candidates.loc[candidates["setup_tier"].eq("primary") & (gap_quality | cold_quality), "setup_status"] = "confirmed"
    candidates.loc[candidates["extension_flag"], "setup_status"] = "extended"
    candidates["setup_score"] = (
        pd.to_numeric(candidates["setup_score"], errors="coerce").fillna(0.0)
        + (15.0 - pd.to_numeric(candidates["setup_age_days"], errors="coerce").fillna(3.0).clip(0, 3) * 5.0)
        + (~candidates["extension_flag"]).astype(float) * 10.0
    ).clip(0.0, 100.0).round(2)
    candidates = candidates.sort_values(
        ["tier_rank", "setup_score", "setup_age_days", "current_rps20_or30_max"],
        ascending=[True, False, True, False],
        na_position="last",
    ).reset_index(drop=True)
    candidates["activation_rank"] = range(1, len(candidates) + 1)
    windows = {
        "latest_date": latest_date,
        "primary_rps_threshold": primary_rps_threshold,
        "cold_start": cold_windows,
        "gap_up": gap_windows,
    }
    return latest_date, windows, candidates


def output_columns(candidates: pd.DataFrame) -> list[str]:
    preferred = [
        "activation_rank",
        "code",
        "market",
        "name",
        "date",
        "as_of_date",
        "setup_event_date",
        "event_date",
        "setup_age_days",
        "tier",
        "setup_tier",
        "setup_status",
        "setup_score",
        "activation_tags",
        "activation_reason",
        "activation_score",
        "qfq_close",
        "change_pct",
        "current_final_signal",
        "final_signal",
        "current_rps20_or30_max",
        "primary_rps_threshold",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "turnover_rate",
        "amount",
        "volume",
        "signal_source",
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
        "recent_new_high_dates",
        "recent_half_year_new_high",
        "recent_one_year_new_high",
        "recent_half_year_new_high_days",
        "recent_one_year_new_high_days",
        "cooldown_final_signal_days",
        "latest_offset_final_signal_days",
        "half_year_final_signal_days",
        "latest_gap_up_date",
        "latest_gap_up_pct",
        "latest_gap_volume_ratio20",
        "max_gap_volume_ratio20_recent",
        "latest_gap_open",
        "latest_gap_high",
        "latest_gap_low",
        "latest_gap_close",
        "latest_gap_close_position_pct",
        "latest_gap_close_ge_open",
        "latest_gap_midpoint",
        "current_gap_hold_midpoint",
        "gap_rps_same_day",
        "ema21",
        "extension_from_ema21_pct",
        "extension_flag",
        "recent_rps_hit_days",
        "recent_rps_hit_dates",
        "recent_gap_up_days",
        "recent_gap_up_dates",
        "max_gap_up_pct_recent",
        "max_rps20_plus_rps30_recent",
    ]
    return [column for column in preferred if column in candidates.columns]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the merged Activation screen from Cold Start and Gap Up candidates."
    )
    parser.add_argument("--date", default="latest", help="As-of date, or latest.")
    parser.add_argument("--primary-rps-threshold", type=float, default=95.0)
    parser.add_argument("--cold-rps-threshold", type=float, default=90.0)
    parser.add_argument("--gap-recent-days", type=int, default=4)
    parser.add_argument("--gap-threshold-pct", type=float, default=3.9)
    parser.add_argument("--show", type=int, default=30)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    latest_date, _, candidates = build_candidates(
        as_of_date=args.date,
        primary_rps_threshold=args.primary_rps_threshold,
        cold_rps_threshold=args.cold_rps_threshold,
        gap_recent_days=args.gap_recent_days,
        gap_threshold_pct=args.gap_threshold_pct,
    )
    label = latest_date.date().isoformat()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"{label}_activation_candidates.csv"
    output = candidates[output_columns(candidates)].copy()
    output.to_csv(output_path, index=False, encoding="utf-8-sig")
    metadata = {
        "screen": "activation",
        "screen_version": 2,
        "status": "ok",
        "as_of_date": label,
        "active_sources": ["gap_up", "cold_start"],
        "disabled_sources": [],
        "source_counts": output["activation_tags"].astype(str).str.get_dummies(sep="|").sum().to_dict() if not output.empty else {},
        "tier_counts": output["setup_tier"].value_counts().to_dict() if "setup_tier" in output.columns else {},
    }
    metadata_path = args.output_dir / f"{label}_activation_metadata.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    tier_counts = output["tier"].value_counts().to_dict() if "tier" in output.columns else {}
    print(
        f"latest_date={label} primary_rps_threshold={args.primary_rps_threshold:g} "
        f"candidates={len(output)} primary={tier_counts.get('primary', 0)} "
        f"watch={tier_counts.get('watch', 0)}"
    )
    if not output.empty and args.show > 0:
        preview_columns = [
            "activation_rank",
            "code",
            "name",
            "tier",
            "activation_tags",
            "event_date",
            "current_rps20_or30_max",
            "latest_gap_up_pct",
        ]
        preview_columns = [column for column in preview_columns if column in output.columns]
        print(output[preview_columns].head(args.show).to_string(index=False))
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
