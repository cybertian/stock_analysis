from __future__ import annotations

import argparse
import html
import json
import sys
import textwrap
from datetime import datetime, timezone, timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


INK = "#1F2430"
MUTED = "#6F768A"
GRID = "#E6E8F0"
AXIS = "#D7DBE7"
BLUE = "#A3BEFA"
BLUE_DARK = "#2E4780"
ORANGE = "#F0986E"
OLIVE = "#A3D576"
FONT = "Microsoft YaHei"
REPORT_TITLE = "A股市场与板块决策报告"


def pct(value: float) -> str:
    return f"{value:+.2f}%"


def pct_class(value: float) -> str:
    return "pct-up" if float(value) >= 0 else "pct-down"


def pct_cell(value: float) -> str:
    return f"<span class='{pct_class(value)}'>{pct(value)}</span>"


def score(value: float) -> str:
    return f"{value:.2f}"


def esc(value: object) -> str:
    return html.escape(str(value or ""))


def format_generated_at(value: object) -> str:
    if value:
        dt = datetime.fromisoformat(str(value))
    else:
        dt = datetime.now(timezone(timedelta(hours=8)))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
    return dt.strftime("%Y-%m-%d %H:%M:%S %z")


def stock_links(value: object, limit: int = 5) -> str:
    links = []
    items = [item.strip() for item in str(value or "").split("、") if item.strip()]
    for item in items[:limit]:
        item = item.strip()
        if not item:
            continue
        if "(" not in item or ")" not in item:
            links.append(esc(item))
            continue
        name, _, rest = item.rpartition("(")
        code = rest.rstrip(")").strip()
        if not code.isdigit() or len(code) != 6:
            links.append(esc(item))
            continue
        label = f"{esc(name)}({code})"
        links.append(
            f'<a class="stock-link" href="/chart.html?code={code}&amp;watchlist=final'
            f'&amp;returnView=sector-analysis&amp;returnReport=market-decision" '
            f'target="_blank" rel="noopener">{label}</a>'
        )
    if len(items) > limit:
        links.append(f"等 {len(items)} 只")
    return "、".join(links) or "-"


def add_chart_header(fig, ax, title: str, subtitle: str) -> None:
    ax.set_title("")
    fig.subplots_adjust(top=0.78)
    left = ax.get_position().x0
    fig.text(
        left, 0.97, title, ha="left", va="top",
        fontsize=15, fontweight="semibold", color=INK,
    )
    fig.text(
        left, 0.90, textwrap.fill(subtitle, 72), ha="left", va="top",
        fontsize=10, color=MUTED,
    )
    sns.despine(ax=ax)


def make_status_chart(rows: list[dict], output: Path, latest_date: str) -> None:
    frame = pd.DataFrame(rows).copy()
    frame["sector_count"] = pd.to_numeric(frame["sector_count"])
    frame["label"] = frame.apply(
        lambda row: f"{int(row['sector_count'])} ({row['sector_share_pct']:.1f}%)",
        axis=1,
    )
    colors = [BLUE, OLIVE, ORANGE, "#C5CAD3", "#E2E5EA"]
    palette = dict(zip(frame["momentum_status"], colors))

    fig, ax = plt.subplots(figsize=(10.4, 4.8), facecolor="white")
    sns.barplot(
        data=frame,
        x="momentum_status",
        y="sector_count",
        hue="momentum_status",
        palette=palette,
        legend=False,
        ax=ax,
        edgecolor=INK,
        linewidth=0.8,
    )
    for patch, label in zip(ax.patches, frame["label"]):
        ax.text(
            patch.get_x() + patch.get_width() / 2,
            patch.get_height() + 3,
            label,
            ha="center",
            va="bottom",
            fontsize=9,
            color=INK,
        )
    ax.set_xlabel("")
    ax.set_ylabel("板块数")
    ax.set_ylim(0, max(frame["sector_count"]) * 1.2)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.xaxis.grid(False)
    add_chart_header(
        fig,
        ax,
        "板块动量状态分布",
        f"{latest_date}，行业与概念板块；状态反映相对强弱和变化方向，不等同于交易建议。",
    )
    fig.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def table_html(rows: list[dict], title: str, subtitle: str, limit: int = 10) -> str:
    body = []
    for row in rows[:limit]:
        stocks = stock_links(row.get("representative_stocks"))
        body.append(
            "<tr>"
            f"<td class='name'>{esc(row['group_name'])}</td>"
            f"<td class='num movement'>{pct_cell(row['day_return_pct'])}</td>"
            f"<td class='num movement'>{pct_cell(row['ret_5_pct'])}</td>"
            f"<td class='num movement'>{pct_cell(row['ret_20_pct'])}</td>"
            f"<td class='num'>{score(row['momentum_score'])}</td>"
            f"<td class='num'>{int(row['signal_stock_count'])}</td>"
            f"<td class='stocks'>{stocks}</td>"
            "</tr>"
        )
    if not body:
        body.append("<tr><td colspan='7'>当前没有符合该口径的板块。</td></tr>")
    return f"""
    <section class="report-section">
      <h2>{esc(title)}</h2>
      <p class="section-note">{esc(subtitle)}</p>
      <div class="table-scroll">
      <table>
        <thead><tr>
          <th>板块</th><th>当日</th><th>5日</th><th>20日</th>
          <th>动量分</th><th>信号股数</th><th>代表个股</th>
        </tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table>
      </div>
    </section>
    """


def group_names(rows: list[dict], limit: int = 5) -> str:
    names = [str(row.get("group_name") or "").strip() for row in rows[:limit]]
    return "、".join(name for name in names if name) or "暂无"


def breadth_assessment(breadth: dict) -> tuple[str, str]:
    up_share = breadth["up_share_pct"]
    median = breadth["median_day_pct"]
    if up_share >= 70 and median > 0:
        return (
            "板块广度显著修复",
            f"{breadth['up_count']} 个板块上涨，上涨占比 {up_share:.1f}%，"
            f"板块单日收益中位数为 {pct(median)}。短线风险偏好明显回升，"
            "但仍需区分趋势延续与超跌反弹。",
        )
    if up_share <= 30 and median < 0:
        return (
            "板块广度偏弱",
            f"仅 {breadth['up_count']} 个板块上涨，上涨占比 {up_share:.1f}%，"
            f"板块单日收益中位数为 {pct(median)}。执行上应收缩暴露，"
            "优先保留中期趋势与个股信号同时确认的方向。",
        )
    return (
        "板块呈结构性分化",
        f"{breadth['up_count']} 个板块上涨，上涨占比 {up_share:.1f}%，"
        f"板块单日收益中位数为 {pct(median)}。广度不支持全面进攻或全面防守，"
        "更适合按趋势质量和信号覆盖做分层。",
    )


def build_action_items(
    priority: list[dict],
    top: list[dict],
    pullbacks: list[dict],
    reversals: list[dict],
) -> list[str]:
    priority_names = group_names(priority)
    no_signal_leaders = [
        row for row in top[:8] if int(row.get("signal_stock_count") or 0) == 0
    ]
    no_signal_names = group_names(no_signal_leaders, 3)
    pullback_names = group_names(pullbacks, 3)
    reversal_names = group_names(reversals, 3)
    items = [
        (
            "优先跟踪趋势确认且有个股信号覆盖的板块：",
            f"{priority_names}。若名单为空，先等待信号股扩散后再提高执行优先级。",
        ),
        (
            "单日领涨但信号覆盖不足的方向降低追涨权重：",
            f"{no_signal_names}。板块涨幅强但信号股数为零时，先等待成员股扩散和换手确认。",
        ),
        (
            "趋势内回撤只做观察，不预判止跌：",
            f"当前回撤名单靠前的是 {pullback_names}；等待当日收益重新转正或短周期动量改善。",
        ),
        (
            "向上反转方向使用更严格的二次确认：",
            f"重点观察 {reversal_names} 的 20 日收益是否转正、动量增量是否保持为正、信号股数量是否扩散。",
        ),
    ]
    return [
        f"<li><strong>{esc(title)}</strong>{esc(body)}</li>"
        for title, body in items
    ]


def build_follow_up_questions(
    top: list[dict],
    priority: list[dict],
    reversals: list[dict],
    weak_neutral_count: int,
) -> list[str]:
    leader_names = group_names(top, 3)
    priority_names = group_names(priority, 3)
    reversal_names = group_names(reversals, 3)
    return [
        f"{leader_names} 的单日强势能否在未来两到三个交易日转化为更多最终信号股，而不是只停留在指数级脉冲？",
        f"{priority_names} 的信号覆盖能否维持并扩散，还是只有少数成分股贡献主要强度？",
        f"{reversal_names} 等反转方向能否推动 20 日收益转正，并带动走弱/震荡板块数量从 {weak_neutral_count} 个继续下降？",
    ]


def build_html(data: dict, output_dir: Path, artifact_url: str | None) -> Path:
    breadth = data["breadth"]
    latest_date = data["latest_date"]
    generated_at = format_generated_at(data.get("generated_at"))
    status_chart = output_dir / "status_distribution.png"
    make_status_chart(data["status_distribution"], status_chart, latest_date)

    assessment_title, assessment_text = breadth_assessment(breadth)
    context_title, context_text = breadth_assessment(breadth)
    confirmed = data["confirmed_trends"]
    pullbacks = data["uptrend_pullbacks"]
    reversals = data["up_reversals"]
    top = data["top_gainers"]
    etfs = data.get("etf_leaders", [])
    signal_backed = [row for row in confirmed if row["signal_stock_count"] > 0]
    priority = signal_backed[:5]
    priority_names = group_names(priority)
    leader_names = group_names(top)
    leader = top[0] if top else None
    leader_text = (
        f"{leader['group_name']}以 {pct(leader['day_return_pct'])} 领涨，"
        f"其 20 日收益为 {pct(leader['ret_20_pct'])}。"
        if leader else "暂无有效领涨板块。"
    )
    status_map = {row["momentum_status"]: row for row in data["status_distribution"]}
    weak_count = status_map.get("走弱", {}).get("sector_count", 0)
    neutral_count = status_map.get("震荡/中性", {}).get("sector_count", 0)
    weak_neutral_count = weak_count + neutral_count
    action_items = "".join(build_action_items(priority, top, pullbacks, reversals))
    follow_up_questions = "".join(
        f"<li>{esc(question)}</li>"
        for question in build_follow_up_questions(top, priority, reversals, weak_neutral_count)
    )

    confirmed_table = table_html(
        confirmed,
        "严格趋势确认方向",
        "口径：状态为“延续走强”，且当日、5日、10日和20日收益均为正；按动量分排序。",
        8,
    )
    pullback_table = table_html(
        pullbacks,
        "趋势内回撤提供观察窗口",
        "口径：中期收益仍为正，但当日回撤；需要等待止跌和个股信号继续确认。",
        5,
    )
    reversal_table = table_html(
        reversals,
        "反转板块仍需持续性验证",
        "向上反转表示短线动量改善；20日收益仍为负的方向不视为已完成中期反转。",
        8,
    )
    top_gainers_table = table_html(
        top,
        "今日涨幅领先板块",
        "口径：按板块单日收益排序；同时展示 5 日、20 日收益、动量分、信号股数和代表个股，用于区分单日反弹与趋势延续。",
        8,
    )
    etf_table = (
        table_html(
            etfs,
            "ETF 观察清单",
            "口径：ETF 不纳入主板块广度和趋势确认统计，仅作为跨市场或主题映射观察。",
            6,
        )
        if etfs
        else ""
    )
    artifact_item = (
        f"<li><a href='{esc(artifact_url)}'>在线报告应用</a></li>"
        if artifact_url else ""
    )
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>A股市场与板块决策报告</title>
<style>
  @page {{ size: A4; margin: 14mm 13mm 15mm; }}
  * {{ box-sizing: border-box; }}
  html {{ -webkit-text-size-adjust: 100%; }}
  body {{
    margin: 0; color: {INK}; background: #fff;
    font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif;
    font-size: 10.2pt; line-height: 1.55;
    overflow-x: hidden;
  }}
  main {{ max-width: 1040px; margin: 0 auto; padding: 18px; }}
  h1 {{ margin: 0 0 4px; font-size: 25pt; overflow-wrap: anywhere; }}
  h2 {{ margin: 0 0 5px; font-size: 16pt; overflow-wrap: anywhere; }}
  h3 {{ margin: 0 0 4px; font-size: 12pt; overflow-wrap: anywhere; }}
  p {{ margin: 0 0 10px; }}
  .report-header {{ margin-bottom: 18px; }}
  .report-header h1 {{ line-height: 1.18; }}
  .meta {{ color: {MUTED}; margin-bottom: 0; }}
  .summary {{ border-left: 4px solid {BLUE_DARK}; padding: 11px 14px; background: #F4F7FD; margin-bottom: 16px; }}
  .summary ul {{ margin: 7px 0 0; padding-left: 20px; }}
  .summary li {{ margin-bottom: 6px; }}
  .metrics {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 20px; }}
  .metric {{ border: 1px solid {AXIS}; padding: 9px 10px; break-inside: avoid; }}
  .metric-label {{ color: {MUTED}; font-size: 8.5pt; overflow-wrap: anywhere; }}
  .metric-value {{ font-size: 18pt; font-weight: 700; margin-top: 3px; overflow-wrap: anywhere; }}
  .report-section {{ margin-bottom: 22px; break-inside: auto; }}
  .compact-section {{ margin-bottom: 16px; }}
  .section-note {{ color: {MUTED}; margin-bottom: 8px; }}
  .chart {{ width: 100%; max-width: 100%; height: auto; display: block; margin: 4px 0 18px; break-inside: avoid; }}
  .table-scroll {{ width: 100%; max-width: 100%; overflow-x: auto; overflow-y: hidden; -webkit-overflow-scrolling: touch; }}
  table {{ width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 8.1pt; }}
  thead {{ display: table-header-group; }}
  tr {{ break-inside: avoid; }}
  th, td {{ border-bottom: 1px solid {GRID}; padding: 5px; vertical-align: top; }}
  th {{ text-align: left; color: #464C55; background: #F4F5F7; }}
  th:nth-child(1), td:nth-child(1) {{ width: 12%; }}
  th:nth-child(2), td:nth-child(2), th:nth-child(3), td:nth-child(3), th:nth-child(4), td:nth-child(4) {{ width: 8%; }}
  th:nth-child(5), td:nth-child(5), th:nth-child(6), td:nth-child(6) {{ width: 9%; }}
  th:nth-child(7), td:nth-child(7) {{ width: 46%; }}
  .num {{ text-align: right; white-space: nowrap; font-family: Consolas, monospace; }}
  .name {{ font-weight: 600; }}
  .stocks {{ word-break: break-all; }}
  .stock-link {{ color: {BLUE_DARK}; text-decoration: none; font-weight: 600; }}
  .stock-link:hover {{ text-decoration: underline; }}
  .pct-up {{ color: #C2410C; font-weight: 700; }}
  .pct-down {{ color: #15803D; font-weight: 700; }}
  ol, ul {{ margin: 6px 0 12px; padding-left: 22px; }}
  li {{ margin-bottom: 5px; }}
  .caveat {{ border-top: 1px solid {AXIS}; padding-top: 12px; }}
  .small {{ font-size: 8.4pt; color: {MUTED}; }}
  @media (max-width: 760px) {{
    body {{ font-size: 14px; line-height: 1.62; }}
    main {{ width: 100%; max-width: none; padding: 14px 12px 24px; }}
    h1 {{ font-size: 24px; line-height: 1.22; }}
    h2 {{ font-size: 18px; line-height: 1.3; }}
    .report-header {{ margin-bottom: 14px; }}
    .summary {{ margin: 0 -12px 14px; padding: 12px 14px; }}
    .summary ul {{ padding-left: 18px; }}
    .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-bottom: 16px; }}
    .metric {{ padding: 10px; }}
    .metric-label {{ font-size: 12px; line-height: 1.35; }}
    .metric-value {{ font-size: 22px; line-height: 1.15; }}
    .report-section {{ margin-bottom: 18px; }}
    .section-note {{ font-size: 13px; line-height: 1.5; }}
    .chart {{ margin: 6px 0 14px; }}
    .table-scroll {{ width: auto; max-width: none; margin: 0 -12px; padding: 0 12px 8px; }}
    table {{ min-width: 760px; table-layout: auto; font-size: 12px; }}
    th, td {{ padding: 7px 6px; }}
    .stocks {{ word-break: normal; overflow-wrap: anywhere; line-height: 1.45; }}
    .stock-link {{ display: inline-block; margin-right: 4px; }}
    .small {{ font-size: 12px; }}
  }}
  @media (max-width: 420px) {{
    main {{ padding-left: 10px; padding-right: 10px; }}
    h1 {{ font-size: 22px; }}
    .summary {{ margin-left: -10px; margin-right: -10px; }}
    .metrics {{ grid-template-columns: 1fr 1fr; gap: 7px; }}
    .metric {{ min-width: 0; padding: 9px 8px; }}
    .metric-value {{ font-size: 20px; }}
    .table-scroll {{ margin-left: -10px; margin-right: -10px; padding-left: 10px; padding-right: 10px; }}
  }}
  @media print {{
    body {{ print-color-adjust: exact; -webkit-print-color-adjust: exact; }}
    main {{ padding: 0; }}
    a {{ color: inherit; text-decoration: none; }}
  }}
</style>
</head>
<body>
<main>
  <header class="report-header">
    <h1>{REPORT_TITLE}</h1>
    <p class="meta">数据日期：{esc(latest_date)}　生成时间：{esc(generated_at)}</p>
  </header>

  <section class="summary">
    <h2>Executive Summary</h2>
    <ul>
      <li><strong>{esc(context_title)}。</strong>{esc(context_text)}</li>
      <li><strong>趋势机会收窄，需要提高执行门槛。</strong>
      延续走强板块 {breadth['continued_strong_count']} 个，严格趋势确认 {breadth['strict_confirmed_count']} 个；
      仍有 {weak_neutral_count} 个板块处于走弱或震荡/中性状态。</li>
      <li><strong>严格趋势与单日领涨需要分开处理。</strong>
      当前优先跟踪 {esc(priority_names)}；当日涨幅靠前的是 {esc(leader_names)}。{esc(leader_text)}</li>
      <li><strong>个股层面具备执行候选。</strong>
      当日最终信号共 {breadth['final_signal_count']} 只，但板块成员存在多重归属，不能将板块信号股数直接相加。</li>
    </ul>
  </section>

  <section class="metrics">
    <div class="metric"><div class="metric-label">上涨板块占比</div><div class="metric-value">{breadth['up_share_pct']:.1f}%</div></div>
    <div class="metric"><div class="metric-label">板块中位涨跌</div><div class="metric-value">{pct(breadth['median_day_pct'])}</div></div>
    <div class="metric"><div class="metric-label">严格趋势确认</div><div class="metric-value">{breadth['strict_confirmed_count']}</div></div>
    <div class="metric"><div class="metric-label">个股最终信号</div><div class="metric-value">{breadth['final_signal_count']}</div></div>
  </section>

  <section class="report-section">
    <h2>{esc(assessment_title)}</h2>
    <p>{esc(assessment_text)} 动量状态中，延续走强和向上反转合计
    {breadth['continued_strong_count'] + breadth['up_reversal_count']} 个；
    同时走弱和震荡/中性合计 {weak_neutral_count} 个。短线普涨与中期状态没有完全同步，
    因此需要把趋势延续、反转修复和单日脉冲分开处理。</p>
    <img class="chart" src="{status_chart.name}" alt="板块动量状态分布">
  </section>

  {top_gainers_table}
  {confirmed_table}
  {pullback_table}
  {reversal_table}
  {etf_table}

  <section class="report-section">
    <h2>行动建议</h2>
    <ol>{action_items}</ol>
  </section>

  <section class="report-section">
    <h2>后续需要回答的问题</h2>
    <ul>{follow_up_questions}</ul>
  </section>

  <section class="report-section caveat">
    <h2>口径与限制</h2>
    <p>主报告覆盖本地行业和概念板块，不含 ETF 和指数；ETF 仅作为独立观察清单。板块单日收益由连续收盘价计算；
    动量状态用于排序和分层，不构成交易建议。最终信号依赖人工维护的基础股票池；
    板块成员为多对多关系，同一只股票可能出现在多个板块。行业与概念之间存在交叉，板块上涨占比不等同于股票上涨家数占比。
    板块成员映射和本地财务数据可能存在更新时滞。</p>
    <p class="small">来源：本地通达信 A 股前复权日线、板块因子、板块成员及个股信号数据。
    快照日期：{esc(latest_date)}。动量分使用 RPS5、RPS10、RPS20 合成。</p>
    <ul class="small">{artifact_item}</ul>
  </section>
</main>
</body>
</html>
"""
    html_path = output_dir / f"A股市场与板块决策报告_{latest_date}.html"
    html_path.write_text(document, encoding="utf-8")

    chart_map = {
        "report_date": latest_date,
        "charts": [
            {
                "section": assessment_title,
                "question": "板块当前处于哪些动量状态？",
                "family": "comparison",
                "type": "vertical_bar",
                "fields": ["momentum_status", "sector_count", "sector_share_pct"],
                "artifact": status_chart.name,
            },
            {
                "section": "今日涨幅领先板块",
                "question": "哪些板块单日涨幅领先？",
                "family": "table",
                "type": "ranked_table",
                "fields": [
                    "group_name",
                    "day_return_pct",
                    "ret_5_pct",
                    "ret_20_pct",
                    "momentum_score",
                    "signal_stock_count",
                    "representative_stocks",
                ],
                "artifact": "embedded_html_table",
            },
            {
                "section": "严格趋势确认方向",
                "question": "哪些行业或概念板块满足严格趋势确认？",
                "family": "table",
                "type": "ranked_table",
                "fields": [
                    "group_name",
                    "day_return_pct",
                    "ret_5_pct",
                    "ret_20_pct",
                    "momentum_score",
                    "signal_stock_count",
                    "representative_stocks",
                ],
                "artifact": "embedded_html_table",
            },
            {
                "section": "趋势内回撤提供观察窗口",
                "question": "哪些趋势板块处于单日回撤？",
                "family": "table",
                "type": "ranked_table",
                "fields": [
                    "group_name",
                    "day_return_pct",
                    "ret_5_pct",
                    "ret_20_pct",
                    "momentum_score",
                    "signal_stock_count",
                    "representative_stocks",
                ],
                "artifact": "embedded_html_table",
            },
            {
                "section": "反转板块仍需持续性验证",
                "question": "哪些板块处于向上反转状态？",
                "family": "table",
                "type": "ranked_table",
                "fields": [
                    "group_name",
                    "day_return_pct",
                    "ret_5_pct",
                    "ret_20_pct",
                    "momentum_score",
                    "signal_stock_count",
                    "representative_stocks",
                ],
                "artifact": "embedded_html_table",
            },
            {
                "section": "ETF 观察清单",
                "question": "哪些 ETF 单日涨幅领先但不纳入主板块统计？",
                "family": "table",
                "type": "ranked_table",
                "fields": [
                    "group_name",
                    "day_return_pct",
                    "ret_5_pct",
                    "ret_20_pct",
                    "momentum_score",
                    "signal_stock_count",
                    "representative_stocks",
                ],
                "artifact": "embedded_html_table",
            },
        ],
        "sources": [
            "data/groups/group_daily_factors.parquet",
            "data/groups/group_members.parquet",
            "data/analysis/stock_daily_signals.parquet",
        ],
    }
    (output_dir / "chart_map_and_sources.json").write_text(
        json.dumps(chart_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return html_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--artifact-url")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    data = json.loads(args.snapshot.read_text(encoding="utf-8"))
    sns.set_theme(
        style="whitegrid",
        rc={
            "font.family": "sans-serif",
            "font.sans-serif": [FONT, "Segoe UI", "Arial"],
            "axes.edgecolor": AXIS,
            "axes.labelcolor": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
        },
    )
    html_path = build_html(data, args.output_dir, args.artifact_url)
    print(html_path)


if __name__ == "__main__":
    main()
