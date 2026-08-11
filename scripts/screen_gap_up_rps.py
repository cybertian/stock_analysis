from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
OUTPUT_DIR = ROOT / "outputs" / "gap_up_rps"

FACTOR_COLUMNS = [
    "code",
    "market",
    "name",
    "date",
    "qfq_open",
    "qfq_high",
    "qfq_low",
    "qfq_close",
    "amount",
    "volume",
    "turnover_rate",
    "rps_20",
    "rps_30",
    "rps_50",
    "rps_120",
    "rps_250",
]
SIGNAL_COLUMNS = [
    "code",
    "date",
    "is_base_stock",
    "base_reason",
    "final_signal",
    "signal_source",
    "signal_score",
    "qsxg_final",
    "mrgc_watch_final",
]
REQUIRED_FACTOR_COLUMNS = {
    "code",
    "date",
    "qfq_open",
    "qfq_high",
    "qfq_low",
    "qfq_close",
    "rps_20",
    "rps_30",
}


def _joined_dates(dates: pd.Series) -> str:
    values = sorted(pd.to_datetime(dates.dropna()).dt.date.astype(str).unique())
    return "|".join(values)


def _resolve_as_of_date(trading_dates: list[pd.Timestamp], value: str | None) -> pd.Timestamp:
    if not trading_dates:
        raise ValueError("No trading dates found.")
    if value is None or value.lower() == "latest":
        return pd.Timestamp(trading_dates[-1])

    target = pd.Timestamp(value)
    matching = [date for date in trading_dates if pd.Timestamp(date) <= target]
    if not matching:
        raise ValueError(f"No trading date on or before requested date: {value}")
    return pd.Timestamp(matching[-1])


def _normalise_factors(factors: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_FACTOR_COLUMNS.difference(factors.columns)
    if missing:
        raise ValueError(f"Missing required factor columns: {sorted(missing)}")

    work = factors.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["date"] = pd.to_datetime(work["date"])
    numeric_cols = [
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "amount",
        "volume",
        "turnover_rate",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
    ]
    for column in numeric_cols:
        if column in work.columns:
            work[column] = pd.to_numeric(work[column], errors="coerce")
    return work.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")


def _normalise_signals(signals: pd.DataFrame) -> pd.DataFrame:
    work = signals.copy()
    if "code" not in work.columns or "date" not in work.columns:
        raise ValueError("signals must include code and date.")
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["date"] = pd.to_datetime(work["date"])
    for column in ["is_base_stock", "final_signal", "qsxg_final", "mrgc_watch_final"]:
        if column in work.columns:
            work[column] = work[column].fillna(False).astype(bool)
    return work.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")


def _attach_signal_columns(factors: pd.DataFrame, signals: pd.DataFrame | None) -> pd.DataFrame:
    if signals is None:
        if "is_base_stock" not in factors.columns:
            raise ValueError("Missing is_base_stock. Provide signals or include it in factors.")
        return factors

    keep = [column for column in SIGNAL_COLUMNS if column in signals.columns]
    signal_work = _normalise_signals(signals[keep].copy())
    factor_work = factors.drop(columns=[column for column in keep if column not in {"code", "date"}], errors="ignore")
    merged = factor_work.merge(signal_work, on=["code", "date"], how="left")
    if "is_base_stock" not in merged.columns:
        raise ValueError("Missing is_base_stock after merging signals.")
    return merged


def _add_gap_and_rps_flags(frame: pd.DataFrame, gap_threshold_pct: float) -> pd.DataFrame:
    work = frame.sort_values(["code", "date"]).copy()
    work["prev_qfq_close"] = work.groupby("code", sort=False)["qfq_close"].shift(1)
    work["change_pct"] = (work["qfq_close"] / work["prev_qfq_close"] - 1.0) * 100.0
    work["gap_up_pct"] = (work["qfq_open"] / work["prev_qfq_close"] - 1.0) * 100.0
    day_range = work["qfq_high"] - work["qfq_low"]
    work["close_position_pct"] = (
        (work["qfq_close"] - work["qfq_low"]) / day_range.where(day_range.gt(0)) * 100.0
    )
    work.loc[day_range.le(0) & work["qfq_close"].notna(), "close_position_pct"] = 50.0
    work["close_position_pct"] = work["close_position_pct"].clip(lower=0.0, upper=100.0)
    work["rps20_plus_rps30"] = work["rps_20"] + work["rps_30"]
    if "volume" not in work.columns:
        work["volume"] = float("nan")
    else:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").astype(float)
    work["volume_ma20_prior"] = work.groupby("code", sort=False)["volume"].transform(
        lambda values: values.shift(1).rolling(20, min_periods=5).mean()
    )
    work["gap_volume_ratio20"] = work["volume"] / work["volume_ma20_prior"].where(
        work["volume_ma20_prior"].gt(0)
    )
    work["rps_strength_hit"] = (
        work["rps_20"].gt(98.0)
        | work["rps_30"].gt(98.0)
        | work["rps20_plus_rps30"].gt(185.0)
    )
    work["gap_up_hit"] = work["gap_up_pct"].ge(gap_threshold_pct)
    work["gap_not_fade"] = work["qfq_close"].ge(work["qfq_open"]) | work["close_position_pct"].ge(50.0)
    work["qualified_gap_up"] = work["gap_up_hit"] & work["gap_not_fade"]
    return work


def _summarise_recent_hits(recent: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for code, stock in recent.groupby("code", sort=False):
        rps_hits = stock[stock["rps_strength_hit"].fillna(False)]
        gap_hits = stock[stock["qualified_gap_up"].fillna(False)]
        if rps_hits.empty or gap_hits.empty:
            continue
        latest_gap = gap_hits.sort_values("date").tail(1).iloc[0]
        rows.append(
            {
                "code": code,
                "recent_rps_hit_days": int(rps_hits["date"].nunique()),
                "recent_rps_hit_dates": _joined_dates(rps_hits["date"]),
                "recent_gap_up_days": int(gap_hits["date"].nunique()),
                "recent_gap_up_dates": _joined_dates(gap_hits["date"]),
                "max_rps20_recent": rps_hits["rps_20"].max(),
                "max_rps30_recent": rps_hits["rps_30"].max(),
                "max_rps20_plus_rps30_recent": rps_hits["rps20_plus_rps30"].max(),
                "max_gap_up_pct_recent": gap_hits["gap_up_pct"].max(),
                "max_gap_volume_ratio20_recent": gap_hits["gap_volume_ratio20"].max(),
                "latest_gap_up_date": latest_gap["date"],
                "latest_gap_up_pct": latest_gap["gap_up_pct"],
                "latest_gap_volume_ratio20": latest_gap["gap_volume_ratio20"],
                "latest_gap_open": latest_gap["qfq_open"],
                "latest_gap_high": latest_gap["qfq_high"],
                "latest_gap_low": latest_gap["qfq_low"],
                "latest_gap_close": latest_gap["qfq_close"],
                "latest_gap_close_position_pct": latest_gap["close_position_pct"],
                "latest_gap_close_ge_open": bool(latest_gap["qfq_close"] >= latest_gap["qfq_open"]),
            }
        )
    return pd.DataFrame(rows)


def screen_candidates(
    factors: pd.DataFrame,
    signals: pd.DataFrame | None = None,
    as_of_date: str | None = None,
    recent_days: int = 4,
    gap_threshold_pct: float = 3.9,
) -> tuple[pd.Timestamp, dict[str, pd.Timestamp | int | float], pd.DataFrame]:
    if recent_days <= 0:
        raise ValueError("recent_days must be positive.")

    factor_work = _normalise_factors(factors)
    work = _attach_signal_columns(factor_work, signals)
    if "is_base_stock" not in work.columns:
        raise ValueError("Missing is_base_stock.")
    work["is_base_stock"] = work["is_base_stock"].fillna(False).astype(bool)
    for column in ["final_signal", "qsxg_final", "mrgc_watch_final"]:
        if column in work.columns:
            work[column] = work[column].fillna(False).astype(bool)

    work = _add_gap_and_rps_flags(work, gap_threshold_pct=gap_threshold_pct)
    trading_dates = [pd.Timestamp(date) for date in sorted(work["date"].dropna().unique())]
    latest_date = _resolve_as_of_date(trading_dates, as_of_date)
    work = work[work["date"].le(latest_date)].copy()
    trading_dates = [date for date in trading_dates if date <= latest_date]
    if len(trading_dates) < recent_days:
        raise ValueError("Insufficient trading dates for the requested window.")

    recent_dates = trading_dates[-recent_days:]
    recent = work[work["date"].isin(set(recent_dates))].copy()
    hit_summary = _summarise_recent_hits(recent)
    if hit_summary.empty:
        return (
            latest_date,
            {
                "latest_date": latest_date,
                "recent_start": pd.Timestamp(recent_dates[0]),
                "recent_end": latest_date,
                "recent_days": recent_days,
                "gap_threshold_pct": gap_threshold_pct,
            },
            pd.DataFrame(),
        )

    current = work[work["date"].eq(latest_date)].copy()
    current["current_rps20_or30_max"] = current[["rps_20", "rps_30"]].max(axis=1)
    candidates = current[current["is_base_stock"]].merge(hit_summary, on="code", how="inner")

    window_info: dict[str, pd.Timestamp | int | float] = {
        "latest_date": latest_date,
        "recent_start": pd.Timestamp(recent_dates[0]),
        "recent_end": latest_date,
        "recent_days": recent_days,
        "gap_threshold_pct": gap_threshold_pct,
    }
    for key, value in window_info.items():
        candidates[key] = value

    candidates = candidates.sort_values(
        [
            "latest_gap_up_date",
            "max_gap_up_pct_recent",
            "current_rps20_or30_max",
            "max_rps20_plus_rps30_recent",
        ],
        ascending=[False, False, False, False],
        na_position="last",
    ).reset_index(drop=True)
    candidates.insert(0, "rank", range(1, len(candidates) + 1))
    return latest_date, window_info, candidates


def output_columns(candidates: pd.DataFrame) -> list[str]:
    preferred = [
        "rank",
        "code",
        "market",
        "name",
        "date",
        "qfq_close",
        "change_pct",
        "current_rps20_or30_max",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "turnover_rate",
        "amount",
        "volume",
        "is_base_stock",
        "base_reason",
        "final_signal",
        "signal_source",
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
        "recent_start",
        "recent_end",
        "recent_days",
        "gap_threshold_pct",
        "recent_rps_hit_days",
        "recent_rps_hit_dates",
        "recent_gap_up_days",
        "recent_gap_up_dates",
        "max_rps20_recent",
        "max_rps30_recent",
        "max_rps20_plus_rps30_recent",
        "max_gap_up_pct_recent",
        "max_gap_volume_ratio20_recent",
        "latest_gap_up_date",
        "latest_gap_up_pct",
        "latest_gap_volume_ratio20",
        "latest_gap_open",
        "latest_gap_high",
        "latest_gap_low",
        "latest_gap_close",
        "latest_gap_close_position_pct",
        "latest_gap_close_ge_open",
    ]
    return [column for column in preferred if column in candidates.columns]


def _format_date(value: Any) -> str:
    return pd.Timestamp(value).date().isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Screen base stocks with recent RPS20/RPS30 strength and a qualified "
            "gap-up open that did not materially fade intraday."
        )
    )
    parser.add_argument("--date", default="latest", help="As-of date, or latest.")
    parser.add_argument("--recent-days", type=int, default=4)
    parser.add_argument("--gap-threshold-pct", type=float, default=3.9)
    parser.add_argument("--show", type=int, default=30)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    factors = pd.read_parquet(FACTORS_PATH, columns=FACTOR_COLUMNS)
    signals = pd.read_parquet(SIGNALS_PATH, columns=SIGNAL_COLUMNS)
    latest_date, windows, candidates = screen_candidates(
        factors,
        signals,
        as_of_date=args.date,
        recent_days=args.recent_days,
        gap_threshold_pct=args.gap_threshold_pct,
    )

    label = latest_date.date().isoformat()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"{label}_gap_up_rps_candidates.csv"
    output = candidates[output_columns(candidates)].copy()
    output.to_csv(output_path, index=False, encoding="utf-8-sig")

    print(
        f"latest_date={label} "
        f"recent={_format_date(windows['recent_start'])}..{_format_date(windows['recent_end'])} "
        f"recent_days={args.recent_days} "
        f"gap_up_pct>={args.gap_threshold_pct:g} "
        f"candidates={len(output)}"
    )
    if not output.empty and args.show > 0:
        preview_columns = [
            "rank",
            "code",
            "name",
            "qfq_close",
            "current_rps20_or30_max",
            "max_rps20_plus_rps30_recent",
            "latest_gap_up_date",
            "latest_gap_up_pct",
            "latest_gap_close_position_pct",
            "recent_rps_hit_dates",
            "recent_gap_up_dates",
        ]
        preview_columns = [column for column in preview_columns if column in output.columns]
        print(output[preview_columns].head(args.show).to_string(index=False))
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
