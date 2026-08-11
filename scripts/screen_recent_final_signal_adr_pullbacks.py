from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
OUTPUT_DIR = ROOT / "outputs" / "final_signal_pullbacks"


def build_candidates(
    recent_days: int = 10,
    max_drawdown_pct: float = 0.20,
    rps_threshold: float = 97.0,
) -> tuple[pd.Timestamp, pd.Timestamp, pd.DataFrame]:
    factors = pd.read_parquet(FACTORS_PATH)
    signals = pd.read_parquet(
        SIGNALS_PATH,
        columns=["code", "date", "final_signal"],
    )
    factors["date"] = pd.to_datetime(factors["date"])
    signals["date"] = pd.to_datetime(signals["date"])
    factors = factors.sort_values(["code", "date"]).copy()

    trading_dates = sorted(factors["date"].dropna().unique())
    if len(trading_dates) < max(recent_days, 11):
        raise ValueError("Insufficient trading dates for the requested windows.")
    latest_date = pd.Timestamp(trading_dates[-1])
    recent_start = pd.Timestamp(trading_dates[-recent_days])
    recent_dates = set(trading_dates[-recent_days:])

    factors["ma10"] = factors.groupby("code")["qfq_close"].transform(
        lambda close: close.rolling(10, min_periods=10).mean()
    )
    factors["adr3"] = factors.groupby("code")["trp"].transform(
        lambda trp: trp.rolling(3, min_periods=3).mean()
    )
    factors["up_day"] = factors.groupby("code")["qfq_close"].pct_change().gt(0)
    factors["three_day_continuous_up"] = factors.groupby("code")["up_day"].transform(
        lambda up: up.rolling(3, min_periods=3).sum().eq(3)
    )

    recent_factors = factors[factors["date"].isin(recent_dates)].copy()
    rps_hits = (
        recent_factors.assign(
            rps_condition=lambda frame: frame["rps_30"].gt(rps_threshold)
            | frame["rps_20"].gt(rps_threshold)
        )
        .groupby("code", as_index=False)
        .agg(
            rps_condition_hit=("rps_condition", "any"),
            max_rps20_2w=("rps_20", "max"),
            max_rps30_2w=("rps_30", "max"),
        )
    )

    recent_signals = signals[
        signals["date"].isin(recent_dates) & signals["final_signal"].fillna(False)
    ]
    signal_dates = (
        recent_signals.groupby("code", as_index=False)["date"]
        .max()
        .rename(columns={"date": "signal_date"})
    )

    current = factors[factors["date"].eq(latest_date)].copy()
    current["adr_condition"] = current["adr5"].gt(current["adr3"]) | current[
        "adr10"
    ].gt(current["adr5"])
    current = current[
        current["adr_condition"] & ~current["three_day_continuous_up"]
    ].copy()
    current["dev_ma10"] = current["qfq_close"] / current["ma10"] - 1.0
    current["dev_ma20"] = current["qfq_close"] / current["ma20"] - 1.0
    choose_ma10 = current["dev_ma10"].abs().le(current["dev_ma20"].abs())
    current["near_ma"] = np.where(choose_ma10, "MA10", "MA20")
    current["ma_value"] = np.where(choose_ma10, current["ma10"], current["ma20"])
    current["ma_deviation"] = np.where(
        choose_ma10, current["dev_ma10"], current["dev_ma20"]
    )

    def high_to_later_low_drawdown(stock: pd.DataFrame) -> pd.Series:
        stock = stock.sort_values("date")
        peak_index = stock["qfq_high"].idxmax()
        peak_price = float(stock.loc[peak_index, "qfq_high"])
        after_peak = stock.loc[peak_index:]
        trough_index = after_peak["qfq_low"].idxmin()
        trough_price = float(stock.loc[trough_index, "qfq_low"])
        return pd.Series(
            {
                "peak_date_window": pd.Timestamp(stock.loc[peak_index, "date"]),
                "peak_window": peak_price,
                "trough_date_window": pd.Timestamp(stock.loc[trough_index, "date"]),
                "trough_window": trough_price,
                "drawdown_window": trough_price / peak_price - 1.0,
            }
        )

    drawdowns = (
        recent_factors.groupby("code", group_keys=False)
        .apply(high_to_later_low_drawdown, include_groups=False)
        .reset_index()
    )
    current_columns = [
        "code",
        "name",
        "qfq_close",
        "ma10",
        "dev_ma10",
        "near_ma",
        "ma_value",
        "ma_deviation",
        "adr3",
        "adr5",
        "adr10",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "three_day_continuous_up",
    ]
    candidates = (
        signal_dates.merge(rps_hits, on="code", how="inner")
        .merge(current[current_columns], on="code", how="inner")
        .merge(drawdowns, on="code", how="inner")
    )
    candidates = candidates[
        candidates["rps_condition_hit"]
        & candidates["drawdown_window"].ge(-abs(max_drawdown_pct))
    ].copy()
    candidates = candidates.sort_values(
        ["drawdown_window", "ma_deviation"],
        ascending=[False, True],
    ).reset_index(drop=True)
    return latest_date, recent_start, candidates


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Screen recent final signals with high RPS and contracting ADR."
    )
    parser.add_argument("--recent-days", type=int, default=10)
    parser.add_argument("--max-drawdown-pct", type=float, default=20.0)
    parser.add_argument("--rps-threshold", type=float, default=97.0)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    latest_date, recent_start, candidates = build_candidates(
        recent_days=args.recent_days,
        max_drawdown_pct=args.max_drawdown_pct / 100.0,
        rps_threshold=args.rps_threshold,
    )
    output = candidates.copy()
    output.insert(0, "rank", range(1, len(output) + 1))
    for column in ["qfq_close", "ma10", "peak_window", "trough_window"]:
        output[column] = output[column].round(2)
    for column in ["adr3", "adr5", "adr10"]:
        output[column] = output[column].round(2)
    output["ma10_deviation_pct"] = (output["dev_ma10"] * 100).round(2)
    output["drawdown_window_pct"] = (output["drawdown_window"] * 100).round(2)
    columns = [
        "rank",
        "code",
        "name",
        "signal_date",
        "qfq_close",
        "ma10",
        "ma10_deviation_pct",
        "adr3",
        "adr5",
        "adr10",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "max_rps20_2w",
        "max_rps30_2w",
        "peak_date_window",
        "peak_window",
        "trough_date_window",
        "trough_window",
        "drawdown_window_pct",
    ]
    print(
        f"latest_date={latest_date.date()} recent_start={recent_start.date()} "
        f"recent_days={args.recent_days} rps_threshold>{args.rps_threshold:g} "
        f"candidates={len(output)}"
    )
    print(output[columns].to_string(index=False))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = args.output or (
        OUTPUT_DIR
        / f"{latest_date.date().isoformat()}_recent_final_signal_adr_pullbacks.csv"
    )
    output[columns].to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
