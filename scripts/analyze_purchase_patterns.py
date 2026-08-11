from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns


ROOT = Path(__file__).resolve().parents[1]
DAILY_DIR = ROOT / "data" / "daily_qfq"
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
UNIVERSE_PATH = ROOT / "data" / "metadata" / "stock_universe.parquet"
OUTPUT_DIR = ROOT / "outputs" / "purchase_pattern_study"

EVENTS = {
    "301200": ["2026-05-06", "2026-05-08"],
    "600522": ["2026-05-27", "2026-06-01"],
    "002436": ["2026-04-29"],
    "688545": ["2026-06-01", "2026-06-09"],
    "300408": ["2026-05-18"],
    "603061": ["2026-01-05", "2026-04-07", "2026-04-08"],
    "688668": ["2026-04-08"],
    "688531": ["2026-05-15", "2026-05-18"],
}

TOKENS = {
    "surface": "#FCFCFD",
    "panel": "#FFFFFF",
    "ink": "#1F2430",
    "muted": "#6F768A",
    "grid": "#E6E8F0",
    "axis": "#D7DBE7",
    "blue": "#A3BEFA",
    "blue_dark": "#2E4780",
    "gold": "#FFE15B",
    "gold_dark": "#736422",
    "orange": "#F0986E",
    "orange_dark": "#804126",
}


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.sort_values("date").copy()
    close = out["qfq_close"]
    high = out["qfq_high"]
    low = out["qfq_low"]
    volume = out["volume"]
    typical = (high + low + close) / 3.0

    for window in [5, 10, 20, 50, 60, 120, 250]:
        out[f"ma{window}"] = close.rolling(window, min_periods=window).mean()
        out[f"high{window}"] = high.rolling(window, min_periods=1).max()
        out[f"low{window}"] = low.rolling(window, min_periods=1).min()
        out[f"vol_ma{window}"] = volume.rolling(window, min_periods=window).mean()

    out["tight5"] = (
        high.rolling(5, min_periods=5).max() / low.rolling(5, min_periods=5).min() - 1.0
    )
    out["tight10"] = (
        high.rolling(10, min_periods=10).max() / low.rolling(10, min_periods=10).min() - 1.0
    )
    out["vol_slope5"] = volume.rolling(5, min_periods=5).apply(
        lambda values: np.polyfit(np.arange(5), values, 1)[0] / max(np.mean(values), 1.0),
        raw=True,
    )
    out["ema12"] = close.ewm(span=12, adjust=False).mean()
    out["ema26"] = close.ewm(span=26, adjust=False).mean()
    out["macd_dif"] = out["ema12"] - out["ema26"]
    out["macd_dea"] = out["macd_dif"].ewm(span=9, adjust=False).mean()
    out["macd_hist"] = (out["macd_dif"] - out["macd_dea"]) * 2.0
    out["typical"] = typical
    return out


def prior_breakout_anchor(stock: pd.DataFrame, idx: int) -> tuple[int, str]:
    start = max(0, idx - 59)
    prior_high60 = stock["qfq_high"].rolling(60, min_periods=20).max().shift(1)
    candidates = stock.index[start : idx + 1][
        stock.loc[stock.index[start : idx + 1], "qfq_close"]
        > prior_high60.loc[stock.index[start : idx + 1]]
    ]
    if len(candidates):
        return int(candidates[-1]), "breakout"
    window = stock.loc[stock.index[start : idx]]
    return int(window["qfq_close"].idxmax()), "swing_high"


def anchored_vwap(stock: pd.DataFrame, anchor_idx: int, event_idx: int) -> float:
    part = stock.loc[anchor_idx:event_idx]
    weights = part["volume"].fillna(0.0)
    if weights.sum() <= 0:
        return float("nan")
    return float(np.average(part["typical"], weights=weights))


def support_level(stock: pd.DataFrame, idx: int) -> tuple[float, str]:
    row = stock.loc[idx]
    candidates: list[tuple[str, float]] = []
    for label in ["ma10", "ma20", "ma50"]:
        value = row[label]
        if pd.notna(value):
            candidates.append((label.upper(), float(value)))
    left = max(0, idx - 30)
    right = max(left, idx - 5)
    prior = stock.loc[left:right]
    if not prior.empty:
        candidates.append(("前期平台高点", float(prior["qfq_high"].max())))
        candidates.append(("前期平台低点", float(prior["qfq_low"].min())))
    below = [(label, value) for label, value in candidates if value <= row["qfq_close"] * 1.02]
    pool = below or candidates
    return min(pool, key=lambda item: abs(row["qfq_close"] / item[1] - 1.0))[1], min(
        pool, key=lambda item: abs(row["qfq_close"] / item[1] - 1.0)
    )[0]


def event_features(
    stock: pd.DataFrame,
    factors: pd.DataFrame,
    code: str,
    name: str,
    event_date: pd.Timestamp,
) -> tuple[dict[str, object], pd.DataFrame]:
    matches = stock.index[stock["date"].eq(event_date)]
    if len(matches) != 1:
        raise ValueError(f"{code} missing or duplicate event date {event_date.date()}")
    idx = int(matches[0])
    row = stock.loc[idx]
    factor = factors[(factors["code"] == code) & (factors["date"] == event_date)]
    if factor.empty:
        raise ValueError(f"{code} missing factor row {event_date.date()}")
    factor_row = factor.iloc[0]

    anchor_idx, anchor_type = prior_breakout_anchor(stock, idx)
    avwap = anchored_vwap(stock, anchor_idx, idx)
    support, support_type = support_level(stock, idx)
    prior_5 = stock.loc[max(0, idx - 4) : idx]
    prior_10 = stock.loc[max(0, idx - 9) : idx]
    previous_20 = stock.loc[max(0, idx - 20) : idx - 1]

    features: dict[str, object] = {
        "code": code,
        "name": name,
        "event_date": event_date,
        "close": row["qfq_close"],
        "day_return_pct": (row["qfq_close"] / stock.loc[idx - 1, "qfq_close"] - 1.0) * 100,
        "rps20": factor_row["rps_20"],
        "rps30": factor_row["rps_30"],
        "rps50": factor_row["rps_50"],
        "rps120": factor_row["rps_120"],
        "rps250": factor_row["rps_250"],
        "ret20_pct": factor_row["ret_20"] * 100,
        "ret60_pct": (row["qfq_close"] / stock.loc[max(0, idx - 60), "qfq_close"] - 1.0) * 100,
        "ret120_pct": factor_row["ret_120"] * 100,
        "ret250_pct": factor_row["ret_250"] * 100,
        "dev_ma10_pct": (row["qfq_close"] / row["ma10"] - 1.0) * 100,
        "dev_ma20_pct": (row["qfq_close"] / row["ma20"] - 1.0) * 100,
        "dev_ma50_pct": (row["qfq_close"] / row["ma50"] - 1.0) * 100,
        "dd20_pct": (row["qfq_close"] / row["high20"] - 1.0) * 100,
        "dd60_pct": (row["qfq_close"] / row["high60"] - 1.0) * 100,
        "dd120_pct": (row["qfq_close"] / row["high120"] - 1.0) * 100,
        "dd250_pct": (row["qfq_close"] / row["high250"] - 1.0) * 100,
        "tight5_pct": row["tight5"] * 100,
        "tight10_pct": row["tight10"] * 100,
        "vol5_to20": row["vol_ma5"] / row["vol_ma20"],
        "vol_event_to20": row["volume"] / row["vol_ma20"],
        "vol_slope5": row["vol_slope5"],
        "down_volume_days_5": int((prior_5["volume"].diff() < 0).sum()),
        "close_range5_pct": (
            prior_5["qfq_close"].max() / prior_5["qfq_close"].min() - 1.0
        )
        * 100,
        "close_range10_pct": (
            prior_10["qfq_close"].max() / prior_10["qfq_close"].min() - 1.0
        )
        * 100,
        "avwap": avwap,
        "dev_avwap_pct": (row["qfq_close"] / avwap - 1.0) * 100,
        "avwap_anchor_date": stock.loc[anchor_idx, "date"],
        "avwap_anchor_type": anchor_type,
        "support_type": support_type,
        "support_level": support,
        "dev_support_pct": (row["qfq_close"] / support - 1.0) * 100,
        "macd_dif": row["macd_dif"],
        "macd_dea": row["macd_dea"],
        "macd_hist": row["macd_hist"],
        "macd_above_zero": bool(row["macd_dif"] > 0),
        "macd_hist_rising": bool(row["macd_hist"] > stock.loc[idx - 1, "macd_hist"]),
        "prior20_breakout_pct": (
            row["qfq_close"] / previous_20["qfq_high"].max() - 1.0
        )
        * 100,
    }
    for horizon in [1, 3, 5, 10, 20]:
        future_idx = idx + horizon
        features[f"fwd{horizon}_pct"] = (
            (stock.loc[future_idx, "qfq_close"] / row["qfq_close"] - 1.0) * 100
            if future_idx < len(stock)
            else np.nan
        )

    window = stock.loc[max(0, idx - 25) : min(len(stock) - 1, idx + 5)].copy()
    window["code"] = code
    window["name"] = name
    window["event_date"] = event_date
    window["relative_day"] = np.arange(window.index[0] - idx, window.index[-1] - idx + 1)
    window["indexed_close"] = window["qfq_close"] / row["qfq_close"] * 100.0
    return features, window


def classify_setup(row: pd.Series) -> str:
    tags = []
    if row["dd20_pct"] >= -5:
        tags.append("近20日高位浅回撤")
    elif row["dd20_pct"] >= -10:
        tags.append("近20日温和回撤")
    if abs(row["dev_ma10_pct"]) <= 2.5:
        tags.append("贴近MA10")
    if abs(row["dev_ma20_pct"]) <= 3.5:
        tags.append("贴近MA20")
    if row["tight5_pct"] <= 8:
        tags.append("5日紧凑")
    if row["vol5_to20"] <= 0.8:
        tags.append("量能收缩")
    if abs(row["dev_avwap_pct"]) <= 3:
        tags.append("贴近突破AVWAP")
    if row["macd_above_zero"] and row["macd_hist_rising"]:
        tags.append("MACD零轴上改善")
    elif row["macd_above_zero"]:
        tags.append("MACD零轴上")
    return "、".join(tags) if tags else "强势但未呈现典型收缩买点"


def save_charts(events: pd.DataFrame, windows: pd.DataFrame) -> None:
    sns.set_theme(
        style="whitegrid",
        rc={
            "figure.facecolor": TOKENS["surface"],
            "axes.facecolor": TOKENS["panel"],
            "grid.color": TOKENS["grid"],
            "axes.edgecolor": TOKENS["axis"],
            "font.family": "sans-serif",
            "font.sans-serif": ["Microsoft YaHei", "SimHei", "Segoe UI", "DejaVu Sans"],
        },
    )

    heat_cols = [
        "rps20",
        "rps50",
        "rps120",
        "dd20_pct",
        "dev_ma10_pct",
        "dev_ma20_pct",
        "tight5_pct",
        "vol5_to20",
        "dev_avwap_pct",
    ]
    matrix = events.set_index("event_label")[heat_cols].copy()
    z = (matrix - matrix.mean()) / matrix.std(ddof=0).replace(0, 1)
    fig, ax = plt.subplots(figsize=(12, 8))
    cmap = sns.blend_palette(
        [TOKENS["orange"], TOKENS["panel"], TOKENS["blue"]], as_cmap=True
    )
    sns.heatmap(z, cmap=cmap, center=0, linewidths=0.8, linecolor="white", ax=ax)
    ax.set_title("事件日多周期与收缩特征（标准化）", loc="left", fontsize=15, weight="bold")
    ax.set_xlabel("指标")
    ax.set_ylabel("股票与最佳购买日期")
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "event_feature_heatmap.png", dpi=180, bbox_inches="tight")
    plt.close(fig)

    event_order = list(events["event_label"])
    ncols = 3
    nrows = int(np.ceil(len(event_order) / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(15, nrows * 3.2), sharex=True)
    axes = np.array(axes).reshape(-1)
    for ax, label in zip(axes, event_order):
        part = windows[windows["event_label"] == label]
        ax.plot(
            part["relative_day"],
            part["indexed_close"],
            color=TOKENS["blue_dark"],
            linewidth=1.4,
        )
        ax.axvline(0, color=TOKENS["orange_dark"], linestyle="--", linewidth=1.0)
        ax.axhline(100, color=TOKENS["muted"], linestyle=":", linewidth=0.8)
        ax.set_title(label, fontsize=9)
        ax.set_ylabel("事件日=100")
        ax.set_xlabel("相对交易日")
    for ax in axes[len(event_order) :]:
        ax.axis("off")
    fig.suptitle("最佳购买日前25日至后5日价格路径", x=0.02, ha="left", fontsize=15, weight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(OUTPUT_DIR / "event_price_windows.png", dpi=180, bbox_inches="tight")
    plt.close(fig)


def render_report(events: pd.DataFrame) -> None:
    common = {
        "rps50_ge90": int((events["rps50"] >= 90).sum()),
        "rps120_ge90": int((events["rps120"] >= 90).sum()),
        "dd20_le10": int((events["dd20_pct"] >= -10).sum()),
        "near_ma": int(
            ((events["dev_ma10_pct"].abs() <= 3) | (events["dev_ma20_pct"].abs() <= 4)).sum()
        ),
        "volume_contract": int((events["vol5_to20"] <= 0.85).sum()),
        "tight": int((events["tight5_pct"] <= 10).sum()),
        "avwap": int((events["dev_avwap_pct"].abs() <= 4).sum()),
    }

    rows = []
    for _, row in events.iterrows():
        rows.append(
            "<tr>"
            f"<td>{row['code']} {row['name']}</td>"
            f"<td>{row['event_date']:%Y-%m-%d}</td>"
            f"<td>{row['rps20']:.1f}/{row['rps50']:.1f}/{row['rps120']:.1f}/{row['rps250']:.1f}</td>"
            f"<td>{row['dd20_pct']:.1f}% / {row['dd60_pct']:.1f}%</td>"
            f"<td>{row['dev_ma10_pct']:+.1f}% / {row['dev_ma20_pct']:+.1f}%</td>"
            f"<td>{row['vol5_to20']:.2f}</td>"
            f"<td>{row['tight5_pct']:.1f}%</td>"
            f"<td>{row['dev_avwap_pct']:+.1f}%</td>"
            f"<td>{row['setup_tags']}</td>"
            "</tr>"
        )

    stock_sections = []
    for (code, name), part in events.groupby(["code", "name"], sort=False):
        bullets = []
        for _, row in part.sort_values("event_date").iterrows():
            macd_text = (
                "MACD在零轴上且柱体改善"
                if row["macd_above_zero"] and row["macd_hist_rising"]
                else ("MACD在零轴上" if row["macd_above_zero"] else "MACD仍在零轴下")
            )
            bullets.append(
                f"<li><strong>{row['event_date']:%Y-%m-%d}</strong>："
                f"RPS20/50/120/250={row['rps20']:.1f}/{row['rps50']:.1f}/"
                f"{row['rps120']:.1f}/{row['rps250']:.1f}；"
                f"距20日高点{row['dd20_pct']:.1f}%，距MA10/20为"
                f"{row['dev_ma10_pct']:+.1f}%/{row['dev_ma20_pct']:+.1f}%；"
                f"5日量比20日均量={row['vol5_to20']:.2f}，5日振幅={row['tight5_pct']:.1f}%；"
                f"距突破AVWAP={row['dev_avwap_pct']:+.1f}%，最近支撑为{row['support_type']}"
                f"（偏离{row['dev_support_pct']:+.1f}%）；{macd_text}。"
                f"<br><em>形态归纳：{row['setup_tags']}</em></li>"
            )
        stock_sections.append(f"<section><h2>{code} {name}</h2><ul>{''.join(bullets)}</ul></section>")

    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>最佳购买日期形态研究</title>
<style>
body{{font-family:"Microsoft YaHei","Segoe UI",sans-serif;background:#fcfcfd;color:#1f2430;margin:0}}
main{{max-width:1180px;margin:auto;padding:36px 28px 64px}}
h1{{font-size:30px;margin:0 0 24px}} h2{{font-size:20px;margin-top:30px}}
section{{background:#fff;border:1px solid #e6e8f0;border-radius:10px;padding:20px 24px;margin:18px 0}}
.summary li{{margin:10px 0}} img{{width:100%;border:1px solid #e6e8f0;border-radius:8px}}
table{{width:100%;border-collapse:collapse;font-size:12px}} th,td{{padding:8px;border-bottom:1px solid #e6e8f0;text-align:right}}
th:first-child,td:first-child,th:last-child,td:last-child{{text-align:left}} .scroll{{overflow-x:auto}}
em{{color:#6f768a}} .note{{color:#6f768a;font-size:13px}}
</style>
</head>
<body><main>
<h1>最佳购买日期形态研究</h1>
<section class="summary"><h2>Executive Summary</h2>
<ul>
<li><strong>这些买点首先是强势股的整理买点，而不是低位反转。</strong>
{common['rps50_ge90']}/{len(events)}个事件的RPS50不低于90，
{common['rps120_ge90']}/{len(events)}个事件的RPS120不低于90。</li>
<li><strong>最稳定的共同位置是“高位浅回撤并重新贴近短期成本”。</strong>
{common['dd20_le10']}/{len(events)}个事件距20日高点不超过10%，
{common['near_ma']}/{len(events)}个事件贴近MA10或MA20。</li>
<li><strong>紧凑和缩量经常出现，但不是每个买点都必须同时满足。</strong>
{common['tight']}/{len(events)}个事件5日振幅不超过10%，
{common['volume_contract']}/{len(events)}个事件5日均量低于20日均量的85%。</li>
<li><strong>突破AVWAP可作为新增确认因子。</strong>
{common['avwap']}/{len(events)}个事件距离最近突破锚定AVWAP不超过4%，
适合识别回踩成本区后重新转强的买点。</li>
</ul></section>
<section><h2>多周期与收缩特征</h2>
<p>热图用于比较每个事件在强度、回撤、均线位置、量能和AVWAP位置上的相对特征；
蓝色代表相对更高，橙色代表相对更低。不同指标的“高”不都代表更好，应结合表格中的原值判断。</p>
<img src="event_feature_heatmap.png" alt="事件特征热图"></section>
<section><h2>买点前后的价格路径</h2>
<p>多数事件在购买日前经历强势上涨后的横向或浅幅回撤，事件日附近重新转强。
多日期样本通常代表一个买入窗口，而非只有单日有效。</p>
<img src="event_price_windows.png" alt="事件价格窗口"></section>
<section><h2>事件特征明细</h2><div class="scroll"><table>
<thead><tr><th>股票</th><th>日期</th><th>RPS20/50/120/250</th><th>距20/60日高点</th>
<th>距MA10/20</th><th>量比5/20</th><th>5日振幅</th><th>距AVWAP</th><th>形态标签</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></section>
{''.join(stock_sections)}
<section><h2>建议形成的新买点框架</h2>
<ol>
<li><strong>强度层：</strong>RPS50、RPS120至少一个处于90以上，优先两者同时较高。</li>
<li><strong>位置层：</strong>距20或60日高点回撤不深，同时价格靠近MA10、MA20或突破AVWAP。</li>
<li><strong>收缩层：</strong>5日价格区间收窄，5日均量低于20日均量，或回调期间量能趋势下降。</li>
<li><strong>触发层：</strong>MACD柱体转强、收盘重新站上短均线、或突破紧凑区上沿。</li>
<li><strong>支撑层：</strong>确认买点下方存在MA20、AVWAP或前期平台上沿，便于定义失效位。</li>
</ol></section>
<section><h2>进一步需要验证的问题</h2>
<p>本研究是13个指定事件的描述性归纳，不是无偏回测。下一步应把这些因子应用到全部历史最终信号，
检验哪些条件能提高未来5/10/20日收益，并按市场环境、板块强度和首次触发状态分层。</p></section>
<section><h2>口径与限制</h2>
<p class="note">价格采用本地通达信前复权日线；短/中/长周期分别使用20、60、120/250交易日。
AVWAP锚定最近60日有效突破日，无突破时使用最近60日收盘高点。
成交量和MACD为事件日可观察数据，不使用事件日之后的数据构造特征。</p></section>
</main></body></html>"""
    (OUTPUT_DIR / "report.html").write_text(html, encoding="utf-8")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    factors = pd.read_parquet(FACTORS_PATH)
    factors["date"] = pd.to_datetime(factors["date"])
    names = (
        pd.read_parquet(UNIVERSE_PATH, columns=["code", "name"])
        .drop_duplicates("code")
        .set_index("code")["name"]
        .to_dict()
    )

    event_rows = []
    windows = []
    for code, dates in EVENTS.items():
        stock = add_indicators(pd.read_parquet(DAILY_DIR / f"{code}.parquet"))
        stock["date"] = pd.to_datetime(stock["date"])
        stock = stock.reset_index(drop=True)
        for value in dates:
            row, window = event_features(
                stock, factors, code, names.get(code, ""), pd.Timestamp(value)
            )
            event_rows.append(row)
            windows.append(window)

    events = pd.DataFrame(event_rows)
    events["setup_tags"] = events.apply(classify_setup, axis=1)
    events["event_label"] = (
        events["code"] + " " + events["event_date"].dt.strftime("%m-%d")
    )
    windows_df = pd.concat(windows, ignore_index=True)
    windows_df["event_label"] = (
        windows_df["code"] + " " + windows_df["event_date"].dt.strftime("%m-%d")
    )

    events.to_csv(OUTPUT_DIR / "event_features.csv", index=False, encoding="utf-8-sig")
    windows_df.to_csv(
        OUTPUT_DIR / "event_windows.csv", index=False, encoding="utf-8-sig"
    )
    save_charts(events, windows_df)
    render_report(events)
    print(
        f"purchase-pattern study finished: events={len(events)}, "
        f"stocks={events['code'].nunique()}, output={OUTPUT_DIR}"
    )


if __name__ == "__main__":
    main()
