from __future__ import annotations

import json
from datetime import datetime
from html import escape
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .market_health import INDEX_HEALTH_DAILY_PATH, MARKET_HEALTH_DAILY_PATH
from .market_indexes import MARKET_INDEX_SPECS


OUTPUT_ROOT = Path("outputs/market_health")
REFERENCE_CODE = "399106"
REFERENCE_NAME = "深证综指"
REPORT_INDEX_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("规模行情", ("000300", "000905", "000852", "880823")),
    ("科创梯队", ("000688", "000698", "000699")),
    ("市场与板块", ("000001", "399106", "399006", "899050")),
)
REPORT_INDEX_CODES = tuple(
    code for _, codes in REPORT_INDEX_GROUPS for code in codes
)
COLORS = {
    "ink": "#172033",
    "muted": "#667085",
    "grid": "#D9E0EA",
    "blue": "#2563EB",
    "cyan": "#0891B2",
    "orange": "#EA580C",
    "positive": "#C2413B",
    "negative": "#15803D",
    "purple": "#7C3AED",
    "paper": "#F7F9FC",
}
CHARTS = (
    (
        "05_index_breadth_overlay.png",
        "深证综指与均线宽度",
        "深证综指以图表窗口首日为100归一化并使用左轴；B50、B200使用右轴。",
    ),
)
OBSOLETE_CHARTS = (
    "01_summary.png",
    "02_current_breadth.png",
    "03_market_breadth_trend.png",
    "04_new_high_low_trend.png",
    "05_divergence_drivers.png",
    "06_divergence_matrix.png",
    "07_data_quality.png",
    "01_reference_index.png",
    "02_advance_decline.png",
    "03_ma_breadth.png",
    "04_net_new_high_low.png",
)


def _configure_matplotlib() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": [
                "Microsoft YaHei",
                "SimHei",
                "Arial Unicode MS",
                "DejaVu Sans",
            ],
            "axes.unicode_minus": False,
            "figure.facecolor": COLORS["paper"],
            "axes.facecolor": "white",
            "axes.edgecolor": COLORS["grid"],
            "axes.labelcolor": COLORS["muted"],
            "xtick.color": COLORS["muted"],
            "ytick.color": COLORS["muted"],
            "grid.color": COLORS["grid"],
            "grid.alpha": 0.65,
        }
    )


def _json_value(value: object) -> object:
    if value is None or value is pd.NA:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return None if pd.isna(value) else float(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if pd.isna(value):
        return None
    return value


def _records(frame: pd.DataFrame) -> list[dict[str, object]]:
    return [
        {str(key): _json_value(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _enrich_report_health(health: pd.DataFrame) -> pd.DataFrame:
    out = health.sort_values("date").copy()
    advance_decline_total = out["up_count"] + out["down_count"]
    if "flat_count" not in out:
        out["flat_count"] = (
            out["stock_count"] - out["up_count"] - out["down_count"]
        ).clip(lower=0)
    if "advance_decline_denominator" not in out:
        out["advance_decline_denominator"] = advance_decline_total
    out["net_advance_pct"] = np.where(
        advance_decline_total.gt(0),
        (out["up_count"] - out["down_count"]) / advance_decline_total * 100.0,
        np.nan,
    )
    out["net_advance_ma5"] = out["net_advance_pct"].rolling(
        5, min_periods=3
    ).mean()
    out["net_nh_nl_250_change_10_pp"] = (
        out["net_nh_nl_250_pct"] - out["net_nh_nl_250_pct"].shift(10)
    )
    return out


def _load_report_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    required = [MARKET_HEALTH_DAILY_PATH, INDEX_HEALTH_DAILY_PATH]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Missing market observation inputs: {missing}")
    health = pd.read_parquet(MARKET_HEALTH_DAILY_PATH)
    indexes = pd.read_parquet(INDEX_HEALTH_DAILY_PATH)
    for frame in (health, indexes):
        frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    indexes["index_code"] = indexes["index_code"].astype(str)
    return _enrich_report_health(health), indexes.sort_values(
        ["index_code", "date"]
    )


def _latest_common_date(health: pd.DataFrame, indexes: pd.DataFrame) -> pd.Timestamp:
    reference_dates = indexes.loc[
        indexes["index_code"].eq(REFERENCE_CODE), "date"
    ]
    dates = sorted(set(health["date"]) & set(reference_dates))
    if not dates:
        return pd.Timestamp(health["date"].max())
    return pd.Timestamp(dates[-1])


def build_report_index_snapshot(
    indexes: pd.DataFrame, report_date: pd.Timestamp
) -> pd.DataFrame:
    work = indexes[indexes["index_code"].isin(REPORT_INDEX_CODES)].copy()
    work = work.sort_values(["index_code", "date"])
    work["ret_1_pct"] = work.groupby("index_code")["close"].pct_change() * 100.0
    work["ret_20_pct"] = work.groupby("index_code")["close"].pct_change(20) * 100.0
    current = work[work["date"].eq(report_date)].set_index("index_code")
    specs = {spec.code: spec for spec in MARKET_INDEX_SPECS}
    rows: list[dict[str, object]] = []
    display_order = 0
    for group_order, (group_name, codes) in enumerate(REPORT_INDEX_GROUPS):
        for code in codes:
            display_order += 1
            spec = specs[code]
            available = code in current.index and pd.notna(current.loc[code, "close"])
            row = current.loc[code] if available else None
            rows.append(
                {
                    "group": group_name,
                    "group_order": group_order,
                    "display_order": display_order,
                    "code": code,
                    "name": spec.name,
                    "role": spec.role,
                    "date": report_date if available else pd.NaT,
                    "ret_1_pct": row["ret_1_pct"] if available else np.nan,
                    "ret_20_pct": row["ret_20_pct"] if available else np.nan,
                    "source": row.get("source") if available else None,
                    "source_detail": row.get("source_detail") if available else None,
                    "available": bool(available),
                }
            )
    return pd.DataFrame(rows)


def _quality(
    latest: pd.Series,
    index_snapshot: pd.DataFrame,
    report_date: pd.Timestamp,
) -> dict[str, object]:
    stock_count = float(latest["stock_count"])
    coverage = {
        "base": float(latest["base_coverage_pct"]),
        "b20": float(latest["b20_denominator"] / stock_count * 100.0)
        if stock_count
        else np.nan,
        "b50": float(latest["b50_denominator"] / stock_count * 100.0)
        if stock_count
        else np.nan,
        "b200": float(latest["b200_denominator"] / stock_count * 100.0)
        if stock_count
        else np.nan,
        "nhnl250": float(latest["nhnl250_denominator"] / stock_count * 100.0)
        if stock_count
        else np.nan,
    }
    failures: list[str] = []
    for key, threshold in {
        "base": 95.0,
        "b20": 95.0,
        "b50": 95.0,
        "b200": 90.0,
        "nhnl250": 90.0,
    }.items():
        if pd.isna(coverage[key]) or coverage[key] < threshold:
            failures.append(f"{key}覆盖率低于{threshold:.0f}%")
    reference = index_snapshot[index_snapshot["code"].eq(REFERENCE_CODE)]
    if reference.empty or not bool(reference.iloc[0]["available"]):
        failures.append("报告日缺少深证综指同日数据")
    available = index_snapshot[index_snapshot["available"]]
    source_by_index = dict(zip(available["code"], available["source"]))
    fallback_codes = available.loc[
        available["source"].eq("tencent_fallback"), "code"
    ].tolist()
    missing_indexes = index_snapshot.loc[
        ~index_snapshot["available"], "code"
    ].tolist()
    return {
        "status": "ready" if not failures else "blocked",
        "report_date": report_date.date().isoformat(),
        "reference_index": REFERENCE_CODE,
        "available_index_count": int(index_snapshot["available"].sum()),
        "configured_index_count": len(REPORT_INDEX_CODES),
        "missing_indexes": missing_indexes,
        "source_by_index": source_by_index,
        "tencent_fallback_indexes": fallback_codes,
        "uses_tencent_fallback": bool(fallback_codes),
        "coverage_pct": coverage,
        "failures": failures,
    }


def _save(fig: plt.Figure, path: Path) -> None:
    fig.savefig(
        path,
        dpi=150,
        bbox_inches="tight",
        facecolor=fig.get_facecolor(),
    )
    plt.close(fig)


def _format_date_axis(ax: plt.Axes) -> None:
    locator = mdates.AutoDateLocator(minticks=5, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))


def _plot_reference_index(path: Path, reference: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(12, 5.8))
    ax.plot(
        reference["date"],
        reference["close"],
        color=COLORS["blue"],
        linewidth=2.1,
    )
    ax.fill_between(
        reference["date"],
        reference["close"],
        reference["close"].min(),
        color=COLORS["blue"],
        alpha=0.08,
    )
    latest = reference.iloc[-1]
    ret20 = reference["close"].pct_change(20).iloc[-1] * 100.0
    ax.scatter(latest["date"], latest["close"], s=42, color=COLORS["blue"], zorder=3)
    ax.set_title(
        "深证综指近一年",
        loc="left",
        fontsize=20,
        weight="bold",
        color=COLORS["ink"],
        pad=18,
    )
    ax.text(
        0,
        1.02,
        f"原始收盘点位｜最新 {latest['close']:.2f}｜20日 {ret20:+.2f}%",
        transform=ax.transAxes,
        fontsize=10.5,
        color=COLORS["muted"],
    )
    ax.set_ylabel("指数点位")
    ax.grid(axis="y")
    _format_date_axis(ax)
    _save(fig, path)


def _plot_advance_decline(path: Path, health: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(12, 5.8))
    colors = np.where(
        health["net_advance_pct"].ge(0),
        COLORS["positive"],
        COLORS["negative"],
    )
    ax.bar(
        health["date"],
        health["net_advance_pct"],
        width=1.2,
        color=colors,
        alpha=0.5,
        label="每日净上涨占比",
    )
    ax.plot(
        health["date"],
        health["net_advance_ma5"],
        color=COLORS["blue"],
        linewidth=2.0,
        label="5日均值",
    )
    latest = health.iloc[-1]
    ax.axhline(0, color=COLORS["ink"], linewidth=0.9)
    ax.set_ylim(-100, 100)
    ax.set_title(
        "涨跌家数分布",
        loc="left",
        fontsize=20,
        weight="bold",
        color=COLORS["ink"],
        pad=18,
    )
    ax.text(
        0,
        1.02,
        f"沪深A股｜上涨 {int(latest['up_count'])}｜下跌 {int(latest['down_count'])}｜平盘 {int(latest['flat_count'])}｜净占比 {latest['net_advance_pct']:+.1f}%",
        transform=ax.transAxes,
        fontsize=10.5,
        color=COLORS["muted"],
    )
    ax.set_ylabel("净上涨占比（%）")
    ax.grid(axis="y")
    ax.legend(frameon=False, ncol=2, loc="lower left")
    _format_date_axis(ax)
    _save(fig, path)


def _plot_ma_breadth(path: Path, health: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(12, 5.8))
    ax.plot(
        health["date"],
        health["above_ma50_pct"],
        color=COLORS["cyan"],
        linewidth=2.0,
        label="B50",
    )
    ax.plot(
        health["date"],
        health["above_ma200_pct"],
        color=COLORS["orange"],
        linewidth=2.0,
        label="B200",
    )
    ax.axhline(50, color=COLORS["muted"], linestyle="--", linewidth=1.0)
    latest = health.iloc[-1]
    ax.set_ylim(0, 100)
    ax.set_title(
        "均线宽度",
        loc="left",
        fontsize=20,
        weight="bold",
        color=COLORS["ink"],
        pad=18,
    )
    ax.text(
        0,
        1.02,
        f"沪深A股｜B50 {latest['above_ma50_pct']:.1f}%｜B200 {latest['above_ma200_pct']:.1f}%｜虚线为50%",
        transform=ax.transAxes,
        fontsize=10.5,
        color=COLORS["muted"],
    )
    ax.set_ylabel("股票占比（%）")
    ax.grid(axis="y")
    ax.legend(frameon=False, ncol=2, loc="upper left")
    _format_date_axis(ax)
    _save(fig, path)


def build_index_breadth_overlay_data(
    health: pd.DataFrame,
    reference: pd.DataFrame,
) -> pd.DataFrame:
    """Align the three series and normalize the reference index to base 100."""
    merged = (
        health[["date", "above_ma50_pct", "above_ma200_pct"]]
        .merge(reference[["date", "close"]], on="date", how="inner")
        .sort_values("date")
        .dropna(subset=["close", "above_ma50_pct", "above_ma200_pct"])
        .reset_index(drop=True)
    )
    if merged.empty:
        raise ValueError("No common valid dates for the index-breadth overlay chart")
    base_close = float(merged.loc[0, "close"])
    if not np.isfinite(base_close) or base_close <= 0:
        raise ValueError("The first reference close must be a positive finite number")
    merged["reference_base100"] = merged["close"] / base_close * 100.0
    return merged


def _plot_index_breadth_overlay(
    path: Path,
    health: pd.DataFrame,
    reference: pd.DataFrame,
) -> None:
    data = build_index_breadth_overlay_data(health, reference)
    fig, left = plt.subplots(figsize=(12, 5.8))
    right = left.twinx()

    index_line = left.plot(
        data["date"],
        data["reference_base100"],
        color="#1D4ED8",
        linewidth=0.95,
        label="深证综指（首日=100）",
    )
    b50_line = right.plot(
        data["date"],
        data["above_ma50_pct"],
        color="#0F766E",
        linewidth=0.95,
        linestyle=(0, (5, 4)),
        label="B50",
    )
    b200_line = right.plot(
        data["date"],
        data["above_ma200_pct"],
        color="#F59E0B",
        linewidth=1.2,
        linestyle=(0, (5, 4)),
        label="B200",
    )
    left.axhline(100, color=COLORS["ink"], linestyle=":", linewidth=0.7, alpha=0.28)
    right.axhline(50, color=COLORS["muted"], linestyle="--", linewidth=0.7, alpha=0.55)

    latest = data.iloc[-1]
    left.text(
        0,
        1.015,
        (
            f"近{len(data)}个共同交易日｜深证综指首日=100（左轴）｜"
            f"B50 {latest['above_ma50_pct']:.1f}%、B200 {latest['above_ma200_pct']:.1f}%（右轴）"
        ),
        transform=left.transAxes,
        fontsize=10.5,
        color=COLORS["muted"],
    )
    left.set_ylabel("深证综指（首日=100）", color="#1D4ED8")
    left.tick_params(axis="y", colors="#1D4ED8")
    right.set_ylabel("股票占比（%）")
    right.set_ylim(0, 100)
    left.grid(axis="y")
    right.grid(False)
    lines = index_line + b50_line + b200_line
    left.legend(
        lines,
        [line.get_label() for line in lines],
        frameon=False,
        ncol=3,
        loc="upper left",
    )
    _format_date_axis(left)
    _save(fig, path)


def _plot_net_new_high_low(path: Path, health: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(12, 5.8))
    colors = np.where(
        health["net_nh_nl_250_pct"].ge(0),
        COLORS["positive"],
        COLORS["negative"],
    )
    ax.bar(
        health["date"],
        health["net_nh_nl_250_pct"],
        width=1.2,
        color=colors,
        alpha=0.5,
        label="每日净新高率",
    )
    ax.plot(
        health["date"],
        health["net_nh_nl_250_ma5"],
        color=COLORS["purple"],
        linewidth=2.0,
        label="5日均值",
    )
    ax.axhline(0, color=COLORS["ink"], linewidth=0.9)
    latest = health.iloc[-1]
    max_abs = float(
        np.nanmax(
            np.abs(
                np.concatenate(
                    [
                        health["net_nh_nl_250_pct"].to_numpy(dtype=float),
                        health["net_nh_nl_250_ma5"].to_numpy(dtype=float),
                    ]
                )
            )
        )
    )
    limit = max(10.0, np.ceil(max_abs / 5.0) * 5.0)
    ax.set_ylim(-limit, limit)
    ax.set_title(
        "250日净新高-新低",
        loc="left",
        fontsize=20,
        weight="bold",
        color=COLORS["ink"],
        pad=18,
    )
    ax.text(
        0,
        1.02,
        f"收盘口径｜新高 {int(latest['new_high_250_count'])}｜新低 {int(latest['new_low_250_count'])}｜净值 {latest['net_nh_nl_250_pct']:+.2f}pp｜10日变化 {latest['net_nh_nl_250_change_10_pp']:+.2f}pp",
        transform=ax.transAxes,
        fontsize=10.5,
        color=COLORS["muted"],
    )
    ax.set_ylabel("百分点（pp）")
    ax.grid(axis="y")
    ax.legend(frameon=False, ncol=2, loc="lower left")
    _format_date_axis(ax)
    _save(fig, path)


def _pct(value: object, digits: int = 2) -> str:
    return "—" if value is None or pd.isna(value) else f"{float(value):+.{digits}f}%"


def _number(value: object, digits: int = 1, suffix: str = "") -> str:
    return "—" if value is None or pd.isna(value) else f"{float(value):.{digits}f}{suffix}"


def _source_label(value: object) -> str:
    return {
        "tdx_local": "本地通达信",
        "tencent_fallback": "腾讯回退",
    }.get(str(value), "暂无同日数据")


def build_index_sparkline_series(
    index_history: pd.DataFrame,
    report_date: pd.Timestamp,
    points: int = 60,
) -> dict[str, list[float]]:
    history = index_history.copy()
    history["date"] = pd.to_datetime(history["date"], errors="coerce").dt.normalize()
    history["index_code"] = history["index_code"].astype(str)
    history["close"] = pd.to_numeric(history["close"], errors="coerce")
    history = history[
        history["date"].le(pd.Timestamp(report_date).normalize())
        & history["index_code"].isin(REPORT_INDEX_CODES)
        & history["close"].gt(0)
    ]
    result: dict[str, list[float]] = {}
    for code, group in history.groupby("index_code", sort=False):
        values = (
            group.sort_values("date")
            .drop_duplicates("date", keep="last")
            .tail(points)["close"]
            .astype(float)
            .tolist()
        )
        if len(values) >= 2:
            result[str(code)] = values
    return result


def _sparkline_svg(values: list[float], change_pct: object) -> str:
    clean = np.asarray(values, dtype=float)
    clean = clean[np.isfinite(clean)]
    if clean.size < 2:
        return "<span class='sparkline-missing'>—</span>"
    width, height, pad = 116.0, 34.0, 2.5
    low, high = float(clean.min()), float(clean.max())
    xs = np.linspace(pad, width - pad, clean.size)
    if np.isclose(high, low):
        ys = np.full(clean.size, height / 2.0)
    else:
        ys = pad + (high - clean) / (high - low) * (height - 2 * pad)
    path = " ".join(
        f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}"
        for i, (x, y) in enumerate(zip(xs, ys, strict=True))
    )
    if change_pct is None or pd.isna(change_pct) or float(change_pct) == 0:
        direction = "flat"
    else:
        direction = "positive" if float(change_pct) > 0 else "negative"
    return (
        f"<svg class='sparkline {direction}' viewBox='0 0 {width:.0f} {height:.0f}' "
        "preserveAspectRatio='none' role='img' aria-label='近60个交易日走势'>"
        f"<path d='{path}'></path>"
        f"<circle cx='{xs[-1]:.1f}' cy='{ys[-1]:.1f}' r='2.1'></circle></svg>"
    )


def _return_badge(value: object, max_abs: float) -> str:
    if value is None or pd.isna(value):
        return "<span class='return-badge flat'>—</span>"
    numeric = float(value)
    if numeric == 0:
        return f"<span class='return-badge flat'>{_pct(numeric)}</span>"
    relative = min(abs(numeric) / max(max_abs, 1e-12), 1.0)
    alpha = 0.12 + 0.58 * relative
    if numeric > 0:
        background, foreground, direction = "194,65,59", "#991b1b", "positive"
    else:
        background, foreground, direction = "21,128,61", "#166534", "negative"
    return (
        f"<span class='return-badge {direction}' "
        f"style='background-color:rgba({background},{alpha:.3f});color:{foreground}'>"
        f"{_pct(numeric)}</span>"
    )


def _index_tables(
    index_snapshot: pd.DataFrame,
    sparkline_series: dict[str, list[float]] | None = None,
) -> str:
    sparkline_series = sparkline_series or {}
    ret_1_max = pd.to_numeric(index_snapshot["ret_1_pct"], errors="coerce").abs().max()
    ret_20_max = pd.to_numeric(index_snapshot["ret_20_pct"], errors="coerce").abs().max()
    ret_1_scale = float(ret_1_max) if pd.notna(ret_1_max) and ret_1_max > 0 else 1.0
    ret_20_scale = float(ret_20_max) if pd.notna(ret_20_max) and ret_20_max > 0 else 1.0
    sections: list[str] = []
    for group_name, _ in REPORT_INDEX_GROUPS:
        group = index_snapshot[index_snapshot["group"].eq(group_name)]
        rows: list[str] = []
        for row in group.itertuples(index=False):
            status_class = "available" if row.available else "missing"
            chart_href = (
                f"/chart.html?code={escape(str(row.code), quote=True)}"
                "&amp;asset=index&amp;returnView=index-strength"
            )
            rows.append(
                "<tr class='{}'><td class='code-cell' data-label='代码'><span class='code'>{}</span></td>"
                "<td class='index-name-cell' data-label='指数 / 定位'><div class='index-meta'>"
                "<a class='index-link' href='{}' target='_top'><strong>{}</strong></a>"
                "<small>{}</small></div></td>"
                "<td class='spark-cell' data-label='60日走势'>{}</td>"
                "<td class='num day-return' data-label='当日'>{}</td>"
                "<td class='num period-return' data-label='20日'>{}</td>"
                "<td class='source-cell' data-label='数据源'><span class='source {}'>{}</span></td>"
                "<td class='action-cell' data-label='操作'><a class='kline-link' href='{}' "
                "target='_top'>K线</a></td></tr>".format(
                    status_class,
                    escape(row.code),
                    chart_href,
                    escape(row.name),
                    escape(row.role),
                    _sparkline_svg(
                        sparkline_series.get(str(row.code), []),
                        row.ret_20_pct,
                    ),
                    _return_badge(row.ret_1_pct, ret_1_scale),
                    _return_badge(row.ret_20_pct, ret_20_scale),
                    "fallback" if row.source == "tencent_fallback" else "",
                    escape(_source_label(row.source)),
                    chart_href,
                )
            )
        sections.append(
            f"<div class='index-group'><h3>{escape(group_name)}</h3>"
            "<div class='table-wrap'><table><colgroup><col class='col-code'>"
            "<col class='col-index'><col class='col-spark'><col class='col-return'>"
            "<col class='col-return'><col class='col-source'><col class='col-action'></colgroup><thead><tr>"
            "<th>代码</th><th>指数 / 定位</th><th class='spark-head'>60日走势</th>"
            "<th class='num-head'>当日</th><th class='num-head'>20日</th><th>数据源</th>"
            "<th class='action-head'>操作</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div></div>"
        )
    return "".join(sections)


def _html_document(
    latest: pd.Series,
    quality: dict[str, object],
    index_snapshot: pd.DataFrame,
    index_history: pd.DataFrame | None = None,
) -> str:
    fallback = ""
    if quality["tencent_fallback_indexes"]:
        codes = "、".join(quality["tencent_fallback_indexes"])
        fallback = (
            f"<div class='warn'>指数 {escape(codes)} 使用腾讯回退；"
            "股票宽度仍全部来自本地通达信前复权数据。</div>"
        )
    missing = ""
    if quality["missing_indexes"]:
        codes = "、".join(quality["missing_indexes"])
        missing = f"<div class='warn'>指数 {escape(codes)} 缺少报告日同日数据，对应行不参与比较。</div>"
    cards = [
        (
            "B50",
            f"{latest['above_ma50_pct']:.1f}%",
            f"近5日 {latest['above_ma50_pct_change_5_pp']:+.1f}pp",
        ),
        (
            "B20",
            f"{latest['above_ma20_pct']:.1f}%",
            f"近5日 {latest['above_ma20_pct_change_5_pp']:+.1f}pp",
        ),
        (
            "B200",
            f"{latest['above_ma200_pct']:.1f}%",
            f"近10日 {latest['above_ma200_pct_change_10_pp']:+.1f}pp",
        ),
        (
            "250日收盘新高",
            str(int(latest["new_high_250_count"])),
            f"占比 {latest['new_high_250_pct']:.2f}%",
        ),
        (
            "250日收盘新低",
            str(int(latest["new_low_250_count"])),
            f"净值10日变化 {latest['net_nh_nl_250_change_10_pp']:+.2f}pp",
        ),
        (
            "当日涨 / 跌 / 平",
            f"{int(latest['up_count'])} / {int(latest['down_count'])} / {int(latest['flat_count'])}",
            f"净上涨占比 {latest['net_advance_pct']:+.1f}%",
        ),
    ]
    cards_html = "".join(
        f"<div class='card'><span>{escape(label)}</span><strong>{escape(value)}</strong>"
        f"<small>{escape(note)}</small></div>"
        for label, value, note in cards
    )
    figures = "".join(
        f"<section><h2>{escape(title)}</h2><p>{escape(note)}</p>"
        f"<img src='{name}' alt='{escape(title)}'></section>"
        for name, title, note in CHARTS
    )
    state_evidence = (
        f"B50 {latest['above_ma50_pct']:.1f}%（5日 {latest['above_ma50_pct_change_5_pp']:+.1f}pp）｜"
        f"B200 {latest['above_ma200_pct']:.1f}%（10日 {latest['above_ma200_pct_change_10_pp']:+.1f}pp）"
    )
    return f"""<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>A股市场观察 {quality['report_date']}</title><style>
:root{{--ink:#172033;--muted:#667085;--line:#d9e0ea;--paper:#f7f9fc;--blue:#2563eb;--warn:#fff7ed}}*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font-family:'Microsoft YaHei','Segoe UI',sans-serif;line-height:1.65}}main{{max-width:1180px;margin:auto;padding:36px 24px 64px}}header,section{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:28px;margin-bottom:20px}}h1{{font-size:32px;margin:0 0 6px}}h2{{font-size:23px;margin:0 0 6px}}h3{{font-size:17px;margin:18px 0 8px}}.sub,section p,.state small{{color:var(--muted)}}.state{{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:20px 0 6px}}.state strong{{font-size:22px;background:#eff6ff;color:#1d4ed8;border-radius:999px;padding:7px 16px}}.state small{{font-size:14px}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:22px 0 4px}}.card{{border:1px solid var(--line);border-radius:12px;padding:14px;min-width:0}}.card span,.card small{{display:block;color:var(--muted);font-size:13px}}.card strong{{display:block;font-size:20px;margin:3px 0;white-space:nowrap}}.index-group+ .index-group{{margin-top:22px}}.table-wrap{{overflow-x:auto;border:1px solid var(--line);border-radius:12px}}table{{border-collapse:collapse;table-layout:fixed;width:100%;min-width:870px}}.col-code{{width:90px}}.col-index{{width:190px}}.col-spark{{width:145px}}.col-return{{width:105px}}.col-source{{width:115px}}.col-action{{width:68px}}th,td{{padding:11px 12px;border-bottom:1px solid #edf0f5;text-align:left}}th{{font-size:12px;color:var(--muted);background:#f8fafc}}th.num-head{{text-align:right}}th.spark-head,.spark-cell{{text-align:center}}th.action-head,.action-cell{{text-align:right}}tbody tr:last-child td{{border-bottom:0}}td small{{display:block;color:var(--muted)}}.code,.num{{font-family:Consolas,'SFMono-Regular',monospace}}.num{{text-align:right;font-weight:700}}.index-meta{{min-width:0}}.index-link{{color:var(--ink);text-decoration:none}}.index-link:hover{{color:var(--blue)}}.kline-link{{display:inline-flex;align-items:center;justify-content:center;min-width:42px;padding:4px 8px;border:1px solid #bfdbfe;border-radius:7px;color:#1d4ed8;background:#eff6ff;font-size:12px;font-weight:700;text-decoration:none}}.kline-link:hover{{background:#dbeafe}}.sparkline{{display:block;width:116px;height:34px;margin:auto;overflow:visible}}.sparkline path{{fill:none;stroke:currentColor;stroke-width:1.35;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke}}.sparkline circle{{fill:currentColor}}.sparkline.positive{{color:#c2413b}}.sparkline.negative{{color:#15803d}}.sparkline.flat,.sparkline-missing{{color:#98a2b3}}.return-badge{{display:inline-block;min-width:76px;padding:4px 8px;border-radius:7px;text-align:right;line-height:1.35}}.return-badge.flat{{background:#f2f4f7;color:var(--muted)}}.source{{font-size:12px;color:var(--muted);white-space:nowrap}}.source.fallback{{color:#9a3412}}tr.missing{{opacity:.6}}img{{display:block;width:100%;height:auto;border-radius:8px;margin-top:14px}}.warn{{background:var(--warn);color:#9a3412;padding:11px 13px;border-radius:10px;margin-top:10px}}.method li{{margin-bottom:6px}}footer{{color:var(--muted);font-size:13px;padding:4px 8px}}
@media(max-width:900px){{main{{padding:14px 10px 36px}}header,section{{padding:17px;border-radius:12px}}h1{{font-size:25px;line-height:1.3}}h2{{font-size:19px}}.cards{{grid-template-columns:repeat(2,minmax(0,1fr))}}.card strong{{font-size:17px}}section p{{font-size:14px}}.state{{align-items:flex-start;flex-direction:column;gap:7px}}.table-wrap{{overflow:visible;border:0;background:transparent}}table,tbody{{display:block;width:100%;min-width:0}}colgroup,thead{{display:none}}tbody{{display:grid;gap:10px}}tbody tr{{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:'name action' 'code source' 'spark spark' 'day period';gap:8px 12px;padding:14px;border:1px solid var(--line);border-radius:12px;background:#fff}}tbody tr:hover{{background:#fff}}td{{height:auto;padding:0;border:0}}.code-cell{{grid-area:code}}.index-name-cell{{grid-area:name}}.spark-cell{{grid-area:spark;padding:6px 8px;border-radius:8px;background:#f8fafc;text-align:left}}.day-return{{grid-area:day;text-align:left}}.period-return{{grid-area:period;text-align:right}}.source-cell{{grid-area:source;text-align:right}}.action-cell{{grid-area:action;align-self:start;text-align:right}}.sparkline{{width:100%;height:46px}}.day-return::before,.period-return::before{{content:attr(data-label);display:block;margin-bottom:4px;color:var(--muted);font:700 11px Consolas,monospace}}.return-badge{{min-width:88px;text-align:center}}}}
@media(max-width:520px){{.cards{{grid-template-columns:1fr}}.card strong{{white-space:normal}}tbody tr{{padding:12px}}}}
</style></head><body><main><header><h1>A股市场观察（Lean）</h1><div class='sub'>{quality['report_date']}｜参考指数：深证综指｜沪深A股宽度（不含北交所）</div>{fallback}{missing}<div class='state'><strong>{escape(str(latest['market_breadth_state']))}</strong><small>{escape(state_evidence)}</small></div><div class='cards'>{cards_html}</div></header>
<section><h2>主要指数观察</h2><p>固定按规模、科创梯队和交易所/板块排列；迷你折线展示近60个交易日走势，涨跌幅背景深浅按各期限内绝对涨跌幅缩放。</p>{_index_tables(index_snapshot, build_index_sparkline_series(index_history, pd.Timestamp(quality['report_date'])) if index_history is not None else None)}</section>{figures}
<section class='method'><h2>口径与边界</h2><ul><li>宽度、新高低和涨跌家数只覆盖沪深A股；北证50仅作为独立指数观察。</li><li>B20/B50/B200分别使用具备对应历史长度且当日有效交易的股票作为分母。</li><li>新高/新低按前复权收盘价严格突破此前250个交易日收盘极值计算。</li><li>近5日、近10日及20日收益均为交易日口径；本报告不判断成交量确认、行业轮动或交易仓位。</li><li>通达信微盘股是微盘尾部观察指标，不等同于中证2000。</li></ul></section>
<footer>生成时间 {datetime.now().isoformat(timespec='seconds')}｜仅用于市场宽度与风格观察，不构成交易建议。</footer></main></body></html>"""


def _current_snapshot(latest: pd.Series) -> dict[str, object]:
    fields = (
        "date",
        "market_breadth_state",
        "stock_count",
        "up_count",
        "down_count",
        "flat_count",
        "net_advance_pct",
        "above_ma20_pct",
        "above_ma20_pct_change_5_pp",
        "above_ma50_pct",
        "above_ma50_pct_change_5_pp",
        "above_ma200_pct",
        "above_ma200_pct_change_10_pp",
        "new_high_250_count",
        "new_low_250_count",
        "new_high_250_pct",
        "new_low_250_pct",
        "net_nh_nl_250_pct",
        "net_nh_nl_250_ma5",
        "net_nh_nl_250_change_10_pp",
    )
    return {field: _json_value(latest.get(field)) for field in fields}


def generate_market_health_report(
    output_root: Path | str = OUTPUT_ROOT,
) -> dict[str, object]:
    _configure_matplotlib()
    health, indexes = _load_report_data()
    report_date = _latest_common_date(health, indexes)
    output_dir = Path(output_root) / report_date.date().isoformat()
    output_dir.mkdir(parents=True, exist_ok=True)
    latest = health[health["date"].eq(report_date)].iloc[-1]
    index_snapshot = build_report_index_snapshot(indexes, report_date)
    quality = _quality(latest, index_snapshot, report_date)
    if quality["status"] != "ready":
        blocked = {
            "status": "blocked",
            "quality": quality,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
        (output_dir / "snapshot.json").write_text(
            json.dumps(blocked, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return blocked

    for filename in OBSOLETE_CHARTS:
        (output_dir / filename).unlink(missing_ok=True)

    report_dates = health.loc[
        health["date"].le(report_date), "date"
    ].drop_duplicates().tail(250)
    start = pd.Timestamp(report_dates.min())
    trend_health = health[health["date"].isin(report_dates)].copy()
    reference = indexes[
        indexes["index_code"].eq(REFERENCE_CODE)
        & indexes["date"].between(start, report_date)
    ].sort_values("date")

    _plot_index_breadth_overlay(output_dir / CHARTS[0][0], trend_health, reference)

    trend_fields = [
        "date",
        "up_count",
        "down_count",
        "flat_count",
        "net_advance_pct",
        "net_advance_ma5",
        "above_ma50_pct",
        "above_ma200_pct",
        "new_high_250_count",
        "new_low_250_count",
        "net_nh_nl_250_pct",
        "net_nh_nl_250_ma5",
        "net_nh_nl_250_change_10_pp",
    ]
    snapshot = {
        "status": "ready",
        "report_date": report_date.date().isoformat(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "current": _current_snapshot(latest),
        "quality": quality,
        "index_snapshot": _records(index_snapshot),
        "trends": _records(trend_health[trend_fields]),
        "reference_index": _records(
            reference[["date", "index_code", "index_name", "close", "source"]]
        ),
    }
    (output_dir / "snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    chart_map = {
        "report_date": snapshot["report_date"],
        "charts": [
            {"file": name, "title": title, "source_note": note}
            for name, title, note in CHARTS
        ],
        "sources": {
            "stock_breadth": "data/analysis/stock_daily_factors.parquet（本地通达信前复权；仅沪深A股）",
            "reference_index": quality["source_by_index"].get(REFERENCE_CODE),
            "observation_indexes": quality["source_by_index"],
        },
    }
    (output_dir / "chart_map_and_sources.json").write_text(
        json.dumps(chart_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "report.html").write_text(
        _html_document(latest, quality, index_snapshot, indexes), encoding="utf-8"
    )
    latest_pointer = {
        "status": "ready",
        "report_date": snapshot["report_date"],
        "path": str(output_dir.as_posix()),
        "report": str((output_dir / "report.html").as_posix()),
    }
    Path(output_root).mkdir(parents=True, exist_ok=True)
    (Path(output_root) / "latest.json").write_text(
        json.dumps(latest_pointer, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "status": "ready",
        "output_dir": output_dir,
        "report_date": report_date,
        "quality": quality,
    }
