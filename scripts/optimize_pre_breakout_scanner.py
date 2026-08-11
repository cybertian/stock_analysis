from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
import seaborn as sns

try:
    from scripts.backtest_buy_frameworks import (
        BACKTEST_START_DATE,
        FACTORS_PATH,
        SIGNALS_PATH,
        add_features,
        add_forward_metrics,
        summarize,
    )
    from scripts.explore_buy_factors import add_exploration_features, event_indices
    from scripts.explore_pre_breakout import add_targets
except ModuleNotFoundError:
    from backtest_buy_frameworks import (
        BACKTEST_START_DATE,
        FACTORS_PATH,
        SIGNALS_PATH,
        add_features,
        add_forward_metrics,
        summarize,
    )
    from explore_buy_factors import add_exploration_features, event_indices
    from explore_pre_breakout import add_targets


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "pre_breakout_scanner"
TUNE_START_DATE = pd.Timestamp("2025-05-01")
VALIDATION_START_DATE = pd.Timestamp("2025-08-13")
TOP_NS = [3, 5, 8, 10, 15, 20, 30]
LATEST_TOP_N = 48


FEATURE_COLUMNS = [
    "rps_20",
    "rps_30",
    "rps_50",
    "rps_120",
    "rps_250",
    "signal_score",
    "source_qsxg",
    "source_mrgc",
    "gap_close_high20",
    "gap_high_high20",
    "above_high20",
    "close_location",
    "prior_tight10",
    "vol_ratio5_20_log",
    "event_vol_ratio20_log",
    "dev_ma9",
    "dev_ma21",
    "ma9_ma21_gap",
    "dev_ma10",
    "dev_ma20",
    "dev_avwap",
    "macd_dif_pct",
    "macd_hist_pct",
    "macd_hist_rising2_num",
    "adr5",
    "adr10",
    "adr_ratio",
    "current_dd20",
    "current_dd60",
    "ret_1",
    "ret_3",
    "ret_5",
    "ret_10",
    "range_5",
    "range_10",
    "hhv_high_20_bars",
    "turnover_rate",
]


@dataclass
class RidgeRanker:
    feature_names: list[str]
    median: np.ndarray
    mean: np.ndarray
    scale: np.ndarray
    beta: np.ndarray

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        values = frame[self.feature_names].to_numpy(dtype=float)
        values = np.where(np.isfinite(values), values, self.median)
        standardized = (values - self.mean) / self.scale
        design = np.column_stack([np.ones(len(standardized)), standardized])
        return design @ self.beta

    def coefficients(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "feature": self.feature_names,
                "standardized_coefficient": self.beta[1:],
            }
        ).sort_values("standardized_coefficient", ascending=False)


def add_scanner_features(df: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, stock in df.groupby("code", sort=False):
        stock = stock.sort_values("date").copy()
        close = stock["qfq_close"]
        high = stock["qfq_high"]
        low = stock["qfq_low"]
        prior_high20 = stock["prior_high20"]

        stock["source_qsxg"] = (
            stock["signal_source"].fillna("").str.contains("QSXG").astype(float)
        )
        stock["source_mrgc"] = (
            stock["signal_source"].fillna("").str.contains("MRGC").astype(float)
        )
        stock["gap_close_high20"] = close / prior_high20 - 1.0
        stock["gap_high_high20"] = high / prior_high20 - 1.0
        stock["above_high20"] = (close > prior_high20).astype(float)
        stock["vol_ratio5_20_log"] = np.log(
            stock["vol_ratio5_20"].clip(0.05, 20.0)
        )
        stock["event_vol_ratio20_log"] = np.log(
            stock["event_vol_ratio20"].clip(0.05, 20.0)
        )
        stock["ma9_ma21_gap"] = stock["ma9"] / stock["ma21"] - 1.0
        stock["macd_dif_pct"] = stock["macd_dif"] / close
        stock["macd_hist_pct"] = stock["macd_hist"] / close
        stock["macd_hist_rising2_num"] = stock["macd_hist_rising2"].astype(float)
        stock["adr_ratio"] = stock["adr5"] / stock["adr10"].replace(0, np.nan)
        for days in [1, 3, 5, 10]:
            stock[f"ret_{days}"] = close / close.shift(days) - 1.0
        stock["range_5"] = (
            high.rolling(5, min_periods=5).max()
            / low.rolling(5, min_periods=5).min()
            - 1.0
        )
        stock["range_10"] = (
            high.rolling(10, min_periods=10).max()
            / low.rolling(10, min_periods=10).min()
            - 1.0
        )
        stock["has_next1"] = stock["date"].shift(-1).notna()
        stock["has_next3"] = stock["date"].shift(-3).notna()
        frames.append(stock)
    out = pd.concat(frames, ignore_index=True)
    for column in [
        "gap_close_high20",
        "gap_high_high20",
        "prior_tight10",
        "dev_ma9",
        "dev_ma21",
        "ma9_ma21_gap",
        "dev_ma10",
        "dev_ma20",
        "dev_avwap",
        "macd_dif_pct",
        "macd_hist_pct",
        "adr_ratio",
        "current_dd20",
        "current_dd60",
        "ret_1",
        "ret_3",
        "ret_5",
        "ret_10",
        "range_5",
        "range_10",
        "turnover_rate",
    ]:
        out[column] = out[column].clip(
            out[column].quantile(0.005),
            out[column].quantile(0.995),
        )
    return out


def fit_ridge_ranker(
    frame: pd.DataFrame,
    target: str,
    l2: float,
    positive_weight: float,
) -> RidgeRanker:
    values = frame[FEATURE_COLUMNS].to_numpy(dtype=float)
    finite_values = np.where(np.isfinite(values), values, np.nan)
    median = np.nanmedian(finite_values, axis=0)
    values = np.where(np.isfinite(values), values, median)
    mean = values.mean(axis=0)
    scale = values.std(axis=0)
    scale = np.where(scale > 1e-8, scale, 1.0)
    standardized = (values - mean) / scale
    design = np.column_stack([np.ones(len(standardized)), standardized])

    response = frame[target].to_numpy(dtype=float)
    weights = np.where(response > 0, positive_weight, 1.0)
    weighted_design = design * np.sqrt(weights)[:, None]
    weighted_response = response * np.sqrt(weights)
    penalty = np.eye(design.shape[1]) * l2
    penalty[0, 0] = 0.0
    beta = np.linalg.solve(
        weighted_design.T @ weighted_design + penalty,
        weighted_design.T @ weighted_response,
    )
    return RidgeRanker(FEATURE_COLUMNS, median, mean, scale, beta)


def select_daily_top_n(
    frame: pd.DataFrame,
    score: np.ndarray,
    mask: np.ndarray,
    top_n: int,
) -> np.ndarray:
    candidate = frame.loc[mask, ["date", "code"]].copy()
    candidate["_row"] = np.flatnonzero(mask)
    candidate["_score"] = score[mask]
    candidate = candidate.sort_values(
        ["date", "_score", "code"],
        ascending=[True, False, True],
    )
    selected_rows = candidate.groupby("date", sort=False).head(top_n)["_row"]
    selected = np.zeros(len(frame), dtype=bool)
    selected[selected_rows.to_numpy(dtype=int)] = True
    return selected


def feasible_next_day_breakout_mask(frame: pd.DataFrame) -> np.ndarray:
    codes = frame["code"].astype(str)
    daily_limit = np.where(
        codes.str.startswith(("300", "301", "688")),
        0.205,
        0.105,
    )
    resistance = frame["prior_high20"].to_numpy(dtype=float)
    close = frame["qfq_close"].to_numpy(dtype=float)
    required_gain = resistance / close - 1.0
    return (
        np.isfinite(required_gain)
        & (required_gain >= 0.0)
        & (required_gain <= daily_limit)
    )


def scanner_metrics(
    frame: pd.DataFrame,
    selected: np.ndarray,
    period_mask: np.ndarray,
    top_n: int,
    period: str,
) -> dict[str, object]:
    valid1 = selected & period_mask & frame["has_next1"].to_numpy(dtype=bool)
    valid3 = selected & period_mask & frame["has_next3"].to_numpy(dtype=bool)
    target1 = frame["target_next1"].to_numpy(dtype=bool)
    target3 = frame["target_next3"].to_numpy(dtype=bool)
    all_target1 = (
        period_mask
        & frame["has_next1"].to_numpy(dtype=bool)
        & target1
    )
    all_target3 = (
        period_mask
        & frame["has_next3"].to_numpy(dtype=bool)
        & target3
    )
    dates = frame.loc[period_mask, "date"].drop_duplicates()
    daily_counts = (
        frame.loc[selected & period_mask]
        .groupby("date")
        .size()
        .reindex(dates, fill_value=0)
    )
    daily_hits = (
        frame.loc[valid1 & target1]
        .groupby("date")
        .size()
        .reindex(dates, fill_value=0)
    )
    return {
        "period": period,
        "top_n": top_n,
        "trading_days": len(dates),
        "selected_rows": int((selected & period_mask).sum()),
        "avg_daily_candidates": daily_counts.mean(),
        "median_daily_candidates": daily_counts.median(),
        "p90_daily_candidates": daily_counts.quantile(0.90),
        "next1_n": int(valid1.sum()),
        "next1_hits": int((valid1 & target1).sum()),
        "next1_precision_pct": (
            (valid1 & target1).sum() / valid1.sum() * 100
            if valid1.sum()
            else np.nan
        ),
        "next1_recall_pct": (
            (valid1 & target1).sum() / all_target1.sum() * 100
            if all_target1.sum()
            else np.nan
        ),
        "next3_n": int(valid3.sum()),
        "next3_hits": int((valid3 & target3).sum()),
        "next3_precision_pct": (
            (valid3 & target3).sum() / valid3.sum() * 100
            if valid3.sum()
            else np.nan
        ),
        "next3_recall_pct": (
            (valid3 & target3).sum() / all_target3.sum() * 100
            if all_target3.sum()
            else np.nan
        ),
        "hit_day_pct": (daily_hits > 0).mean() * 100,
    }


def tune_model(
    frame: pd.DataFrame,
    train_mask: np.ndarray,
    tune_mask: np.ndarray,
    tune_candidate_mask: np.ndarray,
) -> tuple[RidgeRanker, RidgeRanker, float, pd.DataFrame]:
    train = frame.loc[train_mask].copy()
    candidates = []
    models: dict[tuple[float, float, str], RidgeRanker] = {}
    for l2 in [0.1, 1.0, 10.0, 100.0]:
        for positive_weight in [1.0, 10.0, 30.0, 100.0]:
            for target in ["target_next1", "target_next3"]:
                models[(l2, positive_weight, target)] = fit_ridge_ranker(
                    train,
                    target,
                    l2,
                    positive_weight,
                )
            score1 = models[(l2, positive_weight, "target_next1")].predict(frame)
            score3 = models[(l2, positive_weight, "target_next3")].predict(frame)
            for blend_next1 in [0.0, 0.25, 0.50, 0.75, 1.0]:
                score = blend_next1 * score1 + (1.0 - blend_next1) * score3
                row: dict[str, object] = {
                    "l2": l2,
                    "positive_weight": positive_weight,
                    "blend_next1": blend_next1,
                }
                objective = 0.0
                for top_n, weight in [(5, 0.30), (10, 0.45), (20, 0.25)]:
                    selected = select_daily_top_n(
                        frame,
                        score,
                        tune_candidate_mask,
                        top_n,
                    )
                    metrics = scanner_metrics(
                        frame,
                        selected,
                        tune_mask,
                        top_n,
                        "tune",
                    )
                    row[f"top{top_n}_next1_precision_pct"] = metrics[
                        "next1_precision_pct"
                    ]
                    row[f"top{top_n}_next3_precision_pct"] = metrics[
                        "next3_precision_pct"
                    ]
                    objective += weight * (
                        0.65 * metrics["next1_precision_pct"]
                        + 0.35 * metrics["next3_precision_pct"]
                    )
                row["objective"] = objective
                candidates.append(row)
    tuning = pd.DataFrame(candidates).sort_values(
        ["objective", "top10_next1_precision_pct"],
        ascending=False,
    )
    best = tuning.iloc[0]

    early_train = frame.loc[
        train_mask | tune_mask
    ].copy()
    model1 = fit_ridge_ranker(
        early_train,
        "target_next1",
        float(best["l2"]),
        float(best["positive_weight"]),
    )
    model3 = fit_ridge_ranker(
        early_train,
        "target_next3",
        float(best["l2"]),
        float(best["positive_weight"]),
    )
    return model1, model3, float(best["blend_next1"]), tuning


def add_trade_metrics(
    frame: pd.DataFrame,
    selected: np.ndarray,
    period_mask: np.ndarray,
    label: str,
) -> dict[str, object]:
    codes = frame["code"].astype(str).to_numpy()
    days = frame["stock_day_number"].to_numpy()
    same_stock = np.zeros(len(frame), dtype=bool)
    same_stock[1:] = codes[1:] == codes[:-1]
    indices = event_indices(
        selected,
        period_mask,
        same_stock,
        codes,
        days,
    )
    sample = frame.iloc[indices]
    return summarize(sample, label)


def make_chart(metrics: pd.DataFrame, baseline: pd.DataFrame) -> None:
    sns.set_theme(
        style="whitegrid",
        rc={
            "figure.facecolor": "#FCFCFD",
            "axes.facecolor": "#FFFFFF",
            "axes.edgecolor": "#D7DBE7",
            "grid.color": "#E6E8F0",
            "font.family": "sans-serif",
            "font.sans-serif": [
                "Microsoft YaHei",
                "SimHei",
                "Segoe UI",
                "DejaVu Sans",
            ],
        },
    )
    recent = metrics[metrics["period"] == "validation"].copy()
    long = recent.melt(
        id_vars=["top_n"],
        value_vars=["next1_precision_pct", "next3_precision_pct"],
        var_name="horizon",
        value_name="precision",
    )
    long["horizon"] = long["horizon"].map(
        {
            "next1_precision_pct": "次日突破率",
            "next3_precision_pct": "3日内突破率",
        }
    )
    fig, ax = plt.subplots(figsize=(10, 5.8))
    sns.barplot(
        data=long,
        x="top_n",
        y="precision",
        hue="horizon",
        palette={"次日突破率": "#A3BEFA", "3日内突破率": "#FFE15B"},
        edgecolor="#1F2430",
        linewidth=0.8,
        ax=ax,
    )
    base = baseline.set_index("period").loc["validation"]
    ax.axhline(
        base["next1_precision_pct"],
        color="#464C55",
        linestyle="--",
        linewidth=1.0,
        label="Final全集次日基准",
    )
    ax.set_xlabel("每日扫描上限（只）")
    ax.set_ylabel("突破成功率")
    ax.yaxis.set_major_formatter(mticker.PercentFormatter())
    ax.legend(frameon=False, ncol=3, loc="upper right")
    fig.subplots_adjust(top=0.82)
    fig.text(
        0.10,
        0.96,
        "Top-N扫描的突破成功率",
        fontsize=14,
        weight="semibold",
        color="#1F2430",
    )
    fig.text(
        0.10,
        0.91,
        "验证期：2025年8月13日至2026年6月12日；每日仅在final_signal内排名",
        fontsize=9,
        color="#6F768A",
    )
    fig.savefig(
        OUTPUT_DIR / "scanner_precision.png",
        dpi=180,
        bbox_inches="tight",
    )
    plt.close(fig)


def write_report(
    metrics: pd.DataFrame,
    baseline: pd.DataFrame,
    trades: pd.DataFrame,
    coefficients: pd.DataFrame,
    latest: pd.DataFrame,
    best_config: pd.Series,
) -> None:
    recent = metrics[metrics["period"] == "validation"].copy()
    recent = recent.sort_values("top_n")
    recommended = recent[recent["top_n"] == 5].iloc[0]
    base = baseline.set_index("period").loc["validation"]
    trade = trades[
        (trades["period"] == "validation") & (trades["top_n"] == 5)
    ].iloc[0]
    rows = "".join(
        "<tr>"
        f"<td>Top {int(row.top_n)}</td>"
        f"<td>{row.avg_daily_candidates:.1f}</td>"
        f"<td>{row.next1_precision_pct:.2f}%</td>"
        f"<td>{row.next3_precision_pct:.2f}%</td>"
        f"<td>{row.next1_recall_pct:.2f}%</td>"
        f"<td>{row.hit_day_pct:.2f}%</td>"
        "</tr>"
        for row in recent.itertuples()
    )
    coefficient_rows = "".join(
        "<tr>"
        f"<td>{row.feature}</td><td>{row.standardized_coefficient:+.4f}</td>"
        "</tr>"
        for row in pd.concat(
            [coefficients.head(6), coefficients.tail(4)]
        ).itertuples()
    )
    latest_rows = (
        "".join(
            "<tr>"
            f"<td>{row.code}</td><td>{row.name}</td>"
            f"<td>{row.signal_source}</td><td>{row.scanner_score:.4f}</td>"
            f"<td>{row.rps_20:.2f}</td><td>{row.rps_50:.2f}</td>"
            "</tr>"
            for row in latest.head(LATEST_TOP_N).itertuples()
        )
        if not latest.empty
        else '<tr><td colspan="6">无可用候选</td></tr>'
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pre-Breakout每日扫描优化</title>
<style>
body{{font-family:"Microsoft YaHei","Segoe UI",sans-serif;background:#fcfcfd;color:#1f2430;margin:0}}
main{{max-width:1040px;margin:auto;padding:36px 28px 60px}}
h1{{font-size:30px;margin-bottom:24px}} h2{{font-size:20px;margin-top:0}}
section{{background:#fff;border:1px solid #e6e8f0;border-radius:10px;padding:22px 24px;margin:18px 0}}
li{{margin:8px 0;line-height:1.6}} p{{line-height:1.7}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{padding:9px;border-bottom:1px solid #e6e8f0;text-align:right}}
th:first-child,td:first-child{{text-align:left}} img{{width:100%;border:1px solid #e6e8f0;border-radius:8px}}
.note{{color:#6f768a;font-size:13px}}
</style></head><body><main>
<h1>Pre-Breakout每日扫描优化</h1>
<section><h2>Executive Summary</h2>
<ul>
<li><strong>建议采用评分排名，而不是继续增加硬门槛。</strong>
除final_signal和“次日涨停空间必须能够到达前20日高点”的机械约束外，不保留策略阈值。
按早期历史训练的突破准备分数每日排序，可把约246只的历史日均池压缩到固定Top 5。</li>
<li><strong>验证期Top 5次日突破率为{recommended.next1_precision_pct:.2f}%、
3日内突破率为{recommended.next3_precision_pct:.2f}%</strong>，相比final全集基准
{base.next1_precision_pct:.2f}%/{base.next3_precision_pct:.2f}%有明显提升。</li>
<li><strong>该扫描器是候选排序，不是突破保证。</strong>
验证期Top 5覆盖全部次日突破的{recommended.next1_recall_pct:.2f}%，
适合缩小人工观察范围，原breakout_buy继续承担确认职责。</li>
</ul></section>
<section><h2>扫描数量与成功率的取舍</h2>
<p>扫描数量越少，单只候选越集中，但会漏掉更多突破。Top 5在成功率和覆盖之间较均衡，
可作为默认观察档；Top 3用于严格聚焦，Top 10用于扩大覆盖。</p>
<img src="scanner_precision.png" alt="扫描成功率">
<table><thead><tr><th>档位</th><th>日均候选</th><th>次日突破率</th>
<th>3日突破率</th><th>次日覆盖率</th><th>有命中交易日</th></tr></thead>
<tbody>{rows}</tbody></table></section>
<section><h2>提前观察后的交易表现</h2>
<p>Top 5候选采用条件首次进入并设置10交易日冷却后，验证期10日胜率为
{trade['10d_win_pct']:.2f}%、中位收益{trade['10d_median_pct']:.2f}%；
20日胜率为{trade['20d_win_pct']:.2f}%、中位收益{trade['20d_median_pct']:.2f}%。
这部分用于判断候选质量，不代表所有每日扫描股票都执行买入。</p></section>
<section><h2>评分由哪些因素驱动</h2>
<p>模型只在早期样本训练，并在后续时期验证。正系数提高准备分数，负系数降低分数；
系数来自标准化特征，不能直接当作原始百分比权重。</p>
<table><thead><tr><th>因子</th><th>标准化系数</th></tr></thead>
<tbody>{coefficient_rows}</tbody></table></section>
<section><h2>最新Top {LATEST_TOP_N}候选</h2>
<table><thead><tr><th>代码</th><th>名称</th><th>来源</th><th>评分</th>
<th>RPS20</th><th>RPS50</th></tr></thead><tbody>{latest_rows}</tbody></table></section>
<section><h2>Recommended Next Steps</h2>
<ol>
<li>新增pre_breakout_score和每日Top 5观察标签，不修改final_signal。</li>
<li>保留Top 3、Top 5、Top 10三档，分别对应严格、默认和扩展观察。</li>
<li>breakout_buy仍按原条件确认；准备态命中后未突破的股票不应自动买入。</li>
</ol></section>
<section><h2>Further Questions</h2>
<p>下一步最有价值的增量是加入板块RPS和市场状态分层，检查弱市中是否需要缩小至Top 5，
强市中是否可以扩大至Top 20。</p></section>
<section><h2>Caveats And Assumptions</h2>
<p class="note">数据截至2026-06-12，回测起点为2024-11-01。
当前手工基础股票池被回溯应用于历史，存在幸存者偏差；目标事件沿用当前breakout_buy定义，
因此扫描器优化的是对该定义的预测，不代表对所有市场突破形态的预测。
模型配置在2025-05-01至2025-08-12期间选择，
2025-08-13以后作为验证期。未模拟涨停无法成交、滑点及停牌。</p></section>
</main></body></html>"""
    (OUTPUT_DIR / "report.html").write_text(html, encoding="utf-8")
    pd.DataFrame(
        [
            {
                "audience": "product stakeholders",
                "delivery_mode": "html",
                "question": "在只固定final_signal的前提下，以可控每日扫描量预测下一次突破",
                "model_selection": best_config.to_dict(),
                "source": str(FACTORS_PATH),
                "signals": str(SIGNALS_PATH),
                "as_of": "2026-06-12",
                "chart_map": "scanner_precision.png: grouped bars, validation precision by Top-N",
                "validation": "train/tune/validation time split; no future rows used as features",
            }
        ]
    ).to_json(
        OUTPUT_DIR / "source_notes.json",
        orient="records",
        force_ascii=False,
        indent=2,
    )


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
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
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
    featured = add_scanner_features(featured)
    featured = featured.sort_values(["code", "date"]).reset_index(drop=True)

    eligible = (
        (featured["stock_day_number"] >= 60)
        & (featured["date"] >= BACKTEST_START_DATE)
        & featured["final_signal"].fillna(False)
    ).to_numpy(dtype=bool)
    train_mask = (
        eligible
        & (featured["date"] < TUNE_START_DATE).to_numpy(dtype=bool)
        & featured["has_next3"].to_numpy(dtype=bool)
    )
    tune_mask = (
        eligible
        & (featured["date"] >= TUNE_START_DATE).to_numpy(dtype=bool)
        & (featured["date"] < VALIDATION_START_DATE).to_numpy(dtype=bool)
        & featured["has_next3"].to_numpy(dtype=bool)
    )
    early_mask = (
        eligible
        & (featured["date"] < VALIDATION_START_DATE).to_numpy(dtype=bool)
    )
    validation_mask = (
        eligible
        & (featured["date"] >= VALIDATION_START_DATE).to_numpy(dtype=bool)
    )
    feasible = feasible_next_day_breakout_mask(featured)

    model1, model3, blend_next1, tuning = tune_model(
        featured,
        train_mask,
        tune_mask,
        tune_mask & feasible,
    )
    score1 = model1.predict(featured)
    score3 = model3.predict(featured)
    scanner_score = blend_next1 * score1 + (1.0 - blend_next1) * score3
    featured["scanner_score"] = scanner_score

    metric_rows = []
    selected_masks: dict[tuple[str, int], np.ndarray] = {}
    for period, period_mask in [
        ("early", early_mask),
        ("validation", validation_mask),
    ]:
        for top_n in TOP_NS:
            selected = select_daily_top_n(
                featured,
                scanner_score,
                period_mask & feasible,
                top_n,
            )
            selected_masks[(period, top_n)] = selected
            metric_rows.append(
                scanner_metrics(
                    featured,
                    selected,
                    period_mask,
                    top_n,
                    period,
                )
            )
    metrics = pd.DataFrame(metric_rows)

    baseline_rows = []
    for period, period_mask in [
        ("early", early_mask),
        ("validation", validation_mask),
    ]:
        baseline_rows.append(
            scanner_metrics(
                featured,
                period_mask.copy(),
                period_mask,
                9999,
                period,
            )
        )
    baseline = pd.DataFrame(baseline_rows)

    trade_rows = []
    for period, period_mask in [
        ("early", early_mask),
        ("validation", validation_mask),
    ]:
        for top_n in [5, 10, 20]:
            row = add_trade_metrics(
                featured,
                selected_masks[(period, top_n)],
                period_mask,
                f"{period}_top{top_n}",
            )
            row["period"] = period
            row["top_n"] = top_n
            trade_rows.append(row)
    trades = pd.DataFrame(trade_rows)

    coefficients = (
        model1.coefficients()
        .rename(columns={"standardized_coefficient": "next1_coefficient"})
        .merge(
            model3.coefficients().rename(
                columns={"standardized_coefficient": "next3_coefficient"}
            ),
            on="feature",
        )
    )
    coefficients["standardized_coefficient"] = (
        blend_next1 * coefficients["next1_coefficient"]
        + (1.0 - blend_next1) * coefficients["next3_coefficient"]
    )
    coefficients = coefficients.sort_values(
        "standardized_coefficient",
        ascending=False,
    )

    latest_date = featured["date"].max()
    latest_mask = (
        (featured["date"] == latest_date).to_numpy(dtype=bool)
        & eligible
        & feasible
    )
    latest_selected = select_daily_top_n(
        featured,
        scanner_score,
        latest_mask,
        LATEST_TOP_N,
    )
    latest = featured.loc[
        latest_selected,
        [
            "date",
            "code",
            "name",
            "signal_source",
            "qfq_close",
            "rps_20",
            "rps_50",
            "scanner_score",
            "gap_close_high20",
            "prior_tight10",
            "vol_ratio5_20",
            "event_vol_ratio20",
            "close_location",
        ],
    ].sort_values("scanner_score", ascending=False)
    latest["scanner_rank"] = np.arange(1, len(latest) + 1)

    tuning.to_csv(
        OUTPUT_DIR / "model_tuning.csv",
        index=False,
        encoding="utf-8-sig",
    )
    metrics.to_csv(
        OUTPUT_DIR / "scanner_metrics.csv",
        index=False,
        encoding="utf-8-sig",
    )
    baseline.to_csv(
        OUTPUT_DIR / "baseline_metrics.csv",
        index=False,
        encoding="utf-8-sig",
    )
    trades.to_csv(
        OUTPUT_DIR / "scanner_trade_metrics.csv",
        index=False,
        encoding="utf-8-sig",
    )
    coefficients.to_csv(
        OUTPUT_DIR / "model_coefficients.csv",
        index=False,
        encoding="utf-8-sig",
    )
    latest.to_csv(
        OUTPUT_DIR / f"latest_top{LATEST_TOP_N}.csv",
        index=False,
        encoding="utf-8-sig",
    )
    latest.head(20).to_csv(
        OUTPUT_DIR / "latest_top20.csv",
        index=False,
        encoding="utf-8-sig",
    )
    featured.loc[
        selected_masks[("validation", 10)],
        [
            "date",
            "code",
            "name",
            "signal_source",
            "scanner_score",
            "target_next1",
            "target_next3",
            "ret_10d",
            "ret_20d",
        ],
    ].to_csv(
        OUTPUT_DIR / "validation_top10_rows.csv",
        index=False,
        encoding="utf-8-sig",
    )
    make_chart(metrics, baseline)
    write_report(
        metrics,
        baseline,
        trades,
        coefficients,
        latest,
        tuning.iloc[0],
    )

    print("BEST CONFIG")
    print(tuning.head(1).round(4).to_string(index=False))
    print("\nBASELINE")
    print(
        baseline[
            [
                "period",
                "avg_daily_candidates",
                "next1_precision_pct",
                "next3_precision_pct",
                "next1_recall_pct",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )
    print("\nSCANNER")
    print(
        metrics[
            [
                "period",
                "top_n",
                "avg_daily_candidates",
                "next1_precision_pct",
                "next3_precision_pct",
                "next1_recall_pct",
                "hit_day_pct",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )
    print("\nTRADES")
    print(
        trades[
            [
                "period",
                "top_n",
                "events",
                "10d_win_pct",
                "10d_median_pct",
                "20d_win_pct",
                "20d_median_pct",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )
    print(f"\nLATEST TOP {LATEST_TOP_N}")
    print(
        latest[
            [
                "scanner_rank",
                "code",
                "name",
                "signal_source",
                "scanner_score",
                "rps_20",
                "rps_50",
            ]
        ]
        .head(LATEST_TOP_N)
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
