from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

import pandas as pd


STATUS_ORDER = {
    "向上反转": 0,
    "延续走强": 1,
    "向下反转": 2,
    "走弱": 3,
    "震荡/中性": 4,
}


@dataclass(frozen=True)
class ReportConfig:
    period: str = "daily"
    top_groups: int = 20
    representative_stocks: int = 10


def _momentum_score(frame: pd.DataFrame, period: str) -> pd.Series:
    if period == "daily":
        return frame["rps_5"] * 0.35 + frame["rps_10"] * 0.30 + frame["rps_20"] * 0.35
    return (
        frame["rps_5"] * 0.30
        + frame["rps_10"] * 0.30
        + frame["rps_20"] * 0.25
        + frame["rps_50"] * 0.15
    )


def _classify_status(row: pd.Series) -> str:
    score = row["momentum_score"]
    short_delta = row["momentum_delta_short"]
    long_delta = row["momentum_delta_long"]
    previous_long = row["momentum_score_long_ago"]

    if (
        score >= 45
        and short_delta >= 4
        and long_delta >= 10
        and row["rps_5"] >= 60
        and previous_long < 55
    ):
        return "向上反转"
    if (
        score <= 65
        and short_delta <= -4
        and long_delta <= -10
        and row["rps_5"] <= 40
        and previous_long > 55
    ):
        return "向下反转"
    if score >= 65 and long_delta >= 0 and row["rps_5"] >= 55:
        return "延续走强"
    if (score <= 45 and long_delta <= 0) or (long_delta <= -10 and short_delta < 0):
        return "走弱"
    return "震荡/中性"


def build_group_momentum(
    factors: pd.DataFrame,
    target_date: str | pd.Timestamp,
    period: str,
) -> pd.DataFrame:
    if period not in {"daily", "weekly"}:
        raise ValueError("period must be 'daily' or 'weekly'")

    work = factors.copy()
    work["date"] = pd.to_datetime(work["date"])
    target = pd.Timestamp(target_date)
    available = sorted(work.loc[work["date"] <= target, "date"].dropna().unique())
    if not available:
        raise ValueError(f"No group factors on or before {target.date().isoformat()}")
    actual_date = pd.Timestamp(available[-1])

    short_lag, long_lag = (1, 5) if period == "daily" else (5, 10)
    work = work.sort_values(["group_code", "date"]).copy()
    work["ret_1"] = work.groupby("group_code")["close"].pct_change()
    work["momentum_score"] = _momentum_score(work, period)
    grouped_score = work.groupby("group_code")["momentum_score"]
    work["momentum_score_short_ago"] = grouped_score.shift(short_lag)
    work["momentum_score_long_ago"] = grouped_score.shift(long_lag)
    work["momentum_delta_short"] = work["momentum_score"] - work["momentum_score_short_ago"]
    work["momentum_delta_long"] = work["momentum_score"] - work["momentum_score_long_ago"]

    latest = work[work["date"] == actual_date].copy()
    required = [
        "momentum_score",
        "momentum_score_short_ago",
        "momentum_score_long_ago",
        "momentum_delta_short",
        "momentum_delta_long",
        "rps_5",
        "ret_1",
    ]
    latest = latest.dropna(subset=required)
    latest["momentum_status"] = latest.apply(_classify_status, axis=1)
    latest["status_order"] = latest["momentum_status"].map(STATUS_ORDER)
    latest["rank_metric"] = latest["ret_1"] if period == "daily" else latest["rps_5"]
    latest["rank_metric_name"] = "ret_1" if period == "daily" else "rps_5"
    latest["period"] = period
    return latest.sort_values(
        ["rank_metric", "momentum_score", "momentum_delta_long"],
        ascending=[False, False, False],
    ).reset_index(drop=True)


def build_final_signals(
    signals: pd.DataFrame,
    target_date: str | pd.Timestamp,
) -> pd.DataFrame:
    target = pd.Timestamp(target_date)
    signal_work = signals.copy()
    signal_work["date"] = pd.to_datetime(signal_work["date"])
    available = sorted(signal_work.loc[signal_work["date"] <= target, "date"].dropna().unique())
    if not available:
        raise ValueError(f"No stock signals on or before {target.date().isoformat()}")
    actual_date = pd.Timestamp(available[-1])
    latest = signal_work[
        (signal_work["date"] == actual_date) & signal_work["final_signal"].fillna(False)
    ].copy()
    return latest


def attach_group_signals(
    groups: pd.DataFrame,
    signals: pd.DataFrame,
    members: pd.DataFrame,
    representative_stocks: int,
) -> pd.DataFrame:
    representative_limit = min(max(int(representative_stocks), 0), 11)
    mapping = members[["group_code", "component_code"]].drop_duplicates().rename(
        columns={"component_code": "code"}
    )
    stock_cols = [
        "code",
        "name",
        "rps_30",
        "signal_source",
    ]
    linked = mapping.merge(signals[stock_cols], on="code", how="inner")
    linked = linked.sort_values(
        ["group_code", "rps_30"],
        ascending=[True, False],
    )

    def representatives(frame: pd.DataFrame) -> str:
        rows = frame.head(representative_limit)
        return "、".join(f"{row.name}({row.code})" for row in rows.itertuples(index=False))

    if linked.empty:
        empty_group_index = pd.Index([], name="group_code", dtype="object")
        counts = pd.Series(
            index=empty_group_index, dtype="int64", name="signal_stock_count"
        )
        reps = pd.Series(
            index=empty_group_index, dtype="object", name="representative_stocks"
        )
    else:
        counts = linked.groupby("group_code")["code"].nunique().rename("signal_stock_count")
        reps = linked.groupby("group_code").apply(
            representatives, include_groups=False
        ).rename("representative_stocks")
    out = groups.merge(counts, on="group_code", how="left").merge(reps, on="group_code", how="left")
    out["signal_stock_count"] = out["signal_stock_count"].fillna(0).astype(int)
    out["representative_stocks"] = out["representative_stocks"].fillna("")

    if representative_limit > 0 and "component_name" in members.columns:
        fallback_columns = ["group_code", "component_code", "component_name"]
        for optional in ["component_rank", "component_weight"]:
            if optional in members.columns:
                fallback_columns.append(optional)
        fallback = members[fallback_columns].copy()
        fallback = fallback.dropna(subset=["component_code", "component_name"])
        fallback["component_code"] = fallback["component_code"].astype(str).str.zfill(6)
        fallback["component_name"] = fallback["component_name"].astype(str).str.strip()
        fallback = fallback[fallback["component_name"] != ""]
        sort_columns = ["group_code"]
        ascending = [True]
        if "component_rank" in fallback.columns:
            fallback["component_rank"] = pd.to_numeric(fallback["component_rank"], errors="coerce")
            sort_columns.append("component_rank")
            ascending.append(True)
        if "component_weight" in fallback.columns:
            fallback["component_weight"] = pd.to_numeric(
                fallback["component_weight"], errors="coerce"
            )
            sort_columns.append("component_weight")
            ascending.append(False)
        sort_columns.append("component_code")
        ascending.append(True)
        fallback = fallback.sort_values(sort_columns, ascending=ascending, na_position="last")
        fallback = fallback.drop_duplicates(["group_code", "component_code"])

        def mapping_representatives(frame: pd.DataFrame) -> str:
            rows = frame.head(representative_limit)
            return "、".join(
                f"{row.component_name}({row.component_code})"
                for row in rows.itertuples(index=False)
            )

        fallback_reps = fallback.groupby("group_code").apply(
            mapping_representatives, include_groups=False
        )
        missing_reps = out["representative_stocks"].eq("")
        out.loc[missing_reps, "representative_stocks"] = (
            out.loc[missing_reps, "group_code"].map(fallback_reps).fillna("")
        )
    return out


def _format_number(value: object, digits: int = 1) -> str:
    if pd.isna(value):
        return "-"
    return f"{float(value):.{digits}f}"


def _format_percent(value: object, digits: int = 2) -> str:
    if pd.isna(value):
        return "-"
    return f"{float(value) * 100:.{digits}f}%"


def _format_representative_stocks(value: object) -> str:
    links = []
    for item in str(value or "").split("、"):
        match = re.fullmatch(r"(.+)\((\d{6})\)", item.strip())
        if not match:
            if item.strip():
                links.append(escape(item.strip()))
            continue
        name, code = match.groups()
        label = f"{escape(name)}({code})"
        links.append(
            f'<a class="stock-link" href="/chart.html?code={code}&amp;watchlist=final" '
            f'target="_top">{label}</a>'
        )
    return "、".join(links)


def _leader_table(frame: pd.DataFrame, config: ReportConfig) -> str:
    subset = frame.head(config.top_groups).copy()
    if subset.empty:
        return "<p class='empty'>本期没有可用板块数据。</p>"

    rank_heading = "今日涨幅" if config.period == "daily" else "5日RPS"

    rows = []
    for rank, row in enumerate(subset.itertuples(index=False), start=1):
        rank_value = _format_percent(row.ret_1) if config.period == "daily" else _format_number(row.rps_5)
        rows.append(
            "<tr>"
            f"<td>{rank}</td>"
            f"<td>{escape(str(row.group_name))}</td>"
            f"<td>{escape(str(row.group_type))}</td>"
            f"<td>{rank_value}</td>"
            f"<td>{_format_number(row.momentum_score)}</td>"
            f"<td>{_format_number(row.rps_5)}</td>"
            f"<td>{_format_number(row.rps_10)}</td>"
            f"<td>{_format_number(row.rps_20)}</td>"
            f"<td>{_format_number(row.rps_50)}</td>"
            f"<td>{row.signal_stock_count}</td>"
            f"<td>{_format_representative_stocks(row.representative_stocks)}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        f"<th>排名</th><th>板块</th><th>类型</th><th>{rank_heading}</th><th>动量分</th>"
        "<th>RPS5</th><th>RPS10</th><th>RPS20</th><th>RPS50</th>"
        "<th>信号股数</th><th>代表个股</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _status_table(frame: pd.DataFrame, status: str, config: ReportConfig) -> str:
    subset = frame[frame["momentum_status"] == status].head(config.top_groups).copy()
    if subset.empty:
        return "<p class='empty'>本期没有符合该状态的板块。</p>"

    rank_heading = "今日涨幅" if config.period == "daily" else "5日RPS"
    rows = []
    for row in subset.itertuples(index=False):
        rank_value = _format_percent(row.ret_1) if config.period == "daily" else _format_number(row.rps_5)
        rows.append(
            "<tr>"
            f"<td>{escape(str(row.group_name))}</td>"
            f"<td>{escape(str(row.group_type))}</td>"
            f"<td>{rank_value}</td>"
            f"<td>{_format_number(row.momentum_score)}</td>"
            f"<td>{_format_number(row.momentum_delta_short)}</td>"
            f"<td>{_format_number(row.momentum_delta_long)}</td>"
            f"<td>{row.signal_stock_count}</td>"
            f"<td>{_format_representative_stocks(row.representative_stocks)}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        f"<th>板块</th><th>类型</th><th>{rank_heading}</th><th>动量分</th>"
        "<th>短期变化</th><th>中期变化</th><th>信号股数</th><th>代表个股</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _status_sections(frame: pd.DataFrame, config: ReportConfig) -> str:
    descriptions = {
        "延续走强": "动量处于强势区，且中期变化没有转弱。",
        "走弱": "动量处于弱势区，或中期动量出现显著下滑。",
        "向上反转": "此前动量偏弱，短中期 RPS 同步快速修复。",
        "向下反转": "此前动量较强，但短中期 RPS 已明显回落。",
    }
    sections = []
    for status in ["延续走强", "走弱", "向上反转", "向下反转"]:
        sections.append(
            f"<section><h2>{status}</h2><p>{descriptions[status]}</p>"
            f"{_status_table(frame, status, config)}</section>"
        )
    return "".join(sections)


def render_html_report(
    frame: pd.DataFrame,
    output_path: Path,
    config: ReportConfig,
) -> None:
    report_date = pd.Timestamp(frame["date"].max()).date().isoformat()
    period_cn = "日报" if config.period == "daily" else "周报"
    rank_description = (
        f"按今日涨幅排序，展示前 {config.top_groups} 个板块；动量分使用 RPS5/RPS10/RPS20，不纳入 RPS50。"
        if config.period == "daily"
        else f"按 5 日 RPS 排序，展示前 {config.top_groups} 个板块。"
    )
    counts = frame["momentum_status"].value_counts()
    strong = int(counts.get("延续走强", 0))
    weak = int(counts.get("走弱", 0))
    up = int(counts.get("向上反转", 0))
    down = int(counts.get("向下反转", 0))
    signal_total = int(frame["signal_stock_count"].sum())

    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{report_date} 板块分析{period_cn}</title>
<style>
body {{ font-family: "Microsoft YaHei", Arial, sans-serif; color: #172033; margin: 0; background: #f4f6f8; }}
main {{ max-width: 1500px; margin: 0 auto; padding: 28px; }}
h1 {{ margin-bottom: 6px; }} h2 {{ margin-top: 0; }}
.subtitle, .note {{ color: #5f6b7a; }}
.summary {{ display: grid; grid-template-columns: repeat(4, minmax(150px, 1fr)); gap: 12px; margin: 22px 0; }}
.card, section {{ background: white; border: 1px solid #dfe4ea; border-radius: 8px; padding: 18px; }}
.card strong {{ display: block; font-size: 28px; margin-top: 6px; }}
section {{ margin: 16px 0; overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
th, td {{ padding: 9px 10px; border-bottom: 1px solid #e7ebef; text-align: left; vertical-align: top; }}
th {{ background: #f7f9fb; white-space: nowrap; }}
td:nth-child(1), td:nth-child(4), td:nth-child(5), td:nth-child(6), td:nth-child(7), td:nth-child(8), td:nth-child(9), td:nth-child(10) {{ text-align: right; }}
.empty {{ color: #7b8794; }}
.stock-link {{ color: #0054ff; text-decoration: none; font-weight: 600; }}
.stock-link:hover {{ text-decoration: underline; }}
@media (max-width: 800px) {{ .summary {{ grid-template-columns: repeat(2, 1fr); }} main {{ padding: 14px; }} }}
</style>
</head>
<body><main>
<h1>{report_date} 板块分析{period_cn}</h1>
<p class="subtitle">{rank_description}</p>
<section>
<h2>Executive Summary</h2>
<p><strong>榜单口径：</strong>{rank_description}</p>
<p><strong>辅助状态：</strong>延续走强 {strong} 个，走弱 {weak} 个；向上反转 {up} 个，向下反转 {down} 个。</p>
<p><strong>信号覆盖：</strong>板块成分映射后累计出现最终信号股 {signal_total} 次；同一股票属于多个板块时会重复计入对应板块。</p>
</section>
<div class="summary">
<div class="card">延续走强<strong>{strong}</strong></div>
<div class="card">走弱<strong>{weak}</strong></div>
<div class="card">向上反转<strong>{up}</strong></div>
<div class="card">向下反转<strong>{down}</strong></div>
</div>
<section>
<h2>Top {config.top_groups}</h2>
{_leader_table(frame, config)}
</section>
{_status_sections(frame, config)}
<section>
<h2>口径说明</h2>
<p>日报按板块指数当日收盘涨跌幅排序，动量分 = 35% RPS5 + 30% RPS10 + 35% RPS20，不使用 RPS50。</p>
<p>周报按 RPS5 排序，保留 RPS10/20/50 作为参考列。代表个股优先取当日最终信号股，若无最终信号则用板块成分映射兜底。</p>
<p class="note">本报告是量化状态筛选，不构成投资建议。全量结果见同目录 CSV。</p>
</section>
</main></body></html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")


def generate_report(
    factors_path: Path,
    signals_path: Path,
    members_path: Path,
    output_dir: Path,
    target_date: str,
    config: ReportConfig,
) -> tuple[Path, Path, pd.DataFrame]:
    factors = pd.read_parquet(factors_path)
    signals = pd.read_parquet(signals_path)
    members = pd.read_parquet(members_path)

    groups = build_group_momentum(factors, target_date, config.period)
    final_signals = build_final_signals(signals, target_date)
    report = attach_group_signals(groups, final_signals, members, config.representative_stocks)

    actual_date = pd.Timestamp(report["date"].max()).date().isoformat()
    stem = f"{actual_date}_{config.period}"
    csv_path = output_dir / f"{stem}_groups.csv"
    html_path = output_dir / f"{stem}_report.html"
    output_dir.mkdir(parents=True, exist_ok=True)
    report.to_csv(csv_path, index=False, encoding="utf-8-sig")
    render_html_report(report, html_path, config)
    return html_path, csv_path, report
