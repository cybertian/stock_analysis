from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib import font_manager
import mplfinance as mpf
import pandas as pd
import seaborn as sns


ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "data" / "company_analysis" / "external_profiles_cache.parquet"
DAILY_QFQ_DIR = ROOT / "data" / "daily_qfq"
FONT = "Microsoft YaHei"
FONT_PATH = Path("C:/Windows/Fonts/msyh.ttc")


def esc(value: object) -> str:
    if pd.isna(value):
        return ""
    return html.escape(str(value))


def pct(value: object) -> str:
    return f"{float(value):+.2f}%"


def value_or(row: object, name: str, fallback: str, default: object = pd.NA) -> object:
    value = getattr(row, name, default)
    if pd.isna(value):
        value = getattr(row, fallback, default)
    return value


def load_report_data(screen_path: Path) -> pd.DataFrame:
    screen = pd.read_csv(screen_path, dtype={"code": str})
    screen["code"] = screen["code"].str.zfill(6)
    profiles = pd.read_parquet(PROFILE_PATH)
    profiles["code"] = profiles["code"].astype(str).str.zfill(6)
    profile_columns = [
        "code",
        "external_industry",
        "eastmoney_industry_hierarchy",
        "concepts",
        "main_business",
        "product_names",
        "market_impression",
        "classification_source",
        "business_source",
        "fetched_at",
    ]
    merged = screen.merge(
        profiles[profile_columns].drop_duplicates("code", keep="last"),
        on="code",
        how="left",
    )
    if merged["market_impression"].isna().any():
        missing = merged.loc[merged["market_impression"].isna(), "code"].tolist()
        raise RuntimeError(f"Missing external profiles for: {', '.join(missing)}")
    return merged.sort_values("rank").reset_index(drop=True)


def make_industry_chart(frame: pd.DataFrame, output: Path) -> None:
    font = font_manager.FontProperties(fname=str(FONT_PATH)) if FONT_PATH.exists() else None
    counts = frame["external_industry"].fillna("未分类").value_counts().head(12).sort_values()
    fig, ax = plt.subplots(figsize=(10.5, 6.2), facecolor="white")
    sns.barplot(
        x=counts.values,
        y=counts.index,
        hue=counts.index,
        palette="Blues_d",
        legend=False,
        ax=ax,
    )
    ax.set_xlabel("股票数量", fontproperties=font)
    ax.set_ylabel("")
    ax.set_title(
        "入选股票外部行业分布（前12）",
        loc="left",
        fontsize=15,
        fontweight="bold",
        fontproperties=font,
    )
    for label in ax.get_yticklabels():
        label.set_fontproperties(font)
    ax.grid(axis="x", alpha=0.2)
    for patch, value in zip(ax.patches, counts.values):
        ax.text(
            value + 0.1,
            patch.get_y() + patch.get_height() / 2,
            str(value),
            va="center",
            fontproperties=font,
        )
    sns.despine(ax=ax)
    fig.tight_layout()
    fig.savefig(output, dpi=180, bbox_inches="tight")
    plt.close(fig)


def make_stock_chart(
    code: str,
    name: str,
    signal_date: object,
    output: Path,
) -> None:
    source = DAILY_QFQ_DIR / f"{code}.parquet"
    prices = pd.read_parquet(
        source,
        columns=["date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume"],
    )
    prices["date"] = pd.to_datetime(prices["date"])
    prices = prices.sort_values("date").drop_duplicates("date", keep="last")
    end_date = prices["date"].max()
    prices = prices.loc[prices["date"] >= end_date - pd.DateOffset(months=5)].copy()
    prices = prices.rename(
        columns={
            "qfq_open": "Open",
            "qfq_high": "High",
            "qfq_low": "Low",
            "qfq_close": "Close",
            "volume": "Volume",
        }
    ).set_index("date")

    signal = pd.Timestamp(signal_date)
    vlines = None
    if prices.index.min() <= signal <= prices.index.max():
        vlines = dict(vlines=[signal], colors="#d1495b", linewidths=1.1, alpha=0.9)

    market_colors = mpf.make_marketcolors(
        up="#d62728",
        down="#168f48",
        edge="inherit",
        wick="inherit",
        volume="inherit",
    )
    style = mpf.make_mpf_style(
        marketcolors=market_colors,
        gridstyle="--",
        gridcolor="#d9deea",
        facecolor="white",
        figcolor="white",
        rc={
            "font.family": FONT,
            "axes.labelcolor": "#4b5565",
            "xtick.color": "#5f6878",
            "ytick.color": "#5f6878",
        },
    )
    kwargs = dict(
        type="candle",
        style=style,
        mav=(10, 20),
        volume=True,
        title=f"{name} ({code})  近5个月前复权日线",
        ylabel="前复权价格",
        ylabel_lower="成交量",
        figsize=(10.6, 5.1),
        tight_layout=True,
        savefig=dict(fname=str(output), dpi=155, bbox_inches="tight"),
    )
    if vlines:
        kwargs["vlines"] = vlines
    mpf.plot(prices, **kwargs)


def make_stock_charts(frame: pd.DataFrame, output_dir: Path) -> pd.DataFrame:
    charts_dir = output_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    result = frame.copy()
    chart_files = []
    for row in result.itertuples(index=False):
        chart_name = f"{int(row.rank):02d}_{row.code}.png"
        make_stock_chart(
            code=row.code,
            name=row.name,
            signal_date=row.signal_date,
            output=charts_dir / chart_name,
        )
        chart_files.append(f"charts/{chart_name}")
    result["chart_file"] = chart_files
    return result


def overview_rows(frame: pd.DataFrame) -> str:
    rows = []
    for row in frame.itertuples(index=False):
        ma_deviation = value_or(row, "ma_deviation_pct", "ma10_deviation_pct")
        rows.append(
            "<tr>"
            f"<td>{int(row.rank)}</td>"
            f"<td>{esc(row.code)}</td>"
            f"<td>{esc(row.name)}</td>"
            f"<td>{esc(row.signal_date)}</td>"
            f"<td>{pct(row.drawdown_window_pct)}</td>"
            f"<td>{pct(ma_deviation)}</td>"
            f"<td>{row.rps_20:.2f}</td>"
            f"<td>{row.rps_30:.2f}</td>"
            f"<td>{row.rps_50:.2f}</td>"
            f"<td>{esc(row.external_industry)}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def stock_cards(frame: pd.DataFrame) -> str:
    cards = []
    drawdown_label = "三周回撤" if "near_ma" in frame.columns else "两周回撤"
    for row in frame.itertuples(index=False):
        concepts = esc(row.concepts) or "暂无精确概念标签"
        products = esc(row.product_names) or "暂无可解析产品名称"
        ma_label = esc(getattr(row, "near_ma", "MA10")) or "MA10"
        ma_deviation = value_or(row, "ma_deviation_pct", "ma10_deviation_pct")
        has_adr = all(hasattr(row, column) for column in ("adr3", "adr5", "adr10"))
        adr_metric = (
            f"<div><span>ADR3 / 5 / 10</span>"
            f"<strong>{row.adr3:.2f} / {row.adr5:.2f} / {row.adr10:.2f}</strong></div>"
            if has_adr
            else f"<div><span>附近均线</span><strong>{ma_label}</strong></div>"
        )
        cards.append(
            f"""
<section class="stock-card">
  <div class="stock-head">
    <div>
      <span class="rank">#{int(row.rank)}</span>
      <h3>{esc(row.name)} <span>{esc(row.code)}</span></h3>
      <p>{esc(row.external_industry)} · 信号日期 {esc(row.signal_date)}</p>
    </div>
    <div class="drawdown">{pct(row.drawdown_window_pct)}<small>{drawdown_label}</small></div>
  </div>
  <div class="metrics">
    <div><span>收盘价</span><strong>{row.qfq_close:.2f}</strong></div>
    <div><span>{ma_label}偏离</span><strong>{pct(ma_deviation)}</strong></div>
    {adr_metric}
    <div><span>RPS20 / 30 / 50</span><strong>{row.rps_20:.2f} / {row.rps_30:.2f} / {row.rps_50:.2f}</strong></div>
    <div><span>RPS120 / 250</span><strong>{row.rps_120:.2f} / {row.rps_250:.2f}</strong></div>
  </div>
  <img class="stock-chart" src="{esc(row.chart_file)}" alt="{esc(row.name)}近5个月日线图">
  <div class="profile">
    <p><b>概念标签：</b>{concepts}</p>
    <p><b>核心产品：</b>{products}</p>
    <p><b>市场印象：</b>{esc(row.market_impression)}</p>
  </div>
</section>
"""
        )
    return "\n".join(cards)


def build_html(frame: pd.DataFrame, output_dir: Path, screen_path: Path) -> Path:
    frame = make_stock_charts(frame, output_dir)
    date_match = re.search(r"\d{4}-\d{2}-\d{2}", screen_path.name)
    report_date = date_match.group(0) if date_match else str(frame["signal_date"].max())
    industry_chart = output_dir / "industry_distribution.png"
    make_industry_chart(frame, industry_chart)
    median_drawdown = frame["drawdown_window_pct"].median()
    deviation_column = (
        "ma_deviation_pct" if "ma_deviation_pct" in frame.columns else "ma10_deviation_pct"
    )
    median_ma10 = frame[deviation_column].median()
    high_rps = int(((frame["rps_20"] > 98) | (frame["rps_30"] > 98)).sum())
    top_industries = "、".join(frame["external_industry"].value_counts().head(5).index)
    is_qsxg_screen = "near_ma" in frame.columns
    if is_qsxg_screen:
        subtitle_order = "按三周最高点至其后最低点回撤由浅到深"
        criteria = (
            "最近三周内出现过一次QSXG信号，且此前1个月内未出现同类信号；"
            "当前价格位于10日线或20日线上下3%以内；"
            "按三周窗口内最高点至其后最低点回撤排序，并过滤回撤超过20%的股票。"
        )
        deviation_label = "附近均线偏离中位数"
        drawdown_header = "三周回撤"
        deviation_header = "均线偏离"
    else:
        subtitle_order = "按两周最高点至其后最低点回撤由浅到深"
        criteria = (
            "最近10个交易日出现过最终选股信号；窗口内 RPS20 或 RPS30 曾严格大于98；"
            "当前 ADR5>ADR3 或 ADR10>ADR5；最近3个交易日不是连续上涨；"
            "两周回撤不超过20%。"
        )
        deviation_label = "MA10偏离中位数"
        drawdown_header = "两周回撤"
        deviation_header = "MA10偏离"
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>个股综合筛选报告</title>
<style>
@page {{ size: A4; margin: 14mm 13mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; color: #1f2430; font-family: "Microsoft YaHei", "Segoe UI", sans-serif; font-size: 12px; line-height: 1.55; }}
main {{ max-width: 1100px; margin: auto; }}
h1 {{ font-size: 30px; margin: 0 0 6px; }}
.subtitle {{ color: #6f768a; margin-bottom: 22px; }}
.summary {{ background: #f2f5fb; border-left: 5px solid #365b9d; padding: 15px 18px; margin-bottom: 16px; }}
.summary h2 {{ margin: 0 0 8px; }}
.metric-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 14px 0 20px; }}
.metric-box {{ border: 1px solid #d9deea; padding: 12px; }}
.metric-box span {{ color: #737b8f; display: block; }}
.metric-box strong {{ font-size: 22px; }}
.chart {{ width: 100%; max-width: 820px; display: block; margin: 10px auto 20px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 10px; }}
th, td {{ border-bottom: 1px solid #dfe3eb; padding: 5px 4px; text-align: right; }}
th:nth-child(2), td:nth-child(2), th:nth-child(3), td:nth-child(3), th:last-child, td:last-child {{ text-align: left; }}
thead {{ background: #edf1f8; }}
.stock-card {{ page-break-inside: avoid; border: 1px solid #dce1eb; border-radius: 7px; padding: 13px 15px; margin: 12px 0; }}
.stock-head {{ display: flex; justify-content: space-between; gap: 12px; border-bottom: 1px solid #e5e8ef; padding-bottom: 8px; }}
.stock-head h3 {{ display: inline; margin: 0; font-size: 18px; }}
.stock-head h3 span {{ color: #697286; font-size: 12px; }}
.stock-head p {{ margin: 3px 0 0; color: #697286; }}
.rank {{ color: #365b9d; font-weight: bold; margin-right: 6px; }}
.drawdown {{ font-size: 20px; font-weight: bold; text-align: right; }}
.drawdown small {{ display: block; color: #7a8292; font-size: 10px; font-weight: normal; }}
.metrics {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 7px; margin: 10px 0; }}
.metrics div {{ background: #f7f8fb; padding: 7px; }}
.metrics span {{ display: block; color: #737b8f; font-size: 10px; }}
.metrics strong {{ font-size: 12px; }}
.stock-chart {{ width: 100%; display: block; margin: 8px auto 10px; }}
.profile p {{ margin: 5px 0; }}
.note {{ color: #6f768a; font-size: 10px; margin-top: 20px; }}
@media print {{ .stock-card {{ break-inside: avoid; }} }}
</style>
</head>
<body><main>
<h1>个股综合筛选报告</h1>
<div class="subtitle">数据日期：{report_date} · 入选股票：{len(frame)}只 · {subtitle_order}</div>
<section class="summary">
  <h2>筛选口径</h2>
  <p>{criteria}</p>
  <p>入选行业主要集中于：{esc(top_industries)}。技术指标用于筛选与排序，外部公司画像用于理解业务属性，不构成投资建议。</p>
</section>
<div class="metric-grid">
  <div class="metric-box"><span>入选数量</span><strong>{len(frame)}</strong></div>
  <div class="metric-box"><span>回撤中位数</span><strong>{median_drawdown:.2f}%</strong></div>
  <div class="metric-box"><span>{deviation_label}</span><strong>{median_ma10:+.2f}%</strong></div>
  <div class="metric-box"><span>当前RPS20/30&gt;98</span><strong>{high_rps}</strong></div>
</div>
<img class="chart" src="{industry_chart.name}" alt="行业分布">
<h2>股票总览</h2>
<table>
<thead><tr><th>排名</th><th>代码</th><th>名称</th><th>信号日期</th><th>{drawdown_header}</th><th>{deviation_header}</th><th>RPS20</th><th>RPS30</th><th>RPS50</th><th>外部行业</th></tr></thead>
<tbody>{overview_rows(frame)}</tbody>
</table>
<h2>个股画像</h2>
{stock_cards(frame)}
<p class="note">数据源：本地通达信前复权行情及信号因子；东方财富F10核心题材；同花顺主营介绍。筛选源文件：{esc(screen_path.name)}。</p>
</main></body></html>"""
    html_path = output_dir / "个股综合筛选报告_2026-06-11.html"
    html_path.write_text(document, encoding="utf-8")
    merged_path = output_dir / "个股综合筛选明细_2026-06-11.csv"
    frame.to_csv(merged_path, index=False, encoding="utf-8-sig")
    return html_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screen", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    frame = load_report_data(args.screen)
    html_path = build_html(frame, args.output_dir, args.screen)
    print(f"rows={len(frame)} profiles={frame['market_impression'].notna().sum()}")
    print(html_path)


if __name__ == "__main__":
    main()
