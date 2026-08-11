from __future__ import annotations

from dataclasses import dataclass
from itertools import product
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
        summarize,
    )
    from scripts.explore_buy_factors import (
        SPLIT_DATE,
        add_exploration_features,
        event_indices,
        wilson_interval,
    )
except ModuleNotFoundError:
    from backtest_buy_frameworks import (
        BACKTEST_START_DATE,
        FACTORS_PATH,
        SIGNALS_PATH,
        add_features,
        add_forward_metrics,
        summarize,
    )
    from explore_buy_factors import (
        SPLIT_DATE,
        add_exploration_features,
        event_indices,
        wilson_interval,
    )


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "pre_breakout_exploration"


@dataclass(frozen=True)
class Rule:
    rps20: float
    rps50: float
    close_gap: float
    high_gap: float
    tight10: float
    trend: int
    vol5: float = np.inf
    event_vol: float = np.inf
    close_location: float = 0.0

    @property
    def name(self) -> str:
        return (
            f"r20_{self.rps20:g}_r50_{self.rps50:g}"
            f"_cg_{self.close_gap:.3f}_hg_{self.high_gap:.3f}"
            f"_tight_{self.tight10:.2f}_trend_{self.trend}"
            f"_v5_{self.vol5:.2f}_ev_{self.event_vol:.2f}"
            f"_loc_{self.close_location:.2f}"
        )


def breakout_state(df: pd.DataFrame) -> pd.Series:
    return (
        df["final_signal"].fillna(False)
        & (df["macd_dif"] > 0)
        & (df["rps_20"] >= 90)
        & (df["rps_50"] >= 90)
        & (df["qfq_close"] > df["prior_high20"])
        & df["event_vol_ratio20"].between(1.0, 2.5)
        & (df["close_location"] >= 0.65)
        & (df["prior_tight10"] <= 0.15)
    )


def add_targets(df: pd.DataFrame) -> pd.DataFrame:
    out = df.sort_values(["code", "date"]).copy()
    state = breakout_state(out)
    previous = state.groupby(out["code"]).shift(1).fillna(False).astype(bool)
    out["breakout_event"] = state & ~previous
    grouped = out.groupby("code", sort=False)["breakout_event"]
    out["target_next1"] = grouped.shift(-1).fillna(False).astype(bool)
    out["target_next3"] = pd.concat(
        [
            grouped.shift(-offset).fillna(False).astype(bool)
            for offset in [1, 2, 3]
        ],
        axis=1,
    ).any(axis=1)
    return out


def rule_mask(df: pd.DataFrame, rule: Rule) -> np.ndarray:
    resistance = df["prior_high20"]
    close_gap = df["qfq_close"] / resistance - 1.0
    high_gap = df["qfq_high"] / resistance - 1.0
    base = (
        df["final_signal"].fillna(False)
        & (df["macd_dif"] > 0)
        & close_gap.between(-rule.close_gap, 0.0)
        & (high_gap >= -rule.high_gap)
        & (df["rps_20"] >= rule.rps20)
        & (df["rps_50"] >= rule.rps50)
        & (df["prior_tight10"] <= rule.tight10)
        & (df["vol_ratio5_20"] <= rule.vol5)
        & (df["event_vol_ratio20"] <= rule.event_vol)
        & (df["close_location"] >= rule.close_location)
    )
    if rule.trend >= 1:
        base &= df["qfq_close"] >= df["ma9"]
    if rule.trend >= 2:
        base &= df["ma9"] >= df["ma21"]
    return base.fillna(False).to_numpy(dtype=bool)


def relaxed_pre_breakout_mask(df: pd.DataFrame) -> np.ndarray:
    tolerance = 1e-12
    resistance = df["prior_high20"]
    close_gap = df["qfq_close"] / resistance - 1.0
    close_to_ma9 = df["qfq_close"] / df["ma9"] - 1.0
    ma9_to_ma21 = df["ma9"] / df["ma21"] - 1.0
    mask = (
        df["final_signal"].fillna(False)
        & (df["macd_dif"] > 0)
        & (df["rps_20"] >= 88)
        & (df["rps_50"] >= 88)
        & (close_to_ma9.abs() <= 0.03 + tolerance)
        & (ma9_to_ma21.abs() <= 0.03 + tolerance)
        & close_gap.between(-0.05, 0.0)
        & (df["prior_tight10"] <= 0.15)
        & (df["close_location"] >= 0.55)
    )
    return mask.fillna(False).to_numpy(dtype=bool)


def prediction_metrics(
    df: pd.DataFrame,
    mask: np.ndarray,
    period_mask: np.ndarray,
    label: str,
) -> dict[str, object]:
    selected = mask & period_mask
    target1 = df["target_next1"].to_numpy(dtype=bool)
    target3 = df["target_next3"].to_numpy(dtype=bool)
    predicted = int(selected.sum())
    total1 = int((target1 & period_mask).sum())
    total3 = int((target3 & period_mask).sum())
    hit1 = int((selected & target1).sum())
    hit3 = int((selected & target3).sum())
    ci1_low, ci1_high = wilson_interval(hit1, predicted)
    return {
        "period": label,
        "predicted": predicted,
        "target_next1": total1,
        "target_next3": total3,
        "hit_next1": hit1,
        "precision_next1_pct": hit1 / predicted * 100 if predicted else np.nan,
        "precision_next1_ci_low_pct": ci1_low,
        "precision_next1_ci_high_pct": ci1_high,
        "recall_next1_pct": hit1 / total1 * 100 if total1 else np.nan,
        "hit_next3": hit3,
        "precision_next3_pct": hit3 / predicted * 100 if predicted else np.nan,
        "recall_next3_pct": hit3 / total3 * 100 if total3 else np.nan,
    }


def evaluate_rule(
    df: pd.DataFrame,
    rule: Rule,
    eligible: np.ndarray,
    early: np.ndarray,
    recent: np.ndarray,
) -> tuple[list[dict[str, object]], np.ndarray]:
    mask = rule_mask(df, rule) & eligible
    rows = []
    for label, period in [
        ("all", eligible),
        ("early", early),
        ("recent", recent),
    ]:
        row = prediction_metrics(df, mask, period, label)
        row.update(rule.__dict__)
        row["rule"] = rule.name
        rows.append(row)
    return rows, mask


def train_score(row: dict[str, object]) -> tuple[float, float, int]:
    precision = float(row["precision_next1_pct"])
    recall = float(row["recall_next1_pct"])
    predicted = int(row["predicted"])
    if predicted < 30 or np.isnan(precision):
        return (-np.inf, -np.inf, predicted)
    return (
        float(row["precision_next1_ci_low_pct"]),
        precision + 0.20 * recall,
        predicted,
    )


def search_rules(
    df: pd.DataFrame,
    eligible: np.ndarray,
    early: np.ndarray,
    recent: np.ndarray,
) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    core_rules = [
        Rule(*values)
        for values in product(
            [80.0, 85.0, 88.0, 90.0],
            [80.0, 85.0, 88.0, 90.0],
            [0.01, 0.02, 0.03, 0.05],
            [0.00, 0.01, 0.02],
            [0.10, 0.12, 0.15, 0.18],
            [0, 1, 2],
        )
    ]
    core_results: list[tuple[tuple[float, float, int], Rule]] = []
    for rule in core_rules:
        mask = rule_mask(df, rule) & eligible
        metrics = prediction_metrics(df, mask, early, "early")
        core_results.append((train_score(metrics), rule))
    core_results.sort(key=lambda item: item[0], reverse=True)

    unique_cores: list[Rule] = []
    seen: set[tuple[float, ...]] = set()
    for _, rule in core_results:
        key = (
            rule.rps20,
            rule.rps50,
            rule.close_gap,
            rule.high_gap,
            rule.tight10,
            rule.trend,
        )
        if key in seen:
            continue
        seen.add(key)
        unique_cores.append(rule)
        if len(unique_cores) >= 40:
            break

    refined_rules = []
    for core in unique_cores:
        for vol5, event_vol, close_location in product(
            [0.80, 1.00, 1.20, np.inf],
            [1.00, 1.20, 1.50, np.inf],
            [0.55, 0.65, 0.75],
        ):
            refined_rules.append(
                Rule(
                    core.rps20,
                    core.rps50,
                    core.close_gap,
                    core.high_gap,
                    core.tight10,
                    core.trend,
                    vol5,
                    event_vol,
                    close_location,
                )
            )

    all_rows: list[dict[str, object]] = []
    masks: dict[str, np.ndarray] = {}
    for rule in refined_rules:
        rows, mask = evaluate_rule(df, rule, eligible, early, recent)
        all_rows.extend(rows)
        masks[rule.name] = mask
    results = pd.DataFrame(all_rows)
    return results, masks


def wide_results(results: pd.DataFrame) -> pd.DataFrame:
    value_columns = [
        "predicted",
        "target_next1",
        "hit_next1",
        "precision_next1_pct",
        "precision_next1_ci_low_pct",
        "precision_next1_ci_high_pct",
        "recall_next1_pct",
        "hit_next3",
        "precision_next3_pct",
        "recall_next3_pct",
    ]
    parameters = [
        "rule",
        "rps20",
        "rps50",
        "close_gap",
        "high_gap",
        "tight10",
        "trend",
        "vol5",
        "event_vol",
        "close_location",
    ]
    wide = results.pivot(index=parameters, columns="period", values=value_columns)
    wide.columns = [f"{period}_{metric}" for metric, period in wide.columns]
    wide = wide.reset_index()
    wide["train_score"] = (
        wide["early_precision_next1_ci_low_pct"]
        + 0.20 * wide["early_recall_next1_pct"]
    )
    return wide.sort_values(
        ["train_score", "early_predicted"],
        ascending=[False, False],
    ).reset_index(drop=True)


def trading_metrics(
    df: pd.DataFrame,
    mask: np.ndarray,
    label: str,
    eligible: np.ndarray,
) -> dict[str, object]:
    codes = df["code"].astype(str).to_numpy()
    days = df["stock_day_number"].to_numpy()
    same_stock = np.zeros(len(df), dtype=bool)
    same_stock[1:] = codes[1:] == codes[:-1]
    indices = event_indices(mask, eligible, same_stock, codes, days)
    sample = df.iloc[indices]
    row = summarize(sample, label)
    row["next1_breakout_pct"] = sample["target_next1"].mean() * 100
    row["next3_breakout_pct"] = sample["target_next3"].mean() * 100
    return row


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
    featured = add_targets(featured)
    featured = featured.sort_values(["code", "date"]).reset_index(drop=True)

    eligible = (
        (featured["stock_day_number"] >= 60)
        & (featured["date"] >= BACKTEST_START_DATE)
    ).to_numpy(dtype=bool)
    early = eligible & (featured["date"] < SPLIT_DATE).to_numpy(dtype=bool)
    recent = eligible & (featured["date"] >= SPLIT_DATE).to_numpy(dtype=bool)

    base_candidate = (
        featured["final_signal"].fillna(False)
        & (featured["macd_dif"] > 0)
        & (featured["qfq_close"] <= featured["prior_high20"])
        & (
            featured["qfq_close"] / featured["prior_high20"] - 1.0
            >= -0.08
        )
    ).fillna(False).to_numpy(dtype=bool)
    baseline_rows = []
    for label, period in [("all", eligible), ("early", early), ("recent", recent)]:
        row = prediction_metrics(
            featured,
            base_candidate & eligible,
            period,
            label,
        )
        row["rule"] = "broad_pre_breakout_base"
        baseline_rows.append(row)

    results, masks = search_rules(featured, eligible, early, recent)
    wide = wide_results(results)
    validated = wide[
        (wide["early_predicted"] >= 30)
        & (wide["recent_predicted"] >= 20)
        & (wide["recent_precision_next1_pct"] > 0)
    ].copy()
    validated["validation_ratio"] = (
        validated["recent_precision_next1_pct"]
        / validated["early_precision_next1_pct"]
    )
    validated = validated.sort_values(
        [
            "early_precision_next1_ci_low_pct",
            "recent_precision_next1_pct",
            "early_recall_next1_pct",
        ],
        ascending=False,
    ).reset_index(drop=True)

    selected = validated[
        validated["validation_ratio"].between(0.60, 1.60)
    ].head(5)
    trade_rows = []
    for rank, row in selected.iterrows():
        label = f"pre_breakout_{rank + 1}"
        trade_rows.append(
            trading_metrics(featured, masks[row["rule"]], label, eligible)
        )
    current_breakout = featured["breakout_event"].to_numpy(dtype=bool)
    trade_rows.append(
        trading_metrics(featured, current_breakout, "current_breakout", eligible)
    )
    trades = pd.DataFrame(trade_rows)

    latest_date = featured["date"].max()
    latest_rows = []
    for rank, row in selected.iterrows():
        mask = masks[row["rule"]]
        sample = featured[
            mask & (featured["date"] == latest_date).to_numpy(dtype=bool)
        ].copy()
        if sample.empty:
            continue
        sample["rule_rank"] = rank + 1
        sample["rule"] = row["rule"]
        latest_rows.append(sample)
    latest = (
        pd.concat(latest_rows, ignore_index=True)
        if latest_rows
        else pd.DataFrame()
    )

    pd.DataFrame(baseline_rows).to_csv(
        OUTPUT_DIR / "baseline_prediction.csv",
        index=False,
        encoding="utf-8-sig",
    )
    results.to_csv(
        OUTPUT_DIR / "all_rule_period_results.csv",
        index=False,
        encoding="utf-8-sig",
    )
    wide.to_csv(
        OUTPUT_DIR / "train_rankings.csv",
        index=False,
        encoding="utf-8-sig",
    )
    validated.to_csv(
        OUTPUT_DIR / "validated_rankings.csv",
        index=False,
        encoding="utf-8-sig",
    )
    selected.to_csv(
        OUTPUT_DIR / "selected_rules.csv",
        index=False,
        encoding="utf-8-sig",
    )
    trades.to_csv(
        OUTPUT_DIR / "trading_comparison.csv",
        index=False,
        encoding="utf-8-sig",
    )
    if not latest.empty:
        latest[
            [
                "date",
                "code",
                "name",
                "signal_source",
                "qfq_close",
                "rps_20",
                "rps_50",
                "prior_tight10",
                "vol_ratio5_20",
                "event_vol_ratio20",
                "close_location",
                "rule_rank",
                "rule",
            ]
        ].to_csv(
            OUTPUT_DIR / "latest_candidates.csv",
            index=False,
            encoding="utf-8-sig",
        )

    show_columns = [
        "rps20",
        "rps50",
        "close_gap",
        "high_gap",
        "tight10",
        "trend",
        "vol5",
        "event_vol",
        "close_location",
        "early_predicted",
        "early_precision_next1_pct",
        "early_recall_next1_pct",
        "recent_predicted",
        "recent_precision_next1_pct",
        "recent_recall_next1_pct",
        "recent_precision_next3_pct",
    ]
    print("BASELINE")
    print(pd.DataFrame(baseline_rows).round(2).to_string(index=False))
    print("\nSELECTED RULES")
    print(selected[show_columns].round(2).to_string(index=False))
    print("\nTRADING")
    print(
        trades[
            [
                "framework",
                "events",
                "next1_breakout_pct",
                "next3_breakout_pct",
                "10d_win_pct",
                "10d_median_pct",
                "20d_win_pct",
                "20d_median_pct",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )
    print(
        f"pre-breakout exploration finished: rules={len(wide)}, "
        f"latest_candidates={len(latest)}, output={OUTPUT_DIR}"
    )


if __name__ == "__main__":
    main()
