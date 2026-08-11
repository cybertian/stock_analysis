from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
OUTPUT_DIR = ROOT / "outputs" / "qsxg_pullbacks"


def build_candidates(
    recent_days: int = 15,
    quiet_days: int = 20,
    drawdown_days: int = 15,
    near_pct: float = 0.03,
    max_drawdown_pct: float | None = None,
) -> tuple[pd.Timestamp, pd.Timestamp, pd.DataFrame]:
    factors = pd.read_parquet(FACTORS_PATH)
    signals = pd.read_parquet(
        SIGNALS_PATH,
        columns=["code", "date", "qsxg_final"],
    )
    factors["date"] = pd.to_datetime(factors["date"])
    signals["date"] = pd.to_datetime(signals["date"])

    trading_dates = sorted(factors["date"].dropna().unique())
    if len(trading_dates) < max(recent_days, quiet_days + 1, drawdown_days):
        raise ValueError("Insufficient trading dates for the requested windows.")

    latest_date = pd.Timestamp(trading_dates[-1])
    recent_start = pd.Timestamp(trading_dates[-recent_days])
    recent_dates = set(trading_dates[-recent_days:])
    drawdown_dates = set(trading_dates[-drawdown_days:])

    factors = factors.sort_values(["code", "date"]).copy()
    factors["ma10"] = factors.groupby("code")["qfq_close"].transform(
        lambda close: close.rolling(10, min_periods=10).mean()
    )

    signals = signals.sort_values(["code", "date"]).copy()
    signals["qsxg"] = signals["qsxg_final"].fillna(False).astype(bool)
    signals["prior_qsxg_count"] = signals.groupby("code")["qsxg"].transform(
        lambda flag: flag.shift(1).rolling(quiet_days, min_periods=1).sum()
    )
    qualifying_signals = signals[
        signals["date"].isin(recent_dates)
        & signals["qsxg"]
        & signals["prior_qsxg_count"].eq(0)
    ]
    first_signals = (
        qualifying_signals.sort_values("date")
        .drop_duplicates("code", keep="first")[["code", "date"]]
        .rename(columns={"date": "signal_date"})
    )

    current = factors[factors["date"].eq(latest_date)].copy()
    current["dev_ma10"] = current["qfq_close"] / current["ma10"] - 1
    current["dev_ma20"] = current["qfq_close"] / current["ma20"] - 1
    current["near10"] = current["dev_ma10"].abs().le(near_pct)
    current["near20"] = current["dev_ma20"].abs().le(near_pct)
    current = current[current["near10"] | current["near20"]].copy()

    choose_ma10 = current["near10"] & (
        ~current["near20"]
        | current["dev_ma10"].abs().le(current["dev_ma20"].abs())
    )
    current["near_ma"] = np.where(choose_ma10, "MA10", "MA20")
    current["ma_value"] = np.where(choose_ma10, current["ma10"], current["ma20"])
    current["ma_deviation"] = np.where(
        choose_ma10, current["dev_ma10"], current["dev_ma20"]
    )

    recent_prices = factors[factors["date"].isin(drawdown_dates)]

    def high_to_later_low_drawdown(stock: pd.DataFrame) -> pd.Series:
        stock = stock.sort_values("date")
        peak_index = stock["qfq_high"].idxmax()
        peak_date = pd.Timestamp(stock.loc[peak_index, "date"])
        peak_price = float(stock.loc[peak_index, "qfq_high"])
        after_peak = stock.loc[peak_index:]
        trough_index = after_peak["qfq_low"].idxmin()
        trough_price = float(stock.loc[trough_index, "qfq_low"])
        return pd.Series(
            {
                "peak_date_window": peak_date,
                "peak_window": peak_price,
                "trough_date_window": pd.Timestamp(stock.loc[trough_index, "date"]),
                "trough_window": trough_price,
                "drawdown_window": trough_price / peak_price - 1.0,
            }
        )

    drawdowns = (
        recent_prices.groupby("code", group_keys=False)
        .apply(high_to_later_low_drawdown, include_groups=False)
        .reset_index()
    )

    candidates = (
        first_signals.merge(
            current[
                [
                    "code",
                    "name",
                    "qfq_close",
                    "near_ma",
                    "ma_value",
                    "ma_deviation",
                    "rps_20",
                    "rps_30",
                    "rps_50",
                    "rps_120",
                    "rps_250",
                ]
            ],
            on="code",
            how="inner",
        )
        .merge(drawdowns, on="code", how="left")
        .sort_values(
            ["drawdown_window", "ma_deviation"],
            ascending=[False, True],
        )
        .reset_index(drop=True)
    )
    if max_drawdown_pct is not None:
        candidates = candidates[
            candidates["drawdown_window"].ge(-abs(max_drawdown_pct))
        ].reset_index(drop=True)
    candidates["signal_age_trading_days"] = candidates["signal_date"].map(
        {pd.Timestamp(date): index for index, date in enumerate(trading_dates)}
    )
    latest_index = len(trading_dates) - 1
    candidates["signal_age_trading_days"] = (
        latest_index - candidates["signal_age_trading_days"]
    )
    return latest_date, recent_start, candidates


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Screen recent first-after-quiet QSXG pullbacks near MA10 or MA20."
    )
    parser.add_argument("--recent-days", type=int, default=15)
    parser.add_argument("--quiet-days", type=int, default=20)
    parser.add_argument("--drawdown-days", type=int, default=15)
    parser.add_argument("--near-pct", type=float, default=0.03)
    parser.add_argument(
        "--max-drawdown-pct",
        type=float,
        default=20.0,
        help="Exclude stocks whose high-to-later-low drawdown exceeds this percentage.",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    latest_date, recent_start, candidates = build_candidates(
        recent_days=args.recent_days,
        quiet_days=args.quiet_days,
        drawdown_days=args.drawdown_days,
        near_pct=args.near_pct,
        max_drawdown_pct=args.max_drawdown_pct / 100.0,
    )
    output = candidates.copy()
    output.insert(0, "rank", range(1, len(output) + 1))
    for column in ["qfq_close", "ma_value", "peak_window", "trough_window"]:
        output[column] = output[column].round(2)
    output["ma_deviation_pct"] = (output["ma_deviation"] * 100).round(2)
    output["drawdown_window_pct"] = (output["drawdown_window"] * 100).round(2)

    print(
        f"latest_date={latest_date.date()} "
        f"recent_start={recent_start.date()} "
        f"quiet_window={args.quiet_days}_trading_days "
        f"drawdown_window={args.drawdown_days}_trading_days "
        f"candidates={len(output)}"
    )
    columns = [
        "rank",
        "code",
        "name",
        "signal_date",
        "signal_age_trading_days",
        "qfq_close",
        "near_ma",
        "ma_value",
        "ma_deviation_pct",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "peak_date_window",
        "peak_window",
        "trough_date_window",
        "trough_window",
        "drawdown_window_pct",
    ]
    print(output[columns].to_string(index=False))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = args.output or (
        OUTPUT_DIR / f"{latest_date.date().isoformat()}_recent_qsxg_near_ma.csv"
    )
    output[columns].to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
