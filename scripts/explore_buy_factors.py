from __future__ import annotations

from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from scripts.backtest_buy_frameworks import (
        BACKTEST_START_DATE,
        FACTORS_PATH,
        SIGNALS_PATH,
        add_features,
        add_forward_metrics,
    )
except ModuleNotFoundError:
    from backtest_buy_frameworks import (
        BACKTEST_START_DATE,
        FACTORS_PATH,
        SIGNALS_PATH,
        add_features,
        add_forward_metrics,
    )


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "buy_factor_exploration"
SPLIT_DATE = pd.Timestamp("2025-08-13")
COOLDOWN_DAYS = 10
MIN_TOTAL_EVENTS = 200
MIN_PERIOD_EVENTS = 75


FACTOR_DESCRIPTIONS = {
    "above_ma9": "收盘价在MA9之上",
    "above_ma21": "收盘价在MA21之上",
    "ma9_gt_ma21": "MA9高于MA21",
    "ma9_rising3": "MA9较3日前上升",
    "ma21_rising3": "MA21较3日前上升",
    "ma21_rising5": "MA21较5日前上升",
    "bull_stack_9_21": "收盘价>MA9>MA21",
    "near_ma9_2": "收盘价距离MA9不超过2%",
    "near_ma21_2": "收盘价距离MA21不超过2%",
    "touch_reclaim_ma9": "日内回踩并收复MA9",
    "touch_reclaim_ma21": "日内回踩并收复MA21",
    "cross_ma9": "当日向上穿越MA9",
    "cross_ma21": "当日向上穿越MA21",
    "ma9_cross_ma21": "MA9当日向上穿越MA21",
    "ma_spread_le_2": "MA9与MA21距离不超过2%",
    "bull_tight_9_21": "MA9略高于MA21且距离不超过3%",
    "pullback_above_ma21": "距20日高点回撤3%-10%且守住MA21",
    "vol_ratio_le_08": "5日均量/20日均量不超过0.8",
    "vol_ratio_le_10": "5日均量/20日均量不超过1.0",
    "adr_contract": "ADR5低于ADR10",
    "close_loc_ge_65": "收盘位于日内振幅上部35%",
    "close_loc_ge_80": "收盘位于日内振幅上部20%",
    "dd20_3_10": "距20日高点回撤3%-10%",
    "dd20_le_3": "距20日高点不超过3%",
    "tight10_le_12": "前10日振幅不超过12%",
    "event_vol_1_25": "当日量为20日均量的1.0-2.5倍",
    "macd_positive": "MACD DIF为正",
    "macd_hist_rising2": "MACD柱连续两日改善",
    "rps20_ge_90": "RPS20不低于90",
    "rps50_ge_90": "RPS50不低于90",
    "rps20_ge_rps50": "RPS20不低于RPS50",
    "rps20_rising5": "RPS20较5日前上升",
    "rps50_rising5": "RPS50较5日前上升",
    "above_avwap": "收盘价在锚定VWAP之上",
    "near_avwap_3": "收盘价距离锚定VWAP不超过3%",
    "source_qsxg": "信号来源包含QSXG",
    "source_mrgc": "信号来源包含MRGC",
    "cap_rt": "当日换手率低于15%",
}


def add_exploration_features(df: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, stock in df.groupby("code", sort=False):
        stock = stock.sort_values("date").copy()
        close = stock["qfq_close"]
        low = stock["qfq_low"]

        stock["ma9"] = close.rolling(9, min_periods=9).mean()
        stock["ma21"] = close.rolling(21, min_periods=21).mean()
        stock["dev_ma9"] = close / stock["ma9"] - 1.0
        stock["dev_ma21"] = close / stock["ma21"] - 1.0
        stock["ma_spread_9_21"] = stock["ma9"] / stock["ma21"] - 1.0
        stock["ma9_rising3"] = stock["ma9"] > stock["ma9"].shift(3)
        stock["ma21_rising3"] = stock["ma21"] > stock["ma21"].shift(3)
        stock["ma21_rising5"] = stock["ma21"] > stock["ma21"].shift(5)
        stock["cross_ma9"] = (close >= stock["ma9"]) & (
            close.shift(1) < stock["ma9"].shift(1)
        )
        stock["cross_ma21"] = (close >= stock["ma21"]) & (
            close.shift(1) < stock["ma21"].shift(1)
        )
        stock["ma9_cross_ma21"] = (stock["ma9"] >= stock["ma21"]) & (
            stock["ma9"].shift(1) < stock["ma21"].shift(1)
        )
        stock["touch_reclaim_ma9"] = (
            (low <= stock["ma9"] * 1.01)
            & (close >= stock["ma9"])
            & (close <= stock["ma9"] * 1.04)
        )
        stock["touch_reclaim_ma21"] = (
            (low <= stock["ma21"] * 1.01)
            & (close >= stock["ma21"])
            & (close <= stock["ma21"] * 1.04)
        )
        stock["rps20_rising5"] = stock["rps_20"] > stock["rps_20"].shift(5)
        stock["rps50_rising5"] = stock["rps_50"] > stock["rps_50"].shift(5)
        frames.append(stock)
    return pd.concat(frames, ignore_index=True)


def build_factor_masks(df: pd.DataFrame) -> dict[str, np.ndarray]:
    close = df["qfq_close"]
    masks = {
        "above_ma9": close >= df["ma9"],
        "above_ma21": close >= df["ma21"],
        "ma9_gt_ma21": df["ma9"] >= df["ma21"],
        "ma9_rising3": df["ma9_rising3"],
        "ma21_rising3": df["ma21_rising3"],
        "ma21_rising5": df["ma21_rising5"],
        "bull_stack_9_21": (close >= df["ma9"]) & (df["ma9"] >= df["ma21"]),
        "near_ma9_2": df["dev_ma9"].abs() <= 0.02,
        "near_ma21_2": df["dev_ma21"].abs() <= 0.02,
        "touch_reclaim_ma9": df["touch_reclaim_ma9"],
        "touch_reclaim_ma21": df["touch_reclaim_ma21"],
        "cross_ma9": df["cross_ma9"],
        "cross_ma21": df["cross_ma21"],
        "ma9_cross_ma21": df["ma9_cross_ma21"],
        "ma_spread_le_2": df["ma_spread_9_21"].abs() <= 0.02,
        "bull_tight_9_21": df["ma_spread_9_21"].between(0.0, 0.03),
        "pullback_above_ma21": (
            df["current_dd20"].between(-0.10, -0.03) & (close >= df["ma21"])
        ),
        "vol_ratio_le_08": df["vol_ratio5_20"] <= 0.8,
        "vol_ratio_le_10": df["vol_ratio5_20"] <= 1.0,
        "adr_contract": df["adr5"] < df["adr10"],
        "close_loc_ge_65": df["close_location"] >= 0.65,
        "close_loc_ge_80": df["close_location"] >= 0.80,
        "dd20_3_10": df["current_dd20"].between(-0.10, -0.03),
        "dd20_le_3": df["current_dd20"] >= -0.03,
        "tight10_le_12": df["prior_tight10"] <= 0.12,
        "event_vol_1_25": df["event_vol_ratio20"].between(1.0, 2.5),
        "macd_positive": df["macd_dif"] > 0,
        "macd_hist_rising2": df["macd_hist_rising2"],
        "rps20_ge_90": df["rps_20"] >= 90,
        "rps50_ge_90": df["rps_50"] >= 90,
        "rps20_ge_rps50": df["rps_20"] >= df["rps_50"],
        "rps20_rising5": df["rps20_rising5"],
        "rps50_rising5": df["rps50_rising5"],
        "above_avwap": close >= df["avwap"],
        "near_avwap_3": df["dev_avwap"].abs() <= 0.03,
        "source_qsxg": df["signal_source"].fillna("").str.contains("QSXG"),
        "source_mrgc": df["signal_source"].fillna("").str.contains("MRGC"),
        "cap_rt": df["cap_rt"].fillna(False),
    }
    return {
        name: mask.fillna(False).to_numpy(dtype=bool)
        for name, mask in masks.items()
    }


def event_indices(
    trigger: np.ndarray,
    eligible: np.ndarray,
    same_stock_as_previous: np.ndarray,
    codes: np.ndarray,
    stock_days: np.ndarray,
) -> np.ndarray:
    previous = np.zeros(len(trigger), dtype=bool)
    previous[1:] = trigger[:-1] & same_stock_as_previous[1:]
    candidates = np.flatnonzero(trigger & ~previous & eligible)
    if len(candidates) == 0:
        return candidates

    kept: list[int] = []
    last_code = ""
    last_day = -10_000
    for index in candidates:
        code = codes[index]
        day = int(stock_days[index])
        if code != last_code or day - last_day >= COOLDOWN_DAYS:
            kept.append(int(index))
            last_code = code
            last_day = day
    return np.asarray(kept, dtype=int)


def wilson_interval(wins: int, observations: int, z: float = 1.96) -> tuple[float, float]:
    if observations == 0:
        return np.nan, np.nan
    probability = wins / observations
    denominator = 1.0 + z**2 / observations
    center = (probability + z**2 / (2.0 * observations)) / denominator
    margin = (
        z
        * np.sqrt(
            probability * (1.0 - probability) / observations
            + z**2 / (4.0 * observations**2)
        )
        / denominator
    )
    return (center - margin) * 100.0, (center + margin) * 100.0


def period_metrics(
    df: pd.DataFrame,
    indices: np.ndarray,
    period: str,
) -> dict[str, object]:
    sample = df.iloc[indices]
    if period == "early":
        sample = sample[sample["date"] < SPLIT_DATE]
    elif period == "recent":
        sample = sample[sample["date"] >= SPLIT_DATE]

    row: dict[str, object] = {"period": period, "events": len(sample)}
    for horizon in [10, 20]:
        returns = sample[f"ret_{horizon}d"].dropna()
        wins = int((returns > 0).sum())
        ci_low, ci_high = wilson_interval(wins, len(returns))
        row[f"{horizon}d_n"] = len(returns)
        row[f"{horizon}d_win_pct"] = wins / len(returns) * 100 if len(returns) else np.nan
        row[f"{horizon}d_win_ci_low_pct"] = ci_low
        row[f"{horizon}d_win_ci_high_pct"] = ci_high
        row[f"{horizon}d_median_pct"] = returns.median() * 100
        row[f"{horizon}d_mean_pct"] = returns.mean() * 100
    return row


def evaluate_trigger(
    df: pd.DataFrame,
    trigger: np.ndarray,
    eligible: np.ndarray,
    same_stock_as_previous: np.ndarray,
    codes: np.ndarray,
    stock_days: np.ndarray,
    factor_1: str,
    factor_2: str = "",
) -> list[dict[str, object]]:
    indices = event_indices(
        trigger, eligible, same_stock_as_previous, codes, stock_days
    )
    rows = []
    for period in ["all", "early", "recent"]:
        row = period_metrics(df, indices, period)
        row["factor_1"] = factor_1
        row["factor_2"] = factor_2
        rows.append(row)
    return rows


def wide_results(period_results: pd.DataFrame) -> pd.DataFrame:
    metrics = [
        "events",
        "10d_n",
        "10d_win_pct",
        "10d_win_ci_low_pct",
        "10d_win_ci_high_pct",
        "10d_median_pct",
        "10d_mean_pct",
        "20d_n",
        "20d_win_pct",
        "20d_win_ci_low_pct",
        "20d_win_ci_high_pct",
        "20d_median_pct",
        "20d_mean_pct",
    ]
    wide = period_results.pivot(
        index=["factor_1", "factor_2"],
        columns="period",
        values=metrics,
    )
    wide.columns = [f"{period}_{metric}" for metric, period in wide.columns]
    wide = wide.reset_index()
    wide["description_1"] = wide["factor_1"].map(FACTOR_DESCRIPTIONS).fillna(
        "最终信号首次触发"
    )
    wide["description_2"] = wide["factor_2"].map(FACTOR_DESCRIPTIONS).fillna("")
    wide["qualified"] = (
        (wide["all_events"] >= MIN_TOTAL_EVENTS)
        & (wide["early_20d_n"] >= MIN_PERIOD_EVENTS)
        & (wide["recent_20d_n"] >= MIN_PERIOD_EVENTS)
    )
    wide["robust_win_score"] = (
        wide[
            [
                "early_10d_win_pct",
                "recent_10d_win_pct",
                "early_20d_win_pct",
                "recent_20d_win_pct",
            ]
        ]
        .min(axis=1)
        .round(4)
    )
    wide["avg_win_score"] = (
        wide[
            [
                "all_10d_win_pct",
                "all_20d_win_pct",
                "early_10d_win_pct",
                "early_20d_win_pct",
                "recent_10d_win_pct",
                "recent_20d_win_pct",
            ]
        ]
        .mean(axis=1)
        .round(4)
    )
    wide["train_win_score"] = wide[
        ["early_10d_win_pct", "early_20d_win_pct"]
    ].min(axis=1)
    wide["recent_both_above_50"] = (
        (wide["recent_10d_win_pct"] > 50.0)
        & (wide["recent_20d_win_pct"] > 50.0)
    )
    return wide.sort_values(
        ["qualified", "robust_win_score", "avg_win_score", "all_events"],
        ascending=[False, False, False, False],
    ).reset_index(drop=True)


def write_report(results: pd.DataFrame, start_date: pd.Timestamp, end_date: pd.Timestamp) -> None:
    baseline = results[
        (results["factor_1"] == "baseline") & (results["factor_2"] == "")
    ].iloc[0]
    qualified = results[
        results["qualified"] & (results["factor_1"] != "baseline")
    ].copy()
    improving = qualified[
        (qualified["all_10d_win_pct"] > baseline["all_10d_win_pct"])
        & (qualified["all_20d_win_pct"] > baseline["all_20d_win_pct"])
        & (qualified["early_10d_win_pct"] > baseline["early_10d_win_pct"])
        & (qualified["recent_10d_win_pct"] > baseline["recent_10d_win_pct"])
        & (qualified["early_20d_win_pct"] > baseline["early_20d_win_pct"])
        & (qualified["recent_20d_win_pct"] > baseline["recent_20d_win_pct"])
    ].head(20)

    columns = [
        "factor_1",
        "factor_2",
        "all_events",
        "all_10d_win_pct",
        "all_10d_median_pct",
        "all_20d_win_pct",
        "all_20d_median_pct",
        "early_10d_win_pct",
        "recent_10d_win_pct",
        "early_20d_win_pct",
        "recent_20d_win_pct",
    ]
    display = improving[columns].copy()
    for column in columns[3:]:
        display[column] = display[column].map(lambda value: f"{value:.2f}")
    table = display.to_markdown(index=False)
    train_selected = results[
        results["qualified"] & (results["factor_1"] != "baseline")
    ].sort_values(
        ["train_win_score", "early_20d_n"],
        ascending=[False, False],
    ).head(20)
    validation_columns = [
        "factor_1",
        "factor_2",
        "early_20d_n",
        "early_10d_win_pct",
        "early_20d_win_pct",
        "recent_20d_n",
        "recent_10d_win_pct",
        "recent_20d_win_pct",
        "recent_10d_median_pct",
        "recent_20d_median_pct",
    ]
    validation_display = train_selected[validation_columns].copy()
    for column in validation_columns[3:]:
        validation_display[column] = validation_display[column].map(
            lambda value: f"{value:.2f}"
        )
    validation_table = validation_display.to_markdown(index=False)

    report = f"""# Final Signal 买点因子探索

- 回测区间：{start_date:%Y-%m-%d} 至 {end_date:%Y-%m-%d}
- 入场：信号日收盘确认，下一交易日开盘
- 去重：同股票同条件10个交易日冷却
- 稳定性分段：早期截至 {SPLIT_DATE - pd.Timedelta(days=1):%Y-%m-%d}，近期自 {SPLIT_DATE:%Y-%m-%d}
- 合格样本：总事件不少于 {MIN_TOTAL_EVENTS}，前后期各不少于 {MIN_PERIOD_EVENTS}
- 基准：final_signal 首次触发

## 基准

- 事件数：{int(baseline['all_events'])}
- 10日胜率：{baseline['all_10d_win_pct']:.2f}%，中位收益：{baseline['all_10d_median_pct']:.2f}%
- 20日胜率：{baseline['all_20d_win_pct']:.2f}%，中位收益：{baseline['all_20d_median_pct']:.2f}%

## 同时改善10日和20日胜率的稳健候选

{table}

## 仅用早期样本筛选后的近期验证

{validation_table}

## 说明

候选排序优先使用前后期四项胜率中的最低值，而不是全样本最高胜率。
结果仍存在当前基础股票池被历史回溯使用的幸存者偏差，并未模拟涨停无法成交、停牌及滑点。
"""
    (OUTPUT_DIR / "report.md").write_text(report, encoding="utf-8")


def threshold_sensitivity_results(
    featured: pd.DataFrame,
    final: np.ndarray,
    masks: dict[str, np.ndarray],
    eligible: np.ndarray,
    same_stock_as_previous: np.ndarray,
    codes: np.ndarray,
    stock_days: np.ndarray,
) -> pd.DataFrame:
    specifications: list[tuple[str, float, np.ndarray]] = []
    for threshold in [85.0, 88.0, 90.0, 92.0, 95.0]:
        specifications.append(
            (
                "cross_ma21_rps20",
                threshold,
                masks["cross_ma21"]
                & (featured["rps_20"].fillna(0).to_numpy() >= threshold),
            )
        )
    for drawdown_limit in [0.01, 0.02, 0.03, 0.05, 0.08]:
        near_high = (
            featured["current_dd20"].fillna(-1).to_numpy() >= -drawdown_limit
        )
        specifications.append(
            (
                "touch_reclaim_ma9_near_high",
                drawdown_limit,
                masks["touch_reclaim_ma9"] & near_high,
            )
        )
        specifications.append(
            (
                "cross_ma9_near_high",
                drawdown_limit,
                masks["cross_ma9"] & near_high,
            )
        )
    for tightness_limit in [0.08, 0.10, 0.12, 0.15, 0.18]:
        tight = (
            featured["prior_tight10"].fillna(np.inf).to_numpy()
            <= tightness_limit
        )
        specifications.append(("tight10", tightness_limit, tight))
        specifications.append(
            (
                "bull_stack_tight10",
                tightness_limit,
                masks["bull_stack_9_21"] & tight,
            )
        )

    rows = []
    for family, parameter, mask in specifications:
        evaluated = evaluate_trigger(
            featured,
            final & mask,
            eligible,
            same_stock_as_previous,
            codes,
            stock_days,
            family,
            f"{parameter:.4f}",
        )
        for row in evaluated:
            row["family"] = family
            row["parameter"] = parameter
            rows.append(row)
    period_results = pd.DataFrame(rows)
    wide = wide_results(period_results)
    wide["family"] = wide["factor_1"]
    wide["parameter"] = pd.to_numeric(wide["factor_2"])
    return wide.sort_values(["family", "parameter"]).reset_index(drop=True)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    factors = pd.read_parquet(FACTORS_PATH)
    signals = pd.read_parquet(SIGNALS_PATH)
    factors["date"] = pd.to_datetime(factors["date"])
    signals["date"] = pd.to_datetime(signals["date"])
    signal_columns = [
        "code",
        "date",
        "final_signal",
        "signal_source",
        "is_base_stock",
        "adr5",
        "adr10",
    ]
    merged = factors.merge(
        signals[signal_columns],
        on=["code", "date"],
        how="inner",
        suffixes=("", "_signal"),
    )
    featured = add_features(merged)
    featured = add_exploration_features(featured)
    featured = add_forward_metrics(featured)
    featured = featured.sort_values(["code", "date"]).reset_index(drop=True)

    codes = featured["code"].astype(str).to_numpy()
    stock_days = featured["stock_day_number"].to_numpy()
    eligible = (
        (featured["stock_day_number"] >= 60)
        & (featured["date"] >= BACKTEST_START_DATE)
    ).to_numpy(dtype=bool)
    same_stock_as_previous = np.zeros(len(featured), dtype=bool)
    same_stock_as_previous[1:] = codes[1:] == codes[:-1]
    final = featured["final_signal"].fillna(False).to_numpy(dtype=bool)
    masks = build_factor_masks(featured)

    rows = evaluate_trigger(
        featured,
        final,
        eligible,
        same_stock_as_previous,
        codes,
        stock_days,
        "baseline",
    )
    for name, mask in masks.items():
        rows.extend(
            evaluate_trigger(
                featured,
                final & mask,
                eligible,
                same_stock_as_previous,
                codes,
                stock_days,
                name,
            )
        )
    for first, second in combinations(masks, 2):
        rows.extend(
            evaluate_trigger(
                featured,
                final & masks[first] & masks[second],
                eligible,
                same_stock_as_previous,
                codes,
                stock_days,
                first,
                second,
            )
        )

    period_results = pd.DataFrame(rows)
    results = wide_results(period_results)
    singles = results[results["factor_2"] == ""].copy()
    pairs = results[results["factor_2"] != ""].copy()
    qualified = results[results["qualified"]].copy()
    train_validation = qualified[
        qualified["factor_1"] != "baseline"
    ].sort_values(
        ["train_win_score", "early_20d_n"],
        ascending=[False, False],
    )
    threshold_sensitivity = threshold_sensitivity_results(
        featured,
        final,
        masks,
        eligible,
        same_stock_as_previous,
        codes,
        stock_days,
    )

    period_results.to_csv(
        OUTPUT_DIR / "period_results.csv", index=False, encoding="utf-8-sig"
    )
    singles.to_csv(
        OUTPUT_DIR / "single_factors.csv", index=False, encoding="utf-8-sig"
    )
    pairs.to_csv(
        OUTPUT_DIR / "factor_pairs.csv", index=False, encoding="utf-8-sig"
    )
    qualified.to_csv(
        OUTPUT_DIR / "qualified_rankings.csv", index=False, encoding="utf-8-sig"
    )
    train_validation.to_csv(
        OUTPUT_DIR / "train_selected_validation.csv",
        index=False,
        encoding="utf-8-sig",
    )
    threshold_sensitivity.to_csv(
        OUTPUT_DIR / "threshold_sensitivity.csv",
        index=False,
        encoding="utf-8-sig",
    )
    write_report(
        results,
        pd.to_datetime(featured.loc[eligible, "date"]).min(),
        pd.to_datetime(featured.loc[eligible, "date"]).max(),
    )

    print(
        qualified[
            [
                "factor_1",
                "factor_2",
                "all_events",
                "all_10d_win_pct",
                "all_20d_win_pct",
                "early_10d_win_pct",
                "recent_10d_win_pct",
                "early_20d_win_pct",
                "recent_20d_win_pct",
                "robust_win_score",
            ]
        ]
        .head(25)
        .round(2)
        .to_string(index=False)
    )
    print(
        f"factor exploration finished: rows={len(featured)}, "
        f"candidates={len(results)}, qualified={len(qualified)}, output={OUTPUT_DIR}"
    )


if __name__ == "__main__":
    main()
