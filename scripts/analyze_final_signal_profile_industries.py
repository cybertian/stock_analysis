from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
FACTORS_PATH = ROOT / "data" / "analysis" / "stock_daily_factors.parquet"
PROFILE_PATH = ROOT / "data" / "company_analysis" / "external_profiles_cache.parquet"
OUTPUT_DIR = ROOT / "outputs" / "final_signal_profile_industry_report"

INK = "#1F2430"
MUTED = "#6F768A"
GRID = "#E6E8F0"
AXIS = "#D7DBE7"
BLUE_DARK = "#2E4780"
REPORT_TITLE = "Final Signal Profile 行业变化报告"
MIN_EXPANDING_SIGNAL_COUNT = 3
MAX_REPRESENTATIVE_STOCKS = 5
PROFILE_STALE_DAYS = 14


@dataclass(frozen=True)
class WindowDates:
    latest: pd.Timestamp
    prev_1: pd.Timestamp
    prev_5: pd.Timestamp
    prev_21: pd.Timestamp
    prior_21_dates: list[pd.Timestamp]
    recent_5_dates: list[pd.Timestamp]


def _normalize_code(series: pd.Series) -> pd.Series:
    return series.astype(str).str.zfill(6)


def _load_profile_map() -> pd.DataFrame:
    profiles = pd.read_parquet(PROFILE_PATH)
    profiles["code"] = _normalize_code(profiles["code"])
    if "fetched_at" in profiles.columns:
        profiles["_fetched_at"] = pd.to_datetime(profiles["fetched_at"], errors="coerce")
        profiles = profiles.sort_values(["code", "_fetched_at"])

    profile_map = profiles.drop_duplicates("code", keep="last")[
        ["code", "external_industry", "eastmoney_industry_hierarchy", "fetched_at"]
    ].copy()
    profile_map["profile_industry"] = (
        profile_map["external_industry"].fillna("").astype(str).str.strip()
    )
    profile_map.loc[profile_map["profile_industry"].eq(""), "profile_industry"] = "未覆盖profile行业"
    profile_map["industry_hierarchy"] = profile_map["eastmoney_industry_hierarchy"].fillna("").astype(str)
    return profile_map[["code", "profile_industry", "industry_hierarchy", "fetched_at"]]


def _load_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    signals = pd.read_parquet(SIGNALS_PATH)
    factors = pd.read_parquet(FACTORS_PATH)
    profile_map = _load_profile_map()

    for frame in (signals, factors):
        frame["date"] = pd.to_datetime(frame["date"])
        frame["code"] = _normalize_code(frame["code"])

    return signals, factors, profile_map


def _window_dates(signals: pd.DataFrame) -> WindowDates:
    all_dates = [pd.Timestamp(value) for value in sorted(signals["date"].dropna().unique())]
    if len(all_dates) < 27:
        raise RuntimeError("Need at least 27 trading dates to calculate 5d and 21d windows.")
    return WindowDates(
        latest=all_dates[-1],
        prev_1=all_dates[-2],
        prev_5=all_dates[-6],
        prev_21=all_dates[-22],
        prior_21_dates=all_dates[-22:-1],
        recent_5_dates=all_dates[-5:],
    )


def _signal_profile_frame(signals: pd.DataFrame, profile_map: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "date",
        "code",
        "name",
        "signal_source",
        "signal_score",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
    ]
    frame = signals.loc[signals["final_signal"].fillna(False), columns].copy()
    frame = frame.merge(profile_map, on="code", how="left")
    frame["profile_industry"] = frame["profile_industry"].fillna("未覆盖profile行业")
    frame["industry_hierarchy"] = frame["industry_hierarchy"].fillna("")
    return frame


def _daily_trends(fs_profile: pd.DataFrame, signals: pd.DataFrame, windows: WindowDates) -> pd.DataFrame:
    dates = [pd.Timestamp(value) for value in sorted(signals["date"].dropna().unique())]
    industries = sorted(fs_profile["profile_industry"].dropna().unique())
    grid = pd.MultiIndex.from_product([dates, industries], names=["date", "profile_industry"]).to_frame(index=False)

    counts = (
        fs_profile.groupby(["date", "profile_industry"])["code"]
        .nunique()
        .rename("signal_count")
        .reset_index()
    )
    daily = grid.merge(counts, on=["date", "profile_industry"], how="left")
    daily["signal_count"] = daily["signal_count"].fillna(0).astype(int)
    daily = daily.sort_values(["profile_industry", "date"])

    grouped = daily.groupby("profile_industry", group_keys=False)
    daily["delta_1d"] = grouped["signal_count"].diff(1).fillna(0).astype(int)
    daily["delta_5d"] = grouped["signal_count"].diff(5).fillna(0).astype(int)
    daily["avg_prior_21d_signal_count"] = grouped["signal_count"].transform(
        lambda values: values.shift(1).rolling(21, min_periods=1).mean()
    )
    daily["max_prior_21d_signal_count"] = grouped["signal_count"].transform(
        lambda values: values.shift(1).rolling(21, min_periods=1).max()
    )
    daily["active_days_prior_21d"] = grouped["signal_count"].transform(
        lambda values: values.shift(1).gt(0).rolling(21, min_periods=1).sum()
    )
    daily["delta_vs_prior_21d_avg"] = daily["signal_count"] - daily["avg_prior_21d_signal_count"].fillna(0)
    daily["new_today_after_21d_quiet"] = (
        daily["signal_count"].gt(0) & daily["max_prior_21d_signal_count"].fillna(0).eq(0)
    )
    return daily


def _rps_industry_trends(factors: pd.DataFrame, profile_map: pd.DataFrame, windows: WindowDates) -> pd.DataFrame:
    frame = factors.merge(profile_map[["code", "profile_industry"]], on="code", how="inner")
    frame = frame[frame["profile_industry"].ne("未覆盖profile行业")].copy()
    frame["rps_composite"] = frame[["rps_20", "rps_30", "rps_50", "rps_120", "rps_250"]].mean(axis=1)
    aggregate = (
        frame.groupby(["date", "profile_industry"])
        .agg(
            median_rps_20=("rps_20", "median"),
            median_rps_30=("rps_30", "median"),
            median_rps_50=("rps_50", "median"),
            median_rps_120=("rps_120", "median"),
            median_rps_250=("rps_250", "median"),
            median_rps_composite=("rps_composite", "median"),
        )
        .reset_index()
    )

    latest = aggregate[aggregate["date"].eq(windows.latest)].drop(columns=["date"])
    prev_5 = aggregate[aggregate["date"].eq(windows.prev_5)][
        ["profile_industry", "median_rps_composite", "median_rps_30", "median_rps_50"]
    ].rename(
        columns={
            "median_rps_composite": "median_rps_composite_5d_ago",
            "median_rps_30": "median_rps_30_5d_ago",
            "median_rps_50": "median_rps_50_5d_ago",
        }
    )
    prev_21 = aggregate[aggregate["date"].eq(windows.prev_21)][
        ["profile_industry", "median_rps_composite", "median_rps_30", "median_rps_50"]
    ].rename(
        columns={
            "median_rps_composite": "median_rps_composite_21d_ago",
            "median_rps_30": "median_rps_30_21d_ago",
            "median_rps_50": "median_rps_50_21d_ago",
        }
    )

    result = latest.merge(prev_5, on="profile_industry", how="left").merge(
        prev_21, on="profile_industry", how="left"
    )
    result["median_rps_composite_delta_5d"] = (
        result["median_rps_composite"] - result["median_rps_composite_5d_ago"]
    )
    result["median_rps_composite_delta_21d"] = (
        result["median_rps_composite"] - result["median_rps_composite_21d_ago"]
    )
    result["median_rps_30_delta_5d"] = result["median_rps_30"] - result["median_rps_30_5d_ago"]
    result["median_rps_50_delta_5d"] = result["median_rps_50"] - result["median_rps_50_5d_ago"]
    return result



def _stock_flow(fs_profile: pd.DataFrame, windows: WindowDates) -> pd.DataFrame:
    latest = fs_profile[fs_profile["date"].eq(windows.latest)].copy()
    prev_1_codes = set(fs_profile[fs_profile["date"].eq(windows.prev_1)]["code"])
    latest_codes = set(latest["code"])

    latest["flow_status"] = latest["code"].map(lambda code: "new_1d" if code not in prev_1_codes else "continuing")

    dropped = fs_profile[
        fs_profile["date"].eq(windows.prev_1) & ~fs_profile["code"].isin(latest_codes)
    ].copy()
    dropped["flow_status"] = "exited_1d"
    return pd.concat([latest, dropped], ignore_index=True).sort_values(
        ["profile_industry", "flow_status", "rps_30"], ascending=[True, True, False]
    )


def _recent_cold_start(fs_profile: pd.DataFrame, windows: WindowDates) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    by_code = fs_profile.sort_values("date").groupby("code", sort=False)
    latest_active_codes = set(fs_profile[fs_profile["date"].eq(windows.latest)]["code"])

    all_dates = [pd.Timestamp(value) for value in sorted(fs_profile["date"].dropna().unique())]
    date_index = {date: idx for idx, date in enumerate(all_dates)}

    for code, group in by_code:
        signal_dates = [pd.Timestamp(value) for value in sorted(group["date"].unique())]
        recent_signal_dates = [date for date in signal_dates if date in windows.recent_5_dates]
        if not recent_signal_dates:
            continue
        first_recent = recent_signal_dates[0]
        first_idx = date_index[first_recent]
        lookback_dates = set(all_dates[max(0, first_idx - 21) : first_idx])
        if any(date in lookback_dates for date in signal_dates):
            continue

        row = group[group["date"].eq(first_recent)].iloc[-1].to_dict()
        row["first_signal_date_in_recent_5d"] = first_recent
        row["active_on_latest_date"] = code in latest_active_codes
        rows.append(row)

    if not rows:
        return pd.DataFrame(
            columns=[
                "first_signal_date_in_recent_5d",
                "active_on_latest_date",
                "date",
                "code",
                "name",
                "profile_industry",
                "signal_score",
                "rps_20",
                "rps_30",
                "rps_50",
                "rps_120",
                "rps_250",
            ]
        )
    result = pd.DataFrame(rows)
    return result.sort_values(
        ["active_on_latest_date", "first_signal_date_in_recent_5d", "profile_industry", "rps_30"],
        ascending=[False, False, True, False],
    )


def _latest_dashboard(
    daily: pd.DataFrame,
    rps_trends: pd.DataFrame,
    fs_profile: pd.DataFrame,
    stock_flow: pd.DataFrame,
    recent_cold_start: pd.DataFrame,
    windows: WindowDates,
) -> pd.DataFrame:
    latest = daily[daily["date"].eq(windows.latest)].copy()
    latest = latest.rename(columns={"signal_count": "latest_signal_count"})

    flow_counts = (
        stock_flow.pivot_table(
            index="profile_industry",
            columns="flow_status",
            values="code",
            aggfunc="nunique",
            fill_value=0,
        )
        .reset_index()
        .rename_axis(None, axis=1)
    )
    for column in ["new_1d", "continuing", "exited_1d"]:
        if column not in flow_counts.columns:
            flow_counts[column] = 0

    cold_counts = (
        recent_cold_start.groupby("profile_industry")
        .agg(
            recent_cold_start_stock_count=("code", "nunique"),
            recent_cold_start_active_latest_count=("active_on_latest_date", "sum"),
        )
        .reset_index()
    )

    signal_rps = (
        fs_profile[fs_profile["date"].eq(windows.latest)]
        .groupby("profile_industry")
        .agg(
            signal_median_rps_20=("rps_20", "median"),
            signal_median_rps_30=("rps_30", "median"),
            signal_median_rps_50=("rps_50", "median"),
            signal_median_score=("signal_score", "median"),
        )
        .reset_index()
    )

    reps = (
        fs_profile[fs_profile["date"].eq(windows.latest)]
        .sort_values(["profile_industry", "rps_30", "rps_50"], ascending=[True, False, False])
        .groupby("profile_industry")
        .head(MAX_REPRESENTATIVE_STOCKS)
        .groupby("profile_industry")
        .apply(lambda frame: "；".join((frame["name"].astype(str) + "(" + frame["code"] + ")").tolist()))
        .rename("representative_signal_stocks")
        .reset_index()
    )

    dashboard = (
        latest.merge(rps_trends, on="profile_industry", how="left")
        .merge(flow_counts, on="profile_industry", how="left")
        .merge(cold_counts, on="profile_industry", how="left")
        .merge(signal_rps, on="profile_industry", how="left")
        .merge(reps, on="profile_industry", how="left")
    )
    fill_zero = [
        "new_1d",
        "continuing",
        "exited_1d",
        "recent_cold_start_stock_count",
        "recent_cold_start_active_latest_count",
    ]
    dashboard[fill_zero] = dashboard[fill_zero].fillna(0).astype(int)

    dashboard["industry_state"] = dashboard.apply(_classify_industry_state, axis=1)
    return dashboard.sort_values(
        ["latest_signal_count", "delta_vs_prior_21d_avg", "median_rps_composite"],
        ascending=[False, False, False],
    )


def _classify_industry_state(row: pd.Series) -> str:
    signal_count = int(row.get("latest_signal_count") or 0)
    count_up = signal_count > 0 and row["delta_vs_prior_21d_avg"] > 0 and row["delta_5d"] > 0
    count_down = signal_count > 0 and row["delta_vs_prior_21d_avg"] < 0 and row["delta_5d"] < 0
    rps_delta = row.get("median_rps_composite_delta_5d")
    rps_up = pd.notna(rps_delta) and rps_delta > 0
    rps_down = pd.notna(rps_delta) and rps_delta < 0
    if row["recent_cold_start_active_latest_count"] > 0 and signal_count < MIN_EXPANDING_SIGNAL_COUNT:
        return "冷启动线索"
    if count_up and signal_count < MIN_EXPANDING_SIGNAL_COUNT:
        return "观察"
    if count_up and rps_up:
        return "数量扩散且RPS增强"
    if count_up and rps_down:
        return "数量扩散但RPS回落"
    if count_down and rps_down:
        return "数量收缩且RPS走弱"
    if signal_count > 0 and row["active_days_prior_21d"] >= 15:
        return "持续活跃"
    if signal_count == 0 and row["active_days_prior_21d"] > 0:
        return "暂时熄火"
    return "观察"


def _format_number(value: object, digits: int = 2) -> str:
    if pd.isna(value):
        return ""
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _esc(value: object) -> str:
    return html.escape(str(value or ""))


def _format_generated_at() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z")


def _profile_freshness(latest_signals: pd.DataFrame, latest_date: pd.Timestamp) -> dict[str, object]:
    fetched_source = latest_signals.get("fetched_at", pd.Series(pd.NaT, index=latest_signals.index))
    fetched = pd.to_datetime(fetched_source, errors="coerce")
    covered = latest_signals["profile_industry"].fillna("").astype(str).str.strip().ne("未覆盖profile行业")
    latest_day = pd.Timestamp(latest_date).normalize()
    fetched_days = fetched.dt.normalize()
    age_days = (latest_day - fetched_days).dt.days
    stale = age_days.gt(PROFILE_STALE_DAYS) | fetched.isna()
    return {
        "covered_count": int(covered.sum()),
        "total_count": int(len(latest_signals)),
        "coverage_pct": float(covered.mean() * 100) if len(latest_signals) else 0.0,
        "stale_count": int(stale.sum()),
        "missing_fetched_at_count": int(fetched.isna().sum()),
        "oldest_fetched_at": fetched.min(),
        "newest_fetched_at": fetched.max(),
    }


def _format_date(value: object) -> str:
    if pd.isna(value):
        return ""
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _stock_links(value: object, limit: int = MAX_REPRESENTATIVE_STOCKS) -> str:
    links = []
    items = [item.strip() for item in str(value or "").split("；") if item.strip()]
    for item in items[:limit]:
        if "(" not in item or ")" not in item:
            links.append(_esc(item))
            continue
        name, _, rest = item.rpartition("(")
        code = rest.rstrip(")").strip()
        if not code.isdigit() or len(code) != 6:
            links.append(_esc(item))
            continue
        label = f"{_esc(name)}({code})"
        links.append(
            f'<a class="stock-link" href="/chart.html?code={code}&amp;watchlist=final'
            f'&amp;returnView=sector-analysis&amp;returnReport=profile-industry" '
            f'target="_blank" rel="noopener">{label}</a>'
        )
    if len(items) > limit:
        links.append(f"等 {len(items)} 只")
    return "；".join(links) or "-"


def _signed_number(value: object, digits: int = 2) -> str:
    if pd.isna(value):
        return ""
    return f"{float(value):+.{digits}f}"


def _num_cell(value: object, digits: int = 2, signed: bool = False) -> str:
    if pd.isna(value):
        return ""
    if signed:
        text = _signed_number(value, digits)
        klass = "num pos" if float(value) >= 0 else "num neg"
    else:
        text = f"{float(value):.{digits}f}" if isinstance(value, float) else str(value)
        klass = "num"
    return f"<span class='{klass}'>{_esc(text)}</span>"


def _industry_table_html(
    frame: pd.DataFrame,
    title: str,
    subtitle: str,
    limit: int = 12,
    include_representative_stocks: bool = True,
) -> str:
    body = []
    columns = [
        "profile_industry",
        "latest_signal_count",
        "delta_5d",
        "delta_vs_prior_21d_avg",
        "median_rps_composite",
        "median_rps_composite_delta_5d",
        "industry_state",
    ]
    if include_representative_stocks:
        columns.append("representative_signal_stocks")
    work = frame.copy()
    rows = work[columns].head(limit).copy()
    for row in rows.to_dict("records"):
        stocks_cell = (
            f"<td class='stocks'>{_stock_links(row.get('representative_signal_stocks'))}</td>"
            if include_representative_stocks
            else ""
        )
        body.append(
            "<tr>"
            f"<td class='name'>{_esc(row['profile_industry'])}</td>"
            f"<td class='num'>{int(row['latest_signal_count'])}</td>"
            f"<td class='num movement'>{_num_cell(row['delta_5d'], 0, signed=True)}</td>"
            f"<td class='num movement'>{_num_cell(row['delta_vs_prior_21d_avg'], 2, signed=True)}</td>"
            f"<td class='num'>{_num_cell(row['median_rps_composite'], 2)}</td>"
            f"<td class='num movement'>{_num_cell(row['median_rps_composite_delta_5d'], 2, signed=True)}</td>"
            f"<td class='state'>{_esc(row['industry_state'])}</td>"
            f"{stocks_cell}"
            "</tr>"
        )
    if not body:
        colspan = 8 if include_representative_stocks else 7
        body.append(f"<tr><td colspan='{colspan}'>当前没有符合该口径的 profile 行业。</td></tr>")
    stocks_col = '<col class="col-stocks">' if include_representative_stocks else ""
    stocks_header = "<th>代表个股</th>" if include_representative_stocks else ""
    return f"""
    <section class="report-section">
      <h2>{_esc(title)}</h2>
      <p class="section-note">{_esc(subtitle)}</p>
      <div class="table-scroll">
      <table class="industry-table">
        <colgroup>
          <col class="col-industry">
          <col class="col-count">
          <col class="col-delta">
          <col class="col-prior">
          <col class="col-rps">
          <col class="col-rps-delta">
          <col class="col-state">
          {stocks_col}
        </colgroup>
        <thead><tr>
          <th>profile 行业</th><th>信号数</th><th>5日变化</th><th>较21日均值</th>
          <th>中位RPS</th><th>RPS变化</th><th>状态</th>{stocks_header}
        </tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table>
      </div>
    </section>
    """



def _cold_start_table_html(frame: pd.DataFrame, title: str, subtitle: str, limit: int = 40) -> str:
    rows = frame.head(limit).copy()
    body = []
    for row in rows.to_dict("records"):
        stock = f"{row['name']}({row['code']})"
        body.append(
            "<tr>"
            f"<td>{pd.Timestamp(row['first_signal_date_in_recent_5d']):%Y-%m-%d}</td>"
            f"<td class='name'>{_esc(row['profile_industry'])}</td>"
            f"<td class='stocks'>{_stock_links(stock)}</td>"
            f"<td class='num'>{_num_cell(row['signal_score'], 2)}</td>"
            f"<td class='num'>{_num_cell(row['rps_30'], 2)}</td>"
            "</tr>"
        )
    if not body:
        body.append("<tr><td colspan='5'>当前没有符合该口径的冷启动股票。</td></tr>")
    return f"""
    <section class="report-section">
      <h2>{_esc(title)}</h2>
      <p class="section-note">{_esc(subtitle)}</p>
      <div class="table-scroll">
      <table class="stock-event-table">
        <colgroup>
          <col class="col-date">
          <col class="col-industry">
          <col class="col-stock">
          <col class="col-score">
          <col class="col-rps">
        </colgroup>
        <thead><tr>
          <th>首次出现日</th><th>profile 行业</th><th>股票</th><th>信号分</th><th>RPS30</th>
        </tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table>
      </div>
    </section>
    """


def _flow_table_html(frame: pd.DataFrame, title: str, subtitle: str, limit: int = 25) -> str:
    rows = frame.head(limit).copy()
    body = []
    for row in rows.to_dict("records"):
        stock = f"{row['name']}({row['code']})"
        body.append(
            "<tr>"
            f"<td class='name'>{_esc(row['profile_industry'])}</td>"
            f"<td class='stocks'>{_stock_links(stock)}</td>"
            f"<td>{_esc(row['flow_status'])}</td>"
            f"<td>{_esc(row['signal_source'])}</td>"
            f"<td class='num'>{_num_cell(row['signal_score'], 2)}</td>"
            f"<td class='num'>{_num_cell(row['rps_30'], 2)}</td>"
            "</tr>"
        )
    if not body:
        body.append("<tr><td colspan='6'>当前没有符合该口径的股票流记录。</td></tr>")
    return f"""
    <section class="report-section">
      <h2>{_esc(title)}</h2>
      <p class="section-note">{_esc(subtitle)}</p>
      <div class="table-scroll">
      <table class="stock-flow-table">
        <colgroup>
          <col class="col-industry">
          <col class="col-stock">
          <col class="col-flow">
          <col class="col-source">
          <col class="col-score">
          <col class="col-rps">
        </colgroup>
        <thead><tr>
          <th>profile 行业</th><th>股票</th><th>流向</th><th>来源</th>
          <th>信号分</th><th>RPS30</th>
        </tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table>
      </div>
    </section>
    """


def _markdown_table(frame: pd.DataFrame, columns: list[str], limit: int = 12) -> str:
    if frame.empty:
        return "无"
    table = frame[columns].head(limit).copy()
    for column in table.columns:
        if pd.api.types.is_datetime64_any_dtype(table[column]):
            table[column] = table[column].dt.strftime("%Y-%m-%d")
    return table.to_markdown(index=False, floatfmt=".2f")


def _write_report(
    dashboard: pd.DataFrame,
    daily: pd.DataFrame,
    stock_flow: pd.DataFrame,
    recent_cold_start: pd.DataFrame,
    fs_profile: pd.DataFrame,
    windows: WindowDates,
) -> Path:
    latest_active = dashboard[dashboard["latest_signal_count"] > 0].copy()
    latest_signals = fs_profile[fs_profile["date"].eq(windows.latest)].copy()
    freshness = _profile_freshness(latest_signals, windows.latest)

    source_mix = (
        latest_signals.groupby("signal_source")["code"].nunique().sort_values(ascending=False).reset_index()
    )
    source_mix.columns = ["signal_source", "stock_count"]

    priority = latest_active[latest_active["industry_state"].eq("数量扩散且RPS增强")].sort_values(
        ["delta_5d", "median_rps_composite_delta_5d", "latest_signal_count"],
        ascending=[False, False, False],
    )
    weakening = latest_active[latest_active["industry_state"].eq("数量收缩且RPS走弱")].sort_values(
        ["delta_5d", "median_rps_composite_delta_5d", "latest_signal_count"],
        ascending=[True, True, False],
    )
    cold_active = recent_cold_start[recent_cold_start["active_on_latest_date"].eq(True)].sort_values(
        ["first_signal_date_in_recent_5d", "profile_industry", "rps_30"],
        ascending=[False, True, False],
    )
    industry_columns = [
        "profile_industry",
        "latest_signal_count",
        "delta_5d",
        "recent_cold_start_active_latest_count",
        "median_rps_composite",
        "median_rps_composite_delta_5d",
        "industry_state",
        "representative_signal_stocks",
    ]
    cooling_columns = [column for column in industry_columns if column != "representative_signal_stocks"]

    lines = [
        "# Final Signal Profile 行业变化报告",
        "",
        f"- 最新交易日：{windows.latest:%Y-%m-%d}",
        f"- 前 21 个交易日窗口：{windows.prior_21_dates[0]:%Y-%m-%d} 至 {windows.prior_21_dates[-1]:%Y-%m-%d}",
        f"- 最近 5 个交易日窗口：{windows.recent_5_dates[0]:%Y-%m-%d} 至 {windows.recent_5_dates[-1]:%Y-%m-%d}",
        f"- 最新 final signal 股票数：{latest_signals['code'].nunique()}",
        f"- 最新出现 final signal 的 profile 行业数：{latest_active['profile_industry'].nunique()}",
        "",
        "## 口径",
        "",
        "- 行业来自 `external_profiles_cache.parquet.external_industry`，不使用通达信行业/概念映射。",
        "- `final_signal` 来自 `stock_daily_signals.parquet`，且已包含手工 base stock 过滤。",
        "- profile 行业没有原生行业指数，因此行业 RPS 用行业内股票 RPS 的中位数聚合。",
        "- 本报告只分析 final signal 股票本身的行业分布、流入流出和强弱变化。",
        f"- 数量扩散类行业至少要求最新 final signal 股票数 >= {MIN_EXPANDING_SIGNAL_COUNT}；低于该门槛的单票/双票异动归为冷启动或观察。",
        f"- profile 行业覆盖：{freshness['covered_count']}/{freshness['total_count']} ({freshness['coverage_pct']:.1f}%)；"
        f"fetched_at 范围：{_format_date(freshness['oldest_fetched_at'])} 至 {_format_date(freshness['newest_fetched_at'])}；"
        f"超过 {PROFILE_STALE_DAYS} 天或缺少 fetched_at：{freshness['stale_count']} 只。",
        "",
        "## 信号来源结构",
        "",
        _markdown_table(source_mix, ["signal_source", "stock_count"], limit=10),
        "",
        "## 优先跟踪行业：数量扩散且 RPS 增强",
        "",
        _markdown_table(priority, industry_columns, limit=8),
        "",
        "## 降温行业：数量收缩且 RPS 走弱",
        "",
        _markdown_table(weakening, cooling_columns, limit=8),
        "",
        "## 最近 5 日冷启动且最新仍有效的股票",
        "",
        _markdown_table(
            cold_active,
            [
                "first_signal_date_in_recent_5d",
                "code",
                "name",
                "profile_industry",
                "signal_score",
                "rps_20",
                "rps_30",
                "rps_50",
            ],
            limit=20,
        ),
        "",
        "## 输出文件",
        "",
        "- `profile_industry_daily_trends.csv`：每日 profile 行业 signal 数量趋势。",
        "- `profile_industry_latest_dashboard.csv`：最新交易日行业看板和状态标签。",
        "- `recent_new_profile_industry_stocks.csv`：最近 5 日冷启动股票。",
        "- `profile_industry_stock_flows.csv`：最新交易日新进、继续、退出股票流。",
        "",
    ]

    report_path = OUTPUT_DIR / "final_signal_profile_industry_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    _write_html_report(dashboard, stock_flow, recent_cold_start, fs_profile, windows)
    return report_path


def _write_html_report(
    dashboard: pd.DataFrame,
    stock_flow: pd.DataFrame,
    recent_cold_start: pd.DataFrame,
    fs_profile: pd.DataFrame,
    windows: WindowDates,
) -> Path:
    latest_active = dashboard[dashboard["latest_signal_count"] > 0].copy()
    latest_signals = fs_profile[fs_profile["date"].eq(windows.latest)].copy()
    freshness = _profile_freshness(latest_signals, windows.latest)

    up = latest_active[latest_active["industry_state"].eq("数量扩散且RPS增强")].sort_values(
        ["delta_5d", "median_rps_composite_delta_5d", "latest_signal_count"],
        ascending=[False, False, False],
    )
    weak = latest_active[latest_active["industry_state"].eq("数量收缩且RPS走弱")].sort_values(
        ["delta_5d", "median_rps_composite_delta_5d", "latest_signal_count"],
        ascending=[True, True, False],
    )
    cold_active = recent_cold_start[recent_cold_start["active_on_latest_date"].eq(True)].sort_values(
        ["first_signal_date_in_recent_5d", "profile_industry", "rps_30"],
        ascending=[False, True, False],
    )

    leading = latest_active.sort_values("latest_signal_count", ascending=False).head(5)
    expanding = up.head(5)
    weakening = weak.head(5)
    cold_names = "、".join(
        (cold_active["name"].astype(str) + "(" + cold_active["code"].astype(str).str.zfill(6) + ")").head(8)
    ) or "暂无"
    leading_names = "、".join(leading["profile_industry"].astype(str)) or "暂无"
    expanding_names = "、".join(expanding["profile_industry"].astype(str)) or "暂无"
    weakening_names = "、".join(weakening["profile_industry"].astype(str)) or "暂无"
    stale_profile_text = (
        f"{freshness['stale_count']} 只超过 {PROFILE_STALE_DAYS} 天或缺少 fetched_at；"
        f"fetched_at 范围 {_format_date(freshness['oldest_fetched_at'])} 至 {_format_date(freshness['newest_fetched_at'])}"
    )

    html_path = OUTPUT_DIR / f"final_signal_profile_industry_report_{windows.latest:%Y-%m-%d}.html"
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(REPORT_TITLE)}</title>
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
  p {{ margin: 0 0 10px; }}
  .report-header {{ margin-bottom: 18px; }}
  .meta {{ color: {MUTED}; margin-bottom: 0; }}
  .summary {{ border-left: 4px solid {BLUE_DARK}; padding: 11px 14px; background: #F4F7FD; margin-bottom: 16px; }}
  .summary ul {{ margin: 7px 0 0; padding-left: 20px; }}
  .summary li {{ margin-bottom: 6px; }}
  .metrics {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 20px; }}
  .metric {{ border: 1px solid {AXIS}; padding: 9px 10px; break-inside: avoid; }}
  .metric-label {{ color: {MUTED}; font-size: 8.5pt; overflow-wrap: anywhere; }}
  .metric-value {{ font-size: 18pt; font-weight: 700; margin-top: 3px; overflow-wrap: anywhere; }}
  .report-section {{ margin-bottom: 22px; break-inside: auto; }}
  .section-note {{ color: {MUTED}; margin-bottom: 8px; }}
  .table-scroll {{ width: 100%; max-width: 100%; overflow-x: auto; overflow-y: hidden; -webkit-overflow-scrolling: touch; }}
  table {{ width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 8.1pt; }}
  .industry-table .col-industry {{ width: 12%; }}
  .industry-table .col-count {{ width: 5%; }}
  .industry-table .col-delta {{ width: 7%; }}
  .industry-table .col-prior {{ width: 8%; }}
  .industry-table .col-rps {{ width: 7%; }}
  .industry-table .col-rps-delta {{ width: 8%; }}
  .industry-table .col-state {{ width: 13%; }}
  .industry-table .col-stocks {{ width: 40%; }}
  .stock-event-table .col-date {{ width: 14%; }}
  .stock-event-table .col-industry {{ width: 28%; }}
  .stock-event-table .col-stock {{ width: 28%; }}
  .stock-event-table .col-score {{ width: 15%; }}
  .stock-event-table .col-rps {{ width: 15%; }}
  .stock-flow-table .col-industry {{ width: 27%; }}
  .stock-flow-table .col-stock {{ width: 25%; }}
  .stock-flow-table .col-flow {{ width: 14%; }}
  .stock-flow-table .col-source {{ width: 12%; }}
  .stock-flow-table .col-score {{ width: 11%; }}
  .stock-flow-table .col-rps {{ width: 11%; }}
  thead {{ display: table-header-group; }}
  tr {{ break-inside: avoid; }}
  th, td {{ border-bottom: 1px solid {GRID}; padding: 5px; vertical-align: top; }}
  th {{ text-align: left; color: #464C55; background: #F4F5F7; }}
  .num {{ text-align: right; white-space: nowrap; font-family: Consolas, monospace; }}
  .name {{ font-weight: 600; }}
  .stocks {{ overflow-wrap: anywhere; word-break: normal; line-height: 1.45; }}
  .state {{ line-height: 1.45; }}
  .stock-link {{ color: {BLUE_DARK}; text-decoration: none; font-weight: 600; }}
  .stock-link:hover {{ text-decoration: underline; }}
  .pos {{ color: #C2410C; font-weight: 700; }}
  .neg {{ color: #15803D; font-weight: 700; }}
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
    .table-scroll {{ width: auto; max-width: none; margin: 0 -12px; padding: 0 12px 8px; }}
    table {{ table-layout: auto; font-size: 12px; }}
    .industry-table {{ min-width: 820px; }}
    .stock-event-table {{ min-width: 600px; }}
    .stock-flow-table {{ min-width: 720px; }}
    th, td {{ padding: 7px 6px; }}
    .stocks {{ line-height: 1.45; }}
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
    <h1>{_esc(REPORT_TITLE)}</h1>
    <p class="meta">数据日期：{windows.latest:%Y-%m-%d}　生成时间：{_esc(_format_generated_at())}</p>
  </header>

  <section class="summary">
    <h2>Executive Summary</h2>
    <ul>
      <li><strong>profile 行业信号集中在少数主线。</strong>最新 final signal 股票 {latest_signals['code'].nunique()} 只，覆盖 {latest_active['profile_industry'].nunique()} 个 profile 行业；数量最多的方向是 {_esc(leading_names)}。</li>
      <li><strong>数量与 RPS 需要同时判断。</strong>当前符合数量扩散和 RPS 增强的代表行业包括 {_esc(expanding_names)}。</li>
      <li><strong>数量收缩且 RPS 走弱的方向降低优先级。</strong>当前需要观察退潮压力的行业包括 {_esc(weakening_names)}。</li>
      <li><strong>冷启动股票用于发现新线索。</strong>最近 5 个交易日冷启动且最新仍有效的股票 {int(cold_active['code'].nunique())} 只，代表包括 {_esc(cold_names)}。</li>
    </ul>
  </section>


  <section class="metrics">
    <div class="metric"><div class="metric-label">final signal 股票</div><div class="metric-value">{latest_signals['code'].nunique()}</div></div>
    <div class="metric"><div class="metric-label">活跃 profile 行业</div><div class="metric-value">{latest_active['profile_industry'].nunique()}</div></div>
    <div class="metric"><div class="metric-label">优先跟踪行业</div><div class="metric-value">{len(up)}</div></div>
    <div class="metric"><div class="metric-label">profile 过旧/缺失</div><div class="metric-value">{freshness['stale_count']}</div></div>
  </section>

  {_industry_table_html(
      up,
      '优先跟踪行业：数量扩散且 RPS 增强',
      f'同时满足最新 final signal 股票数不少于 {MIN_EXPANDING_SIGNAL_COUNT}、5 日信号数量增加、较 21 日均值增加、行业中位 RPS 5 日增强。',
      8,
  )}
  {_industry_table_html(
      weak,
      '降温行业：数量收缩且 RPS 走弱',
      '同时满足 5 日信号数量减少、行业中位 RPS 5 日下降。',
      8,
      include_representative_stocks=False,
  )}
  {_cold_start_table_html(
      cold_active,
      '最近 5 日冷启动且最新仍有效的股票',
      '定义：最近 5 个交易日首次出现 final signal，且首次出现日前 21 个交易日没有 final signal；仅保留最新交易日仍有效的股票。',
      10,
  )}

  <section class="report-section">
    <h2>行动建议</h2>
    <ol>
      <li><strong>优先跟踪：</strong>{_esc(expanding_names)}。这些方向同时具备信号扩散和行业中位 RPS 改善。</li>
      <li><strong>新线索池：</strong>冷启动且最新仍有效的股票 {int(cold_active['code'].nunique())} 只，优先结合个股形态、成交和所属行业是否进入优先跟踪名单。</li>
      <li><strong>降低优先级：</strong>{_esc(weakening_names)}。除非出现新的冷启动股票或代表个股重新转强，否则先按退潮方向处理。</li>
      <li><strong>注意画像新鲜度：</strong>{_esc(stale_profile_text)}。</li>
    </ol>
  </section>

  <section class="report-section caveat">
    <h2>口径与限制</h2>
    <p>行业来自 external_profiles_cache.parquet 的外部行业标签，不使用通达信行业/概念映射。final_signal 已包含手工 base stock 过滤。profile 行业没有原生行业指数，因此行业 RPS 使用已覆盖 Profile 股票的中位数聚合，不等同于指数涨跌。</p>
    <p class="small">profile 行业覆盖：{freshness['covered_count']}/{freshness['total_count']} ({freshness['coverage_pct']:.1f}%)；{_esc(stale_profile_text)}。数量扩散类行业至少要求最新 final signal 股票数 >= {MIN_EXPANDING_SIGNAL_COUNT}。</p>
    <p class="small">输出同时包含 CSV 明细：`profile_industry_daily_trends.csv`、`profile_industry_latest_dashboard.csv`、`recent_new_profile_industry_stocks.csv`、`profile_industry_stock_flows.csv`。</p>
  </section>
</main>
</body>
</html>
"""
    html_path.write_text(document, encoding="utf-8")
    return html_path


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    signals, factors, profile_map = _load_inputs()
    windows = _window_dates(signals)
    fs_profile = _signal_profile_frame(signals, profile_map)

    daily = _daily_trends(fs_profile, signals, windows)
    rps_trends = _rps_industry_trends(factors, profile_map, windows)
    flow = _stock_flow(fs_profile, windows)
    cold_start = _recent_cold_start(fs_profile, windows)
    dashboard = _latest_dashboard(
        daily, rps_trends, fs_profile, flow, cold_start, windows
    )

    daily.to_csv(OUTPUT_DIR / "profile_industry_daily_trends.csv", index=False, encoding="utf-8-sig")
    dashboard.to_csv(OUTPUT_DIR / "profile_industry_latest_dashboard.csv", index=False, encoding="utf-8-sig")
    cold_start.to_csv(OUTPUT_DIR / "recent_new_profile_industry_stocks.csv", index=False, encoding="utf-8-sig")
    flow.to_csv(OUTPUT_DIR / "profile_industry_stock_flows.csv", index=False, encoding="utf-8-sig")
    report_path = _write_report(dashboard, daily, flow, cold_start, fs_profile, windows)

    print(f"latest_date={windows.latest:%Y-%m-%d}")
    print(f"latest_final_signal_stocks={fs_profile[fs_profile['date'].eq(windows.latest)]['code'].nunique()}")
    print(f"latest_active_profile_industries={(dashboard['latest_signal_count'] > 0).sum()}")
    print(f"recent_cold_start_active_latest={cold_start['active_on_latest_date'].sum() if not cold_start.empty else 0}")
    print(f"output_dir={OUTPUT_DIR}")
    print(f"report={report_path}")
    print(f"html_report={OUTPUT_DIR / f'final_signal_profile_industry_report_{windows.latest:%Y-%m-%d}.html'}")


if __name__ == "__main__":
    main()
