from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DAILY_DIR = ROOT / "data" / "daily_qfq"
OUTPUT_DIR = ROOT / "outputs"


def _add_breakout_episode(df: pd.DataFrame, window: int) -> pd.DataFrame:
    out = df.copy()
    close = out["qfq_close"]
    high = out["qfq_high"]
    prior_high = high.shift(1).rolling(window, min_periods=window).max()
    above = close >= prior_high * 1.01
    start = above & ~above.shift(1, fill_value=False)

    active_values: list[bool] = []
    anchor_values: list[float] = []
    date_values: list[pd.Timestamp | pd.NaT] = []
    age_values: list[float] = []
    post_high_values: list[float] = []

    active = False
    anchor = np.nan
    breakout_date: pd.Timestamp | pd.NaT = pd.NaT
    age = -1
    post_high = np.nan

    for idx, row in out.iterrows():
        if active:
            age += 1
            post_high = max(post_high, float(row["qfq_high"]))
            if age > 60 or float(row["qfq_close"]) < anchor * 0.92:
                active = False
                anchor = np.nan
                breakout_date = pd.NaT
                age = -1
                post_high = np.nan

        if not active and bool(start.loc[idx]) and pd.notna(prior_high.loc[idx]):
            active = True
            anchor = float(prior_high.loc[idx])
            breakout_date = pd.Timestamp(row["date"])
            age = 0
            post_high = float(row["qfq_high"])

        active_values.append(active)
        anchor_values.append(anchor)
        date_values.append(breakout_date)
        age_values.append(float(age) if active else np.nan)
        post_high_values.append(post_high)

    prefix = f"breakout_{window}"
    out[f"high_{window}_prev"] = prior_high
    out[f"{prefix}_start"] = start
    out[f"{prefix}_active"] = active_values
    out[f"{prefix}_anchor"] = anchor_values
    out[f"{prefix}_date"] = date_values
    out[f"bars_since_{prefix}"] = age_values
    out[f"post_{prefix}_high"] = post_high_values
    return out


def build_candidate_factors(code: str) -> pd.DataFrame:
    path = DAILY_DIR / f"{code}.parquet"
    df = pd.read_parquet(
        path,
        columns=["code", "date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "amount", "volume"],
    ).sort_values("date")
    df["date"] = pd.to_datetime(df["date"])

    close = df["qfq_close"]
    high = df["qfq_high"]
    low = df["qfq_low"]
    prev_close = close.shift(1)

    df["ma10"] = close.rolling(10, min_periods=10).mean()
    df["ma20"] = close.rolling(20, min_periods=20).mean()
    df["ma10_slope_5"] = df["ma10"] / df["ma10"].shift(5) - 1.0
    df["ma20_slope_5"] = df["ma20"] / df["ma20"].shift(5) - 1.0
    df["ma10_rising"] = df["ma10_slope_5"] > 0
    df["ma20_rising"] = df["ma20_slope_5"] > 0

    df["next_ma10_est"] = (close.rolling(9, min_periods=9).sum() + close) / 10.0
    df["next_ma20_est"] = (close.rolling(19, min_periods=19).sum() + close) / 20.0

    true_range = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    df["trp"] = true_range / prev_close * 100.0
    df["adr10"] = df["trp"].rolling(10, min_periods=10).mean()

    df = _add_breakout_episode(df, 120)
    df = _add_breakout_episode(df, 250)

    use_250 = df["breakout_250_active"]
    df["breakout_active"] = df["breakout_120_active"] | use_250
    df["breakout_type"] = np.select(
        [
            df["breakout_120_active"] & df["breakout_250_active"],
            df["breakout_250_active"],
            df["breakout_120_active"],
        ],
        ["HIGH_120_250", "HIGH_250", "HIGH_120"],
        default="NONE",
    )
    df["breakout_anchor"] = df["breakout_250_anchor"].where(use_250, df["breakout_120_anchor"])
    df["breakout_date"] = df["breakout_250_date"].where(use_250, df["breakout_120_date"])
    df["bars_since_breakout"] = df["bars_since_breakout_250"].where(
        use_250, df["bars_since_breakout_120"]
    )
    df["post_breakout_high"] = df["post_breakout_250_high"].where(
        use_250, df["post_breakout_120_high"]
    )
    df["post_breakout_max_gain"] = df["post_breakout_high"] / df["breakout_anchor"] - 1.0
    df["drawdown_from_post_high"] = close / df["post_breakout_high"] - 1.0

    df["gap_anchor"] = close / df["breakout_anchor"] - 1.0
    df["gap_next_ma10"] = close / df["next_ma10_est"] - 1.0
    df["gap_next_ma20"] = close / df["next_ma20_est"] - 1.0

    df["candidate_pullback_anchor"] = df["breakout_active"] & df["gap_anchor"].between(0, 0.075)
    df["candidate_pullback_ma10"] = (
        df["breakout_active"] & df["ma10_rising"] & df["gap_next_ma10"].between(0, 0.075)
    )
    df["candidate_pullback_ma20"] = (
        df["breakout_active"] & df["ma20_rising"] & df["gap_next_ma20"].between(0, 0.075)
    )
    candidate_cols = [
        "candidate_pullback_anchor",
        "candidate_pullback_ma10",
        "candidate_pullback_ma20",
    ]
    df["candidate_support_count"] = df[candidate_cols].sum(axis=1)
    df["candidate_pullback_any"] = df["candidate_support_count"] > 0

    for support in ["anchor", "ma10", "ma20"]:
        gap_col = "gap_anchor" if support == "anchor" else f"gap_next_{support}"
        candidate_col = f"candidate_pullback_{support}"
        df[f"reachability_{support}"] = (df[gap_col] * 100.0 / df["adr10"]).where(
            df[candidate_col]
        )

    reach_cols = ["reachability_anchor", "reachability_ma10", "reachability_ma20"]
    df["nearest_support_reachability"] = df[reach_cols].min(axis=1)
    support_names = pd.Series(["ANCHOR", "MA10", "MA20"], index=reach_cols)
    nearest_col = df[reach_cols].fillna(np.inf).idxmin(axis=1)
    df["nearest_support_type"] = nearest_col.map(support_names).where(df["candidate_pullback_any"], "")

    df["pullback_candidate_priority"] = np.select(
        [
            (df["candidate_support_count"] >= 2) & (df["nearest_support_reachability"] <= 1.0),
            (df["candidate_support_count"] == 1) & (df["nearest_support_reachability"] <= 1.0),
            df["nearest_support_reachability"].between(1.0, 1.2, inclusive="right"),
            df["candidate_pullback_any"],
        ],
        ["A", "B", "C", "D"],
        default="",
    )

    next_low = low.shift(-1)
    next_high = high.shift(-1)
    next_close = close.shift(-1)
    support_levels = {
        "anchor": df["breakout_anchor"],
        "ma10": df["next_ma10_est"],
        "ma20": df["next_ma20_est"],
    }
    touch_cols = []
    hold_cols = []
    for support, level in support_levels.items():
        candidate_col = f"candidate_pullback_{support}"
        touch_col = f"next_touch_{support}"
        hold_col = f"next_hold_{support}"
        df[touch_col] = (
            df[candidate_col]
            & (next_low <= level * 1.015)
            & (next_high >= level * 0.98)
        )
        df[hold_col] = df[touch_col] & (next_close >= level * 0.98)
        touch_cols.append(touch_col)
        hold_cols.append(hold_col)
    df["next_trigger_any"] = df[touch_cols].any(axis=1)
    df["next_hold_any"] = df[hold_cols].any(axis=1)
    return df


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="688257")
    parser.add_argument("--start", default=None)
    args = parser.parse_args()

    df = build_candidate_factors(args.code)
    end_date = df["date"].max()
    start_date = pd.Timestamp(args.start) if args.start else end_date - pd.DateOffset(years=1)
    recent = df[df["date"].between(start_date, end_date)].copy()
    candidates = recent[recent["candidate_pullback_any"]].copy()

    OUTPUT_DIR.mkdir(exist_ok=True)
    detail_path = OUTPUT_DIR / f"{args.code}_pullback_factor_detail.csv"
    candidate_path = OUTPUT_DIR / f"{args.code}_pullback_candidates.csv"
    recent.to_csv(detail_path, index=False, encoding="utf-8-sig")
    candidates.to_csv(candidate_path, index=False, encoding="utf-8-sig")

    print(
        f"code={args.code} range={recent['date'].min().date()}..{recent['date'].max().date()} "
        f"candidate_any={len(candidates)} priority_A={(candidates['pullback_candidate_priority'] == 'A').sum()}"
    )
    completed = candidates[candidates["date"] < end_date]
    print()
    print(
        completed.groupby("pullback_candidate_priority")
        .agg(
            candidates=("date", "size"),
            next_trigger_rate=("next_trigger_any", "mean"),
            next_hold_rate=("next_hold_any", "mean"),
        )
        .assign(
            next_trigger_rate=lambda x: (x["next_trigger_rate"] * 100).round(2),
            next_hold_rate=lambda x: (x["next_hold_rate"] * 100).round(2),
        )
        .to_string()
    )
    print()
    cols = [
        "date",
        "qfq_close",
        "breakout_type",
        "breakout_date",
        "breakout_anchor",
        "bars_since_breakout",
        "post_breakout_high",
        "drawdown_from_post_high",
        "next_ma10_est",
        "next_ma20_est",
        "gap_anchor",
        "gap_next_ma10",
        "gap_next_ma20",
        "adr10",
        "candidate_pullback_anchor",
        "candidate_pullback_ma10",
        "candidate_pullback_ma20",
        "candidate_support_count",
        "nearest_support_type",
        "nearest_support_reachability",
        "pullback_candidate_priority",
    ]
    print(candidates[cols].to_string(index=False))


if __name__ == "__main__":
    main()
