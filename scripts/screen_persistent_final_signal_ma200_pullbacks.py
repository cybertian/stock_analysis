from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
OUTPUT_DIR = ROOT / "outputs" / "market_decision"


def screen_candidates(
    signals: pd.DataFrame,
    factors: pd.DataFrame,
    trailing_months: int = 12,
    min_signal_months: int = 10,
    min_signal_days: int = 0,
    moving_average_windows: tuple[int, ...] = (200,),
    max_ma200_distance_pct: float = 5.0,
    recent_ma_touch_days: int = 1,
    require_above_ma10: bool = False,
    recent_high_days: int = 60,
    min_high_drawdown_pct: float = 10.0,
) -> tuple[pd.Timestamp, pd.Timestamp, pd.DataFrame]:
    signal_columns = {"code", "date", "final_signal"}
    factor_columns = {"code", "date", "qfq_close", "qfq_high"}
    if missing := signal_columns.difference(signals.columns):
        raise ValueError(f"Missing signal columns: {sorted(missing)}")
    if missing := factor_columns.difference(factors.columns):
        raise ValueError(f"Missing factor columns: {sorted(missing)}")

    signal_work = signals.copy()
    factor_work = factors.copy()
    for frame in (signal_work, factor_work):
        frame["code"] = frame["code"].astype(str).str.zfill(6)
        frame["date"] = pd.to_datetime(frame["date"])

    factor_work = factor_work.sort_values(["code", "date"])
    calculation_windows = set(moving_average_windows)
    if require_above_ma10:
        calculation_windows.add(10)
    for window in sorted(calculation_windows):
        column = f"ma{window}"
        if column not in factor_work.columns:
            factor_work[column] = factor_work.groupby("code")[
                "qfq_close"
            ].transform(
                lambda close, size=window: close.rolling(
                    size, min_periods=size
                ).mean()
            )

    latest_date = pd.Timestamp(factor_work["date"].max())
    start_month = latest_date.to_period("M") - (trailing_months - 1)
    start_date = start_month.start_time
    trading_dates = pd.Index(sorted(factor_work["date"].dropna().unique()))

    signal_work["final_signal"] = (
        signal_work["final_signal"].fillna(False).astype(bool)
    )
    signal_hits = signal_work[
        signal_work["date"].between(start_date, latest_date)
        & signal_work["final_signal"]
    ].copy()
    signal_hits["signal_month"] = signal_hits["date"].dt.to_period("M")
    signal_summary = (
        signal_hits.groupby("code")
        .agg(
            signal_months=("signal_month", "nunique"),
            signal_days=("date", "nunique"),
            first_signal_date=("date", "min"),
            latest_signal_date=("date", "max"),
            active_months=(
                "signal_month",
                lambda values: "|".join(
                    str(value) for value in sorted(values.unique())
                ),
            ),
        )
        .reset_index()
    )

    latest = factor_work[factor_work["date"].eq(latest_date)].copy()
    distance_columns: list[str] = []
    for window in moving_average_windows:
        ma_column = f"ma{window}"
        distance_column = f"ma{window}_distance_pct"
        latest[distance_column] = (
            latest["qfq_close"] / latest[ma_column] - 1.0
        ) * 100.0
        distance_columns.append(distance_column)
    latest["nearest_ma"] = (
        latest[distance_columns]
        .abs()
        .idxmin(axis=1)
        .str.extract(r"ma(\d+)_", expand=False)
        .map(lambda value: f"MA{value}" if pd.notna(value) else "")
    )
    latest["nearest_ma_distance_pct"] = latest[distance_columns].abs().min(
        axis=1
    )
    if require_above_ma10:
        latest["ma10_distance_pct"] = (
            latest["qfq_close"] / latest["ma10"] - 1.0
        ) * 100.0
        latest["above_ma10"] = latest["qfq_close"].gt(latest["ma10"])

    touch_dates = set(trading_dates[-recent_ma_touch_days:])
    recent_touch = factor_work[factor_work["date"].isin(touch_dates)].copy()
    recent_touch_distance_columns: list[str] = []
    for window in moving_average_windows:
        ma_column = f"ma{window}"
        distance_column = f"ma{window}_touch_distance_pct"
        recent_touch[distance_column] = (
            recent_touch["qfq_close"] / recent_touch[ma_column] - 1.0
        ) * 100.0
        recent_touch_distance_columns.append(distance_column)
    recent_touch["recent_ma_touch_line"] = (
        recent_touch[recent_touch_distance_columns]
        .abs()
        .idxmin(axis=1)
        .str.extract(r"ma(\d+)_", expand=False)
        .map(lambda value: f"MA{value}" if pd.notna(value) else "")
    )
    recent_touch["recent_ma_touch_distance_pct"] = recent_touch[
        recent_touch_distance_columns
    ].abs().min(axis=1)
    recent_touch = recent_touch[
        recent_touch["recent_ma_touch_distance_pct"].le(
            max_ma200_distance_pct
        )
    ]
    recent_touch = (
        recent_touch.sort_values(["code", "date"])
        .groupby("code", as_index=False)
        .tail(1)[
            [
                "code",
                "date",
                "recent_ma_touch_line",
                "recent_ma_touch_distance_pct",
            ]
        ]
        .rename(columns={"date": "recent_ma_touch_date"})
    )

    recent_dates = set(trading_dates[-recent_high_days:])
    recent_highs = (
        factor_work[factor_work["date"].isin(recent_dates)]
        .groupby("code", as_index=False)
        .agg(
            recent_high=("qfq_high", "max"),
            recent_high_date=(
                "date",
                lambda dates: dates.iloc[0],
            ),
        )
    )
    high_date_lookup = (
        factor_work[factor_work["date"].isin(recent_dates)]
        .sort_values(["code", "qfq_high", "date"])
        .groupby("code", as_index=False)
        .tail(1)[["code", "date"]]
        .rename(columns={"date": "recent_high_date"})
    )
    recent_highs = recent_highs.drop(columns="recent_high_date").merge(
        high_date_lookup, on="code", how="left"
    )

    candidates = (
        latest.merge(signal_summary, on="code", how="inner")
        .merge(recent_touch, on="code", how="inner")
        .merge(recent_highs, on="code", how="left")
    )
    candidates["recent_high_drawdown_pct"] = (
        candidates["qfq_close"] / candidates["recent_high"] - 1.0
    ) * 100.0
    candidates = candidates[
        candidates["signal_months"].ge(min_signal_months)
        & candidates["signal_days"].ge(min_signal_days)
        & candidates["recent_high_drawdown_pct"].le(-min_high_drawdown_pct)
    ].copy()
    if require_above_ma10:
        candidates = candidates[candidates["above_ma10"]].copy()
    candidates = candidates.sort_values(
        [
            "signal_days",
            "nearest_ma_distance_pct",
            "recent_high_drawdown_pct",
        ],
        ascending=[False, True, True],
    ).reset_index(drop=True)
    candidates.insert(0, "rank", range(1, len(candidates) + 1))
    candidates.insert(1, "window_start", start_date)
    candidates.insert(2, "window_end", latest_date)
    return latest_date, start_date, candidates


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Find stocks appearing in final_signal in at least N of the latest "
            "calendar months and currently pulling back near MA200."
        )
    )
    parser.add_argument("--trailing-months", type=int, default=12)
    parser.add_argument("--min-signal-months", type=int, default=10)
    parser.add_argument("--min-signal-days", type=int, default=0)
    parser.add_argument(
        "--ma-windows",
        type=int,
        nargs="+",
        default=[200],
        help="Moving-average windows; a stock passes when near any one of them.",
    )
    parser.add_argument("--max-ma200-distance-pct", type=float, default=5.0)
    parser.add_argument("--recent-ma-touch-days", type=int, default=1)
    parser.add_argument("--require-above-ma10", action="store_true")
    parser.add_argument("--recent-high-days", type=int, default=60)
    parser.add_argument("--min-high-drawdown-pct", type=float, default=10.0)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    signals = pd.read_parquet(SIGNALS_PATH)
    factors = pd.read_parquet(FACTORS_PATH)
    latest_date, start_date, candidates = screen_candidates(
        signals,
        factors,
        trailing_months=args.trailing_months,
        min_signal_months=args.min_signal_months,
        min_signal_days=args.min_signal_days,
        moving_average_windows=tuple(args.ma_windows),
        max_ma200_distance_pct=args.max_ma200_distance_pct,
        recent_ma_touch_days=args.recent_ma_touch_days,
        require_above_ma10=args.require_above_ma10,
        recent_high_days=args.recent_high_days,
        min_high_drawdown_pct=args.min_high_drawdown_pct,
    )

    columns = [
        "rank",
        "code",
        "market",
        "name",
        "window_start",
        "window_end",
        "signal_months",
        "signal_days",
        "active_months",
        "first_signal_date",
        "latest_signal_date",
        "recent_ma_touch_date",
        "recent_ma_touch_line",
        "recent_ma_touch_distance_pct",
        "qfq_close",
        "ma10",
        "ma10_distance_pct",
        "above_ma10",
        "ma120",
        "ma120_distance_pct",
        "ma200",
        "ma200_distance_pct",
        "nearest_ma",
        "nearest_ma_distance_pct",
        "recent_high_date",
        "recent_high",
        "recent_high_drawdown_pct",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
    ]
    columns = [column for column in columns if column in candidates.columns]
    output = candidates[columns].copy()
    for column in [
        "qfq_close",
        "ma10",
        "ma10_distance_pct",
        "ma120",
        "ma120_distance_pct",
        "ma200",
        "ma200_distance_pct",
        "nearest_ma_distance_pct",
        "recent_high",
        "recent_high_drawdown_pct",
    ]:
        if column in output:
            output[column] = output[column].round(2)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = args.output or (
        OUTPUT_DIR
        / (
            f"{latest_date.date().isoformat()}_persistent_final_signal_"
            "ma200_pullbacks.csv"
        )
    )
    output.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(
        f"window={start_date.date()}..{latest_date.date()} "
        f"min_signal_months={args.min_signal_months} "
        f"min_signal_days={args.min_signal_days} "
        f"ma_windows={','.join(map(str, args.ma_windows))} "
        f"ma_distance<={args.max_ma200_distance_pct:g}% "
        f"recent_ma_touch_days={args.recent_ma_touch_days} "
        f"above_ma10={args.require_above_ma10} "
        f"drawdown>={args.min_high_drawdown_pct:g}% candidates={len(output)}"
    )
    print(output.to_string(index=False))
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
