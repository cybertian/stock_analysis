from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns


ROOT = Path(__file__).resolve().parents[1]
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
OUTPUT_DIR = ROOT / "outputs" / "buy_framework_backtest"
HORIZONS = [3, 5, 10, 20]
ROUND_TRIP_COST = 0.002
BACKTEST_START_DATE = pd.Timestamp("2024-11-01")


def _anchored_vwap(stock: pd.DataFrame) -> pd.Series:
    close = stock["qfq_close"].to_numpy(float)
    high = stock["qfq_high"].to_numpy(float)
    typical = (
        stock["qfq_high"].to_numpy(float)
        + stock["qfq_low"].to_numpy(float)
        + close
    ) / 3.0
    volume = stock["volume"].fillna(0.0).to_numpy(float)
    result = np.full(len(stock), np.nan)
    breakout = np.zeros(len(stock), dtype=bool)
    for idx in range(1, len(stock)):
        left = max(0, idx - 60)
        prior = high[left:idx]
        breakout[idx] = len(prior) >= 20 and close[idx] > np.nanmax(prior)
    breakout_indices: list[int] = []
    for idx in range(len(stock)):
        breakout_indices = [value for value in breakout_indices if value >= idx - 59]
        if breakout[idx]:
            breakout_indices.append(idx)
        if breakout_indices:
            anchor = breakout_indices[-1]
        else:
            left = max(0, idx - 59)
            anchor = left + int(np.nanargmax(close[left : idx + 1]))
        weights = volume[anchor : idx + 1]
        if weights.sum() > 0:
            result[idx] = np.average(typical[anchor : idx + 1], weights=weights)
    return pd.Series(result, index=stock.index)


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, stock in df.groupby("code", sort=False):
        stock = stock.sort_values("date").copy()
        close = stock["qfq_close"]
        high = stock["qfq_high"]
        low = stock["qfq_low"]
        volume = stock["volume"]

        stock["ma10"] = close.rolling(10, min_periods=10).mean()
        stock["ma20_bt"] = close.rolling(20, min_periods=20).mean()
        stock["high20"] = high.rolling(20, min_periods=20).max()
        stock["high60"] = high.rolling(60, min_periods=60).max()
        stock["prior_high20"] = high.rolling(20, min_periods=20).max().shift(1)
        stock["prior_low10"] = low.rolling(10, min_periods=10).min().shift(1)
        stock["prior_high10"] = high.rolling(10, min_periods=10).max().shift(1)
        stock["prior_tight10"] = stock["prior_high10"] / stock["prior_low10"] - 1.0
        stock["vol_ma5"] = volume.rolling(5, min_periods=5).mean()
        stock["vol_ma20"] = volume.rolling(20, min_periods=20).mean()
        stock["vol_ratio5_20"] = stock["vol_ma5"] / stock["vol_ma20"]
        stock["event_vol_ratio20"] = volume / stock["vol_ma20"]
        stock["ema12"] = close.ewm(span=12, adjust=False).mean()
        stock["ema26"] = close.ewm(span=26, adjust=False).mean()
        stock["macd_dif"] = stock["ema12"] - stock["ema26"]
        stock["macd_dea"] = stock["macd_dif"].ewm(span=9, adjust=False).mean()
        stock["macd_hist"] = (stock["macd_dif"] - stock["macd_dea"]) * 2.0
        stock["macd_hist_rising"] = stock["macd_hist"] > stock["macd_hist"].shift(1)
        stock["macd_hist_rising2"] = stock["macd_hist_rising"] & stock[
            "macd_hist_rising"
        ].shift(1).fillna(False)
        stock["current_dd20"] = close / stock["high20"] - 1.0
        stock["current_dd60"] = close / stock["high60"] - 1.0
        stock["dev_ma10"] = close / stock["ma10"] - 1.0
        stock["dev_ma20"] = close / stock["ma20_bt"] - 1.0
        stock["avwap"] = _anchored_vwap(stock)
        stock["dev_avwap"] = close / stock["avwap"] - 1.0
        stock["close_location"] = (close - low) / (high - low).replace(0, np.nan)
        stock["cross_ma10"] = (close >= stock["ma10"]) & (
            close.shift(1) < stock["ma10"].shift(1)
        )
        stock["cross_ma20"] = (close >= stock["ma20_bt"]) & (
            close.shift(1) < stock["ma20_bt"].shift(1)
        )
        stock["cross_avwap"] = (close >= stock["avwap"]) & (
            close.shift(1) < stock["avwap"].shift(1)
        )
        stock["stock_day_number"] = np.arange(len(stock))
        frames.append(stock)
    return pd.concat(frames, ignore_index=True)


def define_frameworks(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    final = out["final_signal"].fillna(False)
    macd_positive = out["macd_dif"] > 0
    near_support = (
        out["dev_ma10"].abs().le(0.03)
        | out["dev_ma20"].abs().le(0.04)
        | out["dev_avwap"].abs().le(0.04)
    )
    contraction = (out["vol_ratio5_20"] <= 1.0) | (
        out["adr5"] < out["adr10"]
    )

    out["pullback_buy"] = (
        final
        & macd_positive
        & out["current_dd20"].between(-0.15, -0.03)
        & near_support
        & contraction
    )
    out["pullback_tuned_buy"] = (
        final
        & macd_positive
        & out["current_dd20"].between(-0.10, -0.03)
        & (
            out["dev_ma10"].abs().le(0.04)
            | out["dev_ma20"].abs().le(0.04)
            | out["dev_avwap"].abs().le(0.04)
        )
        & (out["vol_ratio5_20"] <= 1.0)
    )
    out["breakout_buy"] = (
        final
        & macd_positive
        & (out["rps_20"] >= 90)
        & (out["rps_50"] >= 90)
        & (out["qfq_close"] > out["prior_high20"])
        & out["event_vol_ratio20"].between(1.0, 2.5)
        & (out["close_location"] >= 0.65)
        & (out["prior_tight10"] <= 0.15)
    )
    out["recovery_buy"] = (
        final
        & macd_positive
        & out["current_dd60"].between(-0.25, -0.10)
        & (out["rps_120"] >= 90)
        & (out["rps_250"] >= 90)
        & (out["cross_ma10"] | out["cross_ma20"] | out["cross_avwap"])
        & out["macd_hist_rising2"]
    )
    out["any_buy"] = out[
        ["pullback_buy", "breakout_buy", "recovery_buy"]
    ].any(axis=1)
    out["any_tuned_buy"] = out[
        ["pullback_tuned_buy", "breakout_buy", "recovery_buy"]
    ].any(axis=1)
    return out


def add_event_flags(df: pd.DataFrame) -> pd.DataFrame:
    out = df.sort_values(["code", "date"]).copy()
    for column in [
        "pullback_buy",
        "pullback_tuned_buy",
        "breakout_buy",
        "recovery_buy",
        "any_buy",
        "any_tuned_buy",
    ]:
        previous = out.groupby("code")[column].shift(1).fillna(False)
        out[f"{column}_event"] = out[column] & ~previous
    final_previous = out.groupby("code")["final_signal"].shift(1).fillna(False)
    out["final_entry_event"] = out["final_signal"].fillna(False) & ~final_previous
    return out


def add_forward_metrics(df: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, stock in df.groupby("code", sort=False):
        stock = stock.sort_values("date").copy()
        stock["entry_open"] = stock["qfq_open"].shift(-1)
        for horizon in HORIZONS:
            stock[f"ret_{horizon}d"] = (
                stock["qfq_close"].shift(-horizon) / stock["entry_open"] - 1.0
            )
            lows = pd.concat(
                [stock["qfq_low"].shift(-offset) for offset in range(1, horizon + 1)],
                axis=1,
            )
            highs = pd.concat(
                [stock["qfq_high"].shift(-offset) for offset in range(1, horizon + 1)],
                axis=1,
            )
            stock[f"mae_{horizon}d"] = lows.min(axis=1) / stock["entry_open"] - 1.0
            stock[f"mfe_{horizon}d"] = highs.max(axis=1) / stock["entry_open"] - 1.0
        frames.append(stock)
    return pd.concat(frames, ignore_index=True)


def summarize(events: pd.DataFrame, label: str) -> dict[str, object]:
    row: dict[str, object] = {
        "framework": label,
        "events": len(events),
        "stocks": events["code"].nunique(),
        "dates": events["date"].nunique(),
    }
    for horizon in HORIZONS:
        valid = events.dropna(subset=[f"ret_{horizon}d"])
        returns = valid[f"ret_{horizon}d"]
        row[f"{horizon}d_n"] = len(valid)
        row[f"{horizon}d_mean_pct"] = returns.mean() * 100
        row[f"{horizon}d_median_pct"] = returns.median() * 100
        row[f"{horizon}d_win_pct"] = (returns > 0).mean() * 100
        row[f"{horizon}d_net_mean_pct"] = (
            returns.mean() - ROUND_TRIP_COST
        ) * 100
        row[f"{horizon}d_mae_pct"] = valid[f"mae_{horizon}d"].mean() * 100
        row[f"{horizon}d_mfe_pct"] = valid[f"mfe_{horizon}d"].mean() * 100
        daily = valid.groupby("date")[f"ret_{horizon}d"].mean()
        row[f"{horizon}d_daily_mean_pct"] = daily.mean() * 100
        row[f"{horizon}d_daily_win_pct"] = (daily > 0).mean() * 100
    return row


def sensitivity_table(df: pd.DataFrame) -> pd.DataFrame:
    final = df["final_signal"].fillna(False)
    macd = df["macd_dif"] > 0
    rows = []
    for dd_limit in [0.10, 0.15, 0.20]:
        for ma_limit in [0.02, 0.04, 0.06]:
            for vol_limit in [0.85, 1.0, 1.15]:
                mask = (
                    final
                    & macd
                    & df["current_dd20"].between(-dd_limit, -0.03)
                    & (
                        df["dev_ma10"].abs().le(ma_limit)
                        | df["dev_ma20"].abs().le(ma_limit)
                        | df["dev_avwap"].abs().le(ma_limit)
                    )
                    & (df["vol_ratio5_20"] <= vol_limit)
                )
                event = mask & ~mask.groupby(df["code"]).shift(1).fillna(False)
                sample = df[event & df["ret_10d"].notna()]
                rows.append(
                    {
                        "framework": "pullback",
                        "dd_limit": dd_limit,
                        "support_limit": ma_limit,
                        "volume_limit": vol_limit,
                        "events": len(sample),
                        "mean_10d_pct": sample["ret_10d"].mean() * 100,
                        "median_10d_pct": sample["ret_10d"].median() * 100,
                        "win_10d_pct": (sample["ret_10d"] > 0).mean() * 100,
                        "mae_10d_pct": sample["mae_10d"].mean() * 100,
                    }
                )
    for tight_limit in [0.10, 0.15, 0.20]:
        for volume_high in [1.8, 2.5, 3.5]:
            for close_location in [0.55, 0.65, 0.75]:
                mask = (
                    final
                    & macd
                    & (df["rps_20"] >= 90)
                    & (df["rps_50"] >= 90)
                    & (df["qfq_close"] > df["prior_high20"])
                    & df["event_vol_ratio20"].between(1.0, volume_high)
                    & (df["close_location"] >= close_location)
                    & (df["prior_tight10"] <= tight_limit)
                )
                event = mask & ~mask.groupby(df["code"]).shift(1).fillna(False)
                sample = df[event & df["ret_10d"].notna()]
                rows.append(
                    {
                        "framework": "breakout",
                        "dd_limit": tight_limit,
                        "support_limit": close_location,
                        "volume_limit": volume_high,
                        "events": len(sample),
                        "mean_10d_pct": sample["ret_10d"].mean() * 100,
                        "median_10d_pct": sample["ret_10d"].median() * 100,
                        "win_10d_pct": (sample["ret_10d"] > 0).mean() * 100,
                        "mae_10d_pct": sample["mae_10d"].mean() * 100,
                    }
                )
    return pd.DataFrame(rows)


def apply_cooldown(events: pd.DataFrame, trading_days: int = 10) -> pd.DataFrame:
    kept = []
    for (_, _), group in events.groupby(["framework", "code"], sort=False):
        last_day = -10_000
        for index, row in group.sort_values("stock_day_number").iterrows():
            current_day = int(row["stock_day_number"])
            if current_day - last_day >= trading_days:
                kept.append(index)
                last_day = current_day
    return events.loc[kept].sort_values(["framework", "date", "code"]).reset_index(drop=True)


def make_charts(summary: pd.DataFrame, sensitivity: pd.DataFrame) -> None:
    sns.set_theme(
        style="whitegrid",
        rc={
            "figure.facecolor": "#FCFCFD",
            "axes.facecolor": "#FFFFFF",
            "grid.color": "#E6E8F0",
            "font.family": "sans-serif",
            "font.sans-serif": ["Microsoft YaHei", "SimHei", "Segoe UI", "DejaVu Sans"],
        },
    )
    order = [
        "final_entry",
        "pullback",
        "pullback_tuned",
        "breakout",
        "recovery",
        "any_tuned",
    ]
    chart = summary.set_index("framework").loc[order].reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    sns.barplot(
        data=chart,
        y="framework",
        x="10d_median_pct",
        hue="framework",
        palette=[
            "#C5CAD3",
            "#CEDFFE",
            "#5477C4",
            "#FFE15B",
            "#F0986E",
            "#A3D576",
        ],
        legend=False,
        ax=axes[0],
    )
    axes[0].axvline(0, color="#1F2430", linewidth=1)
    axes[0].set_title("10日收益中位数")
    axes[0].set_xlabel("%")
    axes[0].set_ylabel("")
    sns.scatterplot(
        data=chart,
        x="10d_mae_pct",
        y="10d_mfe_pct",
        hue="framework",
        palette={
            "final_entry": "#7A828F",
            "pullback": "#A3BEFA",
            "pullback_tuned": "#5477C4",
            "breakout": "#B8A037",
            "recovery": "#CC6F47",
            "any_tuned": "#71B436",
        },
        s=100,
        ax=axes[1],
    )
    axes[1].set_title("10日平均不利/有利波动")
    axes[1].set_xlabel("MAE %")
    axes[1].set_ylabel("MFE %")
    axes[1].legend(frameon=False)
    fig.suptitle("买点框架与最终信号首次触发比较", x=0.02, ha="left", fontsize=15, weight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(OUTPUT_DIR / "framework_comparison.png", dpi=180, bbox_inches="tight")
    plt.close(fig)

    pullback = sensitivity[
        (sensitivity["framework"] == "pullback")
        & (sensitivity["volume_limit"] == 1.0)
    ].copy()
    pivot = pullback.pivot(
        index="dd_limit", columns="support_limit", values="median_10d_pct"
    )
    fig, ax = plt.subplots(figsize=(7, 5))
    sns.heatmap(
        pivot,
        annot=True,
        fmt=".2f",
        cmap=sns.blend_palette(["#F0986E", "#FFFFFF", "#A3BEFA"], as_cmap=True),
        center=0,
        linewidths=1,
        ax=ax,
    )
    ax.set_title("回踩框架10日收益中位数敏感性")
    ax.set_xlabel("均线/AVWAP偏离阈值")
    ax.set_ylabel("最大回撤阈值")
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "pullback_sensitivity.png", dpi=180, bbox_inches="tight")
    plt.close(fig)


def render_report(
    summary: pd.DataFrame,
    sensitivity: pd.DataFrame,
    cooldown_summary: pd.DataFrame,
    start_date: pd.Timestamp,
    end_date: pd.Timestamp,
    trading_days: int,
) -> None:
    show = summary.set_index("framework")
    rows = []
    labels = {
        "final_entry": "最终信号首次触发",
        "pullback": "回踩型（初版）",
        "pullback_tuned": "回踩型（稳健版）",
        "breakout": "突破型",
        "recovery": "修复型",
        "any_tuned": "稳健三类合并",
    }
    for key in labels:
        row = show.loc[key]
        rows.append(
            "<tr>"
            f"<td>{labels[key]}</td><td>{int(row['events'])}</td>"
            f"<td>{row['5d_median_pct']:.2f}%</td>"
            f"<td>{row['10d_median_pct']:.2f}%</td>"
            f"<td>{row['10d_win_pct']:.1f}%</td>"
            f"<td>{row['10d_mae_pct']:.2f}%</td>"
            f"<td>{row['10d_mfe_pct']:.2f}%</td>"
            f"<td>{row['20d_median_pct']:.2f}%</td>"
            "</tr>"
        )

    best_pullback = sensitivity[
        (sensitivity["framework"] == "pullback") & (sensitivity["events"] >= 100)
    ].sort_values(["median_10d_pct", "mean_10d_pct"], ascending=False).head(5)
    sensitivity_rows = "".join(
        "<tr>"
        f"<td>{row.dd_limit:.0%}</td><td>{row.support_limit:.0%}</td>"
        f"<td>{row.volume_limit:.2f}</td><td>{int(row.events)}</td>"
        f"<td>{row.median_10d_pct:.2f}%</td><td>{row.win_10d_pct:.1f}%</td>"
        f"<td>{row.mae_10d_pct:.2f}%</td></tr>"
        for row in best_pullback.itertuples()
    )
    cooldown_show = cooldown_summary.set_index("framework")
    cooldown_rows = "".join(
        "<tr>"
        f"<td>{labels[key]}</td><td>{int(cooldown_show.loc[key, 'events'])}</td>"
        f"<td>{cooldown_show.loc[key, '10d_median_pct']:.2f}%</td>"
        f"<td>{cooldown_show.loc[key, '10d_win_pct']:.1f}%</td>"
        f"<td>{cooldown_show.loc[key, '20d_median_pct']:.2f}%</td></tr>"
        for key in labels
    )

    any_row = show.loc["any_tuned"]
    base_row = show.loc["final_entry"]
    recommendation = (
        "建议保留三类框架并先作为观察标签，不直接用于自动交易。"
        if any_row["10d_median_pct"] > base_row["10d_median_pct"]
        else "当前三类框架尚未整体改善中位数收益，需回调条件后再实施。"
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Final Signal之上的买点框架回测</title>
<style>
body{{font-family:"Microsoft YaHei","Segoe UI",sans-serif;background:#fcfcfd;color:#1f2430;margin:0}}
main{{max-width:1100px;margin:auto;padding:36px 28px 60px}}
h1{{font-size:30px}} h2{{font-size:20px;margin-top:28px}}
section{{background:#fff;border:1px solid #e6e8f0;border-radius:10px;padding:20px 24px;margin:18px 0}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{padding:9px;border-bottom:1px solid #e6e8f0;text-align:right}}
th:first-child,td:first-child{{text-align:left}} img{{width:100%;border:1px solid #e6e8f0;border-radius:8px}}
.note{{color:#6f768a;font-size:13px}}
</style></head><body><main>
<h1>Final Signal之上的买点框架回测</h1>
<section><h2>Executive Summary</h2>
<ul>
<li><strong>结论：</strong>{recommendation} 回踩型应将20日高点最大回撤从15%收紧至10%，
并要求5日均量不高于20日均量。</li>
<li><strong>回测口径：</strong>信号日收盘确认、次日开盘买入，按3/5/10/20个交易日收盘退出；
仅统计条件首次触发，并计算持有期MAE/MFE。</li>
<li><strong>样本范围：</strong>{start_date:%Y-%m-%d}至{end_date:%Y-%m-%d}，共{trading_days}个交易日；
前60日用于指标预热，20日结果还会损失末端20个交易日。</li>
<li><strong>成本：</strong>净均值按单次往返0.20%估算；表格展示的中位数为未扣成本值。</li>
</ul></section>
<section><h2>三类买点与最终信号比较</h2>
<p>买点框架的价值应同时体现在收益中位数、胜率及不利波动，而不只是平均收益。</p>
<img src="framework_comparison.png" alt="框架比较">
<table><thead><tr><th>框架</th><th>事件数</th><th>5日中位数</th><th>10日中位数</th>
<th>10日胜率</th><th>10日MAE</th><th>10日MFE</th><th>20日中位数</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></section>
<section><h2>回踩条件的阈值稳定性</h2>
<p>热图固定5日/20日均量比不超过1.0，比较最大回撤与均线/AVWAP偏离阈值。
相邻参数均有效才有实施价值，单点最优不应直接采用。</p>
<img src="pullback_sensitivity.png" alt="回踩敏感性">
<table><thead><tr><th>最大回撤</th><th>支撑偏离</th><th>量比</th><th>事件数</th>
<th>10日中位数</th><th>胜率</th><th>MAE</th></tr></thead><tbody>{sensitivity_rows}</tbody></table>
</section>
<section><h2>10交易日冷却期验证</h2>
<p>同一股票同一框架触发后10个交易日内不重复计入，用于降低连续或反复触发导致的样本相关性。</p>
<table><thead><tr><th>框架</th><th>事件数</th><th>10日中位数</th><th>10日胜率</th>
<th>20日中位数</th></tr></thead><tbody>{cooldown_rows}</tbody></table></section>
<section><h2>下一步建议</h2>
<ol>
<li>表现稳定的框架先新增为研究标签，不改动final_signal。</li>
<li>若某框架只提高平均收益、但中位数和胜率不提高，应视为依赖少数大涨股并继续回调。</li>
<li>优先选择参数平台而非历史最优点，再增加板块强度和市场环境分层。</li>
<li>扩展至至少3至5年历史后，才能确定生产阈值和买点评分。</li>
</ol></section>
<section><h2>限制</h2><p class="note">
当前基础股票池是现时手工名单并被回溯应用到历史，存在幸存者偏差；
未处理涨停无法成交、滑点及个股停牌；AVWAP为本研究定义的最近60日突破锚点，不是唯一市场标准。
因此结果用于筛选框架，不代表可直接执行的策略收益。</p></section>
</main></body></html>"""
    (OUTPUT_DIR / "report.html").write_text(html, encoding="utf-8")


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
        signals[signal_columns], on=["code", "date"], how="inner", suffixes=("", "_signal")
    )
    featured = add_features(merged)
    featured = define_frameworks(featured)
    featured = add_event_flags(featured)
    featured = add_forward_metrics(featured)
    featured = featured[
        (featured["stock_day_number"] >= 60)
        & (featured["date"] >= BACKTEST_START_DATE)
    ].copy()

    definitions = {
        "final_entry": "final_entry_event",
        "pullback": "pullback_buy_event",
        "pullback_tuned": "pullback_tuned_buy_event",
        "breakout": "breakout_buy_event",
        "recovery": "recovery_buy_event",
        "any_buy": "any_buy_event",
        "any_tuned": "any_tuned_buy_event",
    }
    summaries = []
    event_frames = []
    event_columns = [
        "code",
        "name",
        "date",
        "signal_source",
        "stock_day_number",
        "qfq_close",
        "entry_open",
        "current_dd20",
        "current_dd60",
        "dev_ma10",
        "dev_ma20",
        "dev_avwap",
        "vol_ratio5_20",
        "event_vol_ratio20",
        "prior_tight10",
        "macd_dif",
        "macd_hist",
        "rps_20",
        "rps_50",
        "rps_120",
        "rps_250",
    ] + [
        column
        for horizon in HORIZONS
        for column in [f"ret_{horizon}d", f"mae_{horizon}d", f"mfe_{horizon}d"]
    ]
    for label, column in definitions.items():
        sample = featured[featured[column]].copy()
        summaries.append(summarize(sample, label))
        sample.insert(0, "framework", label)
        event_frames.append(sample[["framework"] + event_columns])

    summary = pd.DataFrame(summaries)
    events = pd.concat(event_frames, ignore_index=True)
    cooldown_events = apply_cooldown(events)
    cooldown_summary = pd.DataFrame(
        [
            summarize(cooldown_events[cooldown_events["framework"] == label], label)
            for label in definitions
        ]
    )
    sensitivity = sensitivity_table(featured)
    latest = featured[featured["date"] == featured["date"].max()].copy()
    latest_buy = latest[latest["any_tuned_buy"]].copy()

    summary.to_csv(OUTPUT_DIR / "summary.csv", index=False, encoding="utf-8-sig")
    events.to_csv(OUTPUT_DIR / "events.csv", index=False, encoding="utf-8-sig")
    cooldown_events.to_csv(
        OUTPUT_DIR / "events_cooldown_10d.csv", index=False, encoding="utf-8-sig"
    )
    cooldown_summary.to_csv(
        OUTPUT_DIR / "summary_cooldown_10d.csv", index=False, encoding="utf-8-sig"
    )
    sensitivity.to_csv(
        OUTPUT_DIR / "sensitivity.csv", index=False, encoding="utf-8-sig"
    )
    latest_buy.to_csv(
        OUTPUT_DIR / "latest_buy_candidates.csv", index=False, encoding="utf-8-sig"
    )
    make_charts(summary, sensitivity)
    render_report(
        summary,
        sensitivity,
        cooldown_summary,
        pd.to_datetime(featured["date"]).min(),
        pd.to_datetime(featured["date"]).max(),
        int(featured["date"].nunique()),
    )
    print(summary.round(2).to_string(index=False))
    print(
        f"backtest finished: rows={len(featured)}, events={len(events)}, "
        f"latest_buy={len(latest_buy)}, output={OUTPUT_DIR}"
    )


if __name__ == "__main__":
    main()
