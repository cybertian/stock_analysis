from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
OUTPUT_DIR = ROOT / "outputs" / "cold_start_rps"


REQUIRED_COLUMNS = {"code", "date", "final_signal", "is_base_stock", "rps_20", "rps_30"}
READ_COLUMNS = [
    "code",
    "market",
    "name",
    "date",
    "qfq_close",
    "amount",
    "volume",
    "turnover_rate",
    "rps_20",
    "rps_30",
    "rps_50",
    "rps_120",
    "rps_250",
    "qsxg_final",
    "mrgc_watch_final",
    "final_signal",
    "signal_source",
    "signal_score",
    "is_base_stock",
    "base_reason",
]
FACTOR_HIGH_COLUMNS = ["code", "date", "qfq_high"]


def _joined_dates(dates: pd.Series) -> str:
    values = sorted(pd.to_datetime(dates.dropna()).dt.date.astype(str).unique())
    return "|".join(values)


def _normalise_signals(signals: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_COLUMNS.difference(signals.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    work = signals.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["date"] = pd.to_datetime(work["date"])
    work["final_signal"] = work["final_signal"].fillna(False).astype(bool)
    work["is_base_stock"] = work["is_base_stock"].fillna(False).astype(bool)
    for column in ["rps_20", "rps_30"]:
        work[column] = pd.to_numeric(work[column], errors="coerce")
    if "qfq_high" in work.columns:
        work["qfq_high"] = pd.to_numeric(work["qfq_high"], errors="coerce")
    work = work.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")
    return work


def _merge_qfq_high(signals: pd.DataFrame, high_frame: pd.DataFrame | None) -> pd.DataFrame:
    if "qfq_high" in signals.columns:
        return signals
    if high_frame is None:
        raise ValueError("Missing qfq_high. Provide high_frame with code,date,qfq_high.")

    required = {"code", "date", "qfq_high"}
    missing = required.difference(high_frame.columns)
    if missing:
        raise ValueError(f"Missing required high columns: {sorted(missing)}")

    work = signals.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["date"] = pd.to_datetime(work["date"])

    highs = high_frame[list(required)].copy()
    highs["code"] = highs["code"].astype(str).str.zfill(6)
    highs["date"] = pd.to_datetime(highs["date"])
    highs["qfq_high"] = pd.to_numeric(highs["qfq_high"], errors="coerce")
    highs = highs.drop_duplicates(["code", "date"], keep="last")
    return work.merge(highs, on=["code", "date"], how="left")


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


def _signal_counts(
    signals: pd.DataFrame,
    dates: list[pd.Timestamp],
    count_column: str,
    dates_column: str,
) -> pd.DataFrame:
    if not dates:
        return pd.DataFrame(columns=["code", count_column, dates_column])

    date_set = set(pd.Timestamp(date) for date in dates)
    rows = signals[signals["date"].isin(date_set) & signals["final_signal"]].copy()
    if rows.empty:
        return pd.DataFrame(columns=["code", count_column, dates_column])

    return (
        rows.groupby("code", as_index=False)
        .agg(
            **{
                count_column: ("date", "nunique"),
                dates_column: ("date", _joined_dates),
            }
        )
    )


def _add_recent_new_high_flags(
    signals: pd.DataFrame,
    recent_dates: list[pd.Timestamp],
    half_year_high_days: int,
    one_year_high_days: int,
) -> pd.DataFrame:
    if "qfq_high" not in signals.columns:
        raise ValueError("Missing qfq_high for new-high calculation.")

    work = signals.sort_values(["code", "date"]).copy()
    high = pd.to_numeric(work["qfq_high"], errors="coerce")
    grouped_high = high.groupby(work["code"])
    work["prior_half_year_high"] = grouped_high.transform(
        lambda values: values.shift(1).rolling(half_year_high_days, min_periods=1).max()
    )
    work["prior_one_year_high"] = grouped_high.transform(
        lambda values: values.shift(1).rolling(one_year_high_days, min_periods=1).max()
    )
    work["half_year_new_high"] = high.gt(work["prior_half_year_high"])
    work["one_year_new_high"] = high.gt(work["prior_one_year_high"])

    date_set = set(pd.Timestamp(date) for date in recent_dates)
    recent = work[work["date"].isin(date_set)].copy()
    if recent.empty:
        return pd.DataFrame(
            columns=[
                "code",
                "recent_half_year_new_high",
                "recent_one_year_new_high",
                "recent_half_year_new_high_days",
                "recent_one_year_new_high_days",
                "recent_half_year_new_high_dates",
                "recent_one_year_new_high_dates",
                "recent_new_high_dates",
            ]
        )

    rows: list[dict[str, object]] = []
    for code, stock in recent.groupby("code", sort=False):
        half_flag = stock["half_year_new_high"].fillna(False).astype(bool)
        year_flag = stock["one_year_new_high"].fillna(False).astype(bool)
        any_flag = half_flag | year_flag
        rows.append(
            {
                "code": code,
                "recent_half_year_new_high": bool(half_flag.any()),
                "recent_one_year_new_high": bool(year_flag.any()),
                "recent_half_year_new_high_days": int(half_flag.sum()),
                "recent_one_year_new_high_days": int(year_flag.sum()),
                "recent_half_year_new_high_dates": _joined_dates(stock.loc[half_flag, "date"]),
                "recent_one_year_new_high_dates": _joined_dates(stock.loc[year_flag, "date"]),
                "recent_new_high_dates": _joined_dates(stock.loc[any_flag, "date"]),
            }
        )
    return pd.DataFrame(rows)


def screen_candidates(
    signals: pd.DataFrame,
    high_frame: pd.DataFrame | None = None,
    as_of_date: str | None = None,
    cooldown_offset_days: int = 3,
    cooldown_days: int = 20,
    half_year_days: int = 120,
    max_half_year_signal_days: int = 15,
    rps_threshold: float = 90.0,
    new_high_recent_days: int = 3,
    half_year_high_days: int = 120,
    one_year_high_days: int = 250,
) -> tuple[pd.Timestamp, dict[str, pd.Timestamp | int], pd.DataFrame]:
    """Screen base stocks with current RPS strength after a quiet signal window.

    cooldown_offset_days=3 means the latest three trading dates are ignored for
    the quiet-window test; the quiet window ends at T-3 and spans cooldown_days.
    """

    if (
        cooldown_offset_days < 0
        or cooldown_days <= 0
        or half_year_days <= 0
        or new_high_recent_days <= 0
        or half_year_high_days <= 0
        or one_year_high_days <= 0
    ):
        raise ValueError("Window sizes must be positive, and offset cannot be negative.")

    signals = _merge_qfq_high(signals, high_frame)
    work = _normalise_signals(signals)
    trading_dates = [pd.Timestamp(date) for date in sorted(work["date"].dropna().unique())]
    latest_date = _resolve_as_of_date(trading_dates, as_of_date)
    work = work[work["date"].le(latest_date)].copy()
    trading_dates = [date for date in trading_dates if date <= latest_date]
    latest_index = len(trading_dates) - 1

    cooldown_end_index = latest_index - cooldown_offset_days
    cooldown_start_index = cooldown_end_index - cooldown_days + 1
    half_year_start_index = latest_index - half_year_days + 1
    new_high_start_index = latest_index - new_high_recent_days + 1
    if cooldown_start_index < 0 or half_year_start_index < 0 or new_high_start_index < 0:
        raise ValueError("Insufficient trading dates for the requested windows.")

    cooldown_dates = trading_dates[cooldown_start_index : cooldown_end_index + 1]
    recent_offset_dates = trading_dates[cooldown_end_index + 1 : latest_index + 1]
    half_year_dates = trading_dates[half_year_start_index : latest_index + 1]
    recent_new_high_dates = trading_dates[new_high_start_index : latest_index + 1]

    current = work[work["date"].eq(latest_date)].copy()
    current["current_final_signal"] = current["final_signal"]
    current["current_rps20_or30_max"] = current[["rps_20", "rps_30"]].max(axis=1)
    current = current[
        current["is_base_stock"]
        & (current["rps_20"].gt(rps_threshold) | current["rps_30"].gt(rps_threshold))
    ].copy()

    cooldown_counts = _signal_counts(
        work,
        cooldown_dates,
        "cooldown_final_signal_days",
        "cooldown_final_signal_dates",
    )
    recent_offset_counts = _signal_counts(
        work,
        recent_offset_dates,
        "latest_offset_final_signal_days",
        "latest_offset_final_signal_dates",
    )
    half_year_counts = _signal_counts(
        work,
        half_year_dates,
        "half_year_final_signal_days",
        "half_year_final_signal_dates",
    )
    new_high_flags = _add_recent_new_high_flags(
        work,
        recent_new_high_dates,
        half_year_high_days=half_year_high_days,
        one_year_high_days=one_year_high_days,
    )

    candidates = current.merge(cooldown_counts, on="code", how="left")
    candidates = candidates.merge(recent_offset_counts, on="code", how="left")
    candidates = candidates.merge(half_year_counts, on="code", how="left")
    candidates = candidates.merge(new_high_flags, on="code", how="left")

    count_columns = [
        "cooldown_final_signal_days",
        "latest_offset_final_signal_days",
        "half_year_final_signal_days",
    ]
    date_columns = [
        "cooldown_final_signal_dates",
        "latest_offset_final_signal_dates",
        "half_year_final_signal_dates",
    ]
    for column in count_columns:
        candidates[column] = candidates[column].fillna(0).astype(int)
    for column in date_columns:
        candidates[column] = candidates[column].fillna("")
    for column in ["recent_half_year_new_high", "recent_one_year_new_high"]:
        candidates[column] = candidates[column].fillna(False).astype(bool)
    for column in ["recent_half_year_new_high_days", "recent_one_year_new_high_days"]:
        candidates[column] = candidates[column].fillna(0).astype(int)
    for column in [
        "recent_half_year_new_high_dates",
        "recent_one_year_new_high_dates",
        "recent_new_high_dates",
    ]:
        candidates[column] = candidates[column].fillna("")

    candidates = candidates[
        candidates["cooldown_final_signal_days"].eq(0)
        & candidates["half_year_final_signal_days"].le(max_half_year_signal_days)
        & (
            candidates["recent_half_year_new_high"]
            | candidates["recent_one_year_new_high"]
        )
    ].copy()

    window_info: dict[str, pd.Timestamp | int] = {
        "latest_date": latest_date,
        "cooldown_start": pd.Timestamp(cooldown_dates[0]),
        "cooldown_end": pd.Timestamp(cooldown_dates[-1]),
        "cooldown_days": cooldown_days,
        "latest_offset_start": pd.Timestamp(recent_offset_dates[0]) if recent_offset_dates else latest_date,
        "latest_offset_end": latest_date,
        "latest_offset_days": len(recent_offset_dates),
        "half_year_start": pd.Timestamp(half_year_dates[0]),
        "half_year_end": latest_date,
        "half_year_days": half_year_days,
        "recent_new_high_start": pd.Timestamp(recent_new_high_dates[0]),
        "recent_new_high_end": latest_date,
        "recent_new_high_days": new_high_recent_days,
        "half_year_high_days": half_year_high_days,
        "one_year_high_days": one_year_high_days,
    }
    for key, value in window_info.items():
        candidates[key] = value

    candidates = candidates.sort_values(
        [
            "current_rps20_or30_max",
            "rps_30",
            "rps_20",
            "recent_one_year_new_high",
            "recent_half_year_new_high",
            "half_year_final_signal_days",
            "latest_offset_final_signal_days",
        ],
        ascending=[False, False, False, False, False, True, False],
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
        "qfq_high",
        "current_final_signal",
        "signal_source",
        "signal_score",
        "is_base_stock",
        "base_reason",
        "current_rps20_or30_max",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "turnover_rate",
        "amount",
        "volume",
        "qsxg_final",
        "mrgc_watch_final",
        "recent_new_high_start",
        "recent_new_high_end",
        "recent_new_high_days",
        "half_year_high_days",
        "one_year_high_days",
        "recent_half_year_new_high",
        "recent_one_year_new_high",
        "recent_half_year_new_high_days",
        "recent_one_year_new_high_days",
        "recent_half_year_new_high_dates",
        "recent_one_year_new_high_dates",
        "recent_new_high_dates",
        "cooldown_start",
        "cooldown_end",
        "cooldown_days",
        "cooldown_final_signal_days",
        "cooldown_final_signal_dates",
        "latest_offset_start",
        "latest_offset_end",
        "latest_offset_days",
        "latest_offset_final_signal_days",
        "latest_offset_final_signal_dates",
        "half_year_start",
        "half_year_end",
        "half_year_days",
        "half_year_final_signal_days",
        "half_year_final_signal_dates",
    ]
    return [column for column in preferred if column in candidates.columns]


def _format_date(value: Any) -> str:
    return pd.Timestamp(value).date().isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Screen base stocks with no final_signal in the 20-trading-day quiet "
            "window ending at T-3, no more than 15 final_signal days in the last "
            "120 trading days, and current RPS20 or RPS30 above 90."
            " It also requires a 120-day or 250-day high breakout in the latest "
            "3 trading days."
        )
    )
    parser.add_argument("--date", default="latest", help="As-of date, or latest.")
    parser.add_argument("--cooldown-offset-days", type=int, default=3)
    parser.add_argument("--cooldown-days", type=int, default=20)
    parser.add_argument("--half-year-days", type=int, default=120)
    parser.add_argument("--max-half-year-signal-days", type=int, default=15)
    parser.add_argument("--rps-threshold", type=float, default=90.0)
    parser.add_argument("--new-high-recent-days", type=int, default=3)
    parser.add_argument("--half-year-high-days", type=int, default=120)
    parser.add_argument("--one-year-high-days", type=int, default=250)
    parser.add_argument("--show", type=int, default=30, help="Rows to print to the console.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    signals = pd.read_parquet(SIGNALS_PATH, columns=READ_COLUMNS)
    highs = pd.read_parquet(FACTORS_PATH, columns=FACTOR_HIGH_COLUMNS)
    latest_date, windows, candidates = screen_candidates(
        signals,
        high_frame=highs,
        as_of_date=args.date,
        cooldown_offset_days=args.cooldown_offset_days,
        cooldown_days=args.cooldown_days,
        half_year_days=args.half_year_days,
        max_half_year_signal_days=args.max_half_year_signal_days,
        rps_threshold=args.rps_threshold,
        new_high_recent_days=args.new_high_recent_days,
        half_year_high_days=args.half_year_high_days,
        one_year_high_days=args.one_year_high_days,
    )

    label = latest_date.date().isoformat()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"{label}_cold_start_rps_candidates.csv"
    output = candidates[output_columns(candidates)].copy()
    output.to_csv(output_path, index=False, encoding="utf-8-sig")

    print(
        f"latest_date={label} "
        f"cooldown={_format_date(windows['cooldown_start'])}..{_format_date(windows['cooldown_end'])} "
        f"latest_offset={_format_date(windows['latest_offset_start'])}..{_format_date(windows['latest_offset_end'])} "
        f"half_year={_format_date(windows['half_year_start'])}..{_format_date(windows['half_year_end'])} "
        f"new_high={_format_date(windows['recent_new_high_start'])}..{_format_date(windows['recent_new_high_end'])} "
        f"rps20_or_rps30>{args.rps_threshold:g} "
        f"max_half_year_signal_days<={args.max_half_year_signal_days} "
        f"candidates={len(output)}"
    )
    if not output.empty and args.show > 0:
        preview_columns = [
            "rank",
            "code",
            "name",
            "qfq_close",
            "current_final_signal",
            "current_rps20_or30_max",
            "rps_20",
            "rps_30",
            "recent_half_year_new_high",
            "recent_one_year_new_high",
            "half_year_final_signal_days",
            "latest_offset_final_signal_days",
        ]
        preview_columns = [column for column in preview_columns if column in output.columns]
        print(output[preview_columns].head(args.show).to_string(index=False))
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
