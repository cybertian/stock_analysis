from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .market_indexes import MARKET_INDEX_SPECS, load_market_index_daily
from .tdx_paths import ANALYSIS_DIR, GROUPS_DIR, MARKET_DIR, ensure_data_dirs


MARKET_HEALTH_DAILY_PATH = MARKET_DIR / "market_health_daily.parquet"
LATEST_MARKET_HEALTH_PATH = MARKET_DIR / "latest_market_health.parquet"
INDEX_HEALTH_DAILY_PATH = MARKET_DIR / "index_health_daily.parquet"
MARKET_EVENTS_PATH = MARKET_DIR / "market_events.parquet"
MARKET_HEALTH_SUMMARY_PATH = MARKET_DIR / "market_health_summary.parquet"
MARKET_DIVERGENCE_DAILY_PATH = MARKET_DIR / "market_divergence_daily.parquet"

STOCK_FACTORS_PATH = ANALYSIS_DIR / "stock_daily_factors.parquet"
STOCK_SIGNALS_PATH = ANALYSIS_DIR / "stock_daily_signals.parquet"
GROUP_FACTORS_PATH = GROUPS_DIR / "group_daily_factors.parquet"

SEGMENT_NAMES = {
    "broad": "大盘与全市场",
    "growth": "成长",
    "star": "科创",
    "small_micro": "小微盘",
}


@dataclass(frozen=True)
class MarketHealthConfig:
    distribution_window: int = 25
    distribution_drop: float = -0.002
    follow_through_gain: float = 0.015
    follow_through_start_day: int = 4
    follow_through_end_day: int = 10


def _scale(value: float | int | None, low: float, high: float) -> float:
    if value is None or pd.isna(value):
        return np.nan
    if high <= low:
        raise ValueError("high must be greater than low")
    return float(np.clip((float(value) - low) / (high - low) * 100.0, 0.0, 100.0))


def add_index_health_factors(
    index_daily: pd.DataFrame,
    config: MarketHealthConfig = MarketHealthConfig(),
) -> pd.DataFrame:
    if index_daily.empty:
        return index_daily.copy()
    frames = []
    core_codes = {
        spec.code for spec in MARKET_INDEX_SPECS if spec.distribution_core
    }
    for index_code, group in index_daily.groupby("index_code", sort=False):
        group = group.sort_values("date").copy()
        close = group["close"]
        group["ret_1"] = close.pct_change()
        group["ema_10"] = close.ewm(span=10, adjust=False, min_periods=5).mean()
        group["ma_20"] = close.rolling(20, min_periods=10).mean()
        group["ma_50"] = close.rolling(50, min_periods=20).mean()
        group["high_20"] = close.rolling(20, min_periods=10).max()
        group["high_50"] = close.rolling(50, min_periods=20).max()
        group["ema_10_slope_5"] = group["ema_10"] / group["ema_10"].shift(5) - 1.0
        group["ma_20_slope_5"] = group["ma_20"] / group["ma_20"].shift(5) - 1.0
        group["drawdown_20"] = close / group["high_20"] - 1.0
        group["drawdown_50"] = close / group["high_50"] - 1.0
        group["close_location"] = np.where(
            group["high"] > group["low"],
            (group["close"] - group["low"]) / (group["high"] - group["low"]),
            0.5,
        )
        group["turnover_metric"] = group["amount"].where(
            group["amount"].notna(), group["volume"]
        )
        group["turnover_higher"] = (
            group["turnover_metric"] > group["turnover_metric"].shift(1)
        )
        group["distribution_day"] = (
            (group["ret_1"] <= config.distribution_drop) & group["turnover_higher"]
        )
        group["suspected_distribution_day"] = (
            group["ret_1"].abs().le(0.002)
            & (group["turnover_metric"] > group["turnover_metric"].shift(1) * 1.05)
            & (group["close_location"] < 0.6)
        )
        group["is_distribution_core"] = str(index_code) in core_codes

        trend_parts = pd.concat(
            [
                (close > group["ema_10"]).astype(float) * 15.0,
                (close > group["ma_20"]).astype(float) * 25.0,
                (close > group["ma_50"]).astype(float) * 25.0,
                (group["ema_10_slope_5"] > 0).astype(float) * 10.0,
                (group["ma_20_slope_5"] > 0).astype(float) * 10.0,
                group["drawdown_20"].map(
                    lambda value: _scale(value, -0.10, -0.02)
                )
                * 0.15,
            ],
            axis=1,
        )
        group["index_trend_score"] = trend_parts.sum(axis=1, min_count=4).clip(0, 100)
        frames.append(group)
    return pd.concat(frames, ignore_index=True).sort_values(
        ["index_code", "date"]
    ).reset_index(drop=True)


def _market_breadth_state(row: pd.Series) -> str:
    b20 = row.get("above_ma20_pct", np.nan)
    b50 = row.get("above_ma50_pct", np.nan)
    b200 = row.get("above_ma200_pct", np.nan)
    d5_b20 = row.get("above_ma20_pct_change_5_pp", np.nan)
    d5_b50 = row.get("above_ma50_pct_change_5_pp", np.nan)
    d10_b200 = row.get("above_ma200_pct_change_10_pp", np.nan)
    if b50 < 40 and b200 < 40 and d5_b50 <= 0:
        return "弱势收缩"
    if b50 >= 55 and b200 >= 50 and d5_b50 > 0 and d10_b200 >= 0:
        return "强势扩散"
    if b200 >= 50 and d5_b20 < 0 and d5_b50 < 0:
        return "高位收缩"
    if (
        b20 >= 50
        and d5_b20 >= 8
        and d5_b50 > 0
        and (b200 < 50 or abs(d10_b200) <= 2)
    ):
        return "趋势修复"
    return "中性分化"


def _nh_nl_states(breadth: pd.DataFrame) -> pd.Series:
    net = breadth["net_nh_nl_250_ma5"]
    delta5 = net - net.shift(5)
    nh_q80 = breadth["new_high_250_pct"].rolling(120, min_periods=60).quantile(0.8)
    nl_q80 = breadth["new_low_250_pct"].rolling(120, min_periods=60).quantile(0.8)
    states: list[str] = []
    for idx in breadth.index:
        if (
            pd.notna(nh_q80.loc[idx])
            and breadth.loc[idx, "new_high_250_pct"] > nh_q80.loc[idx]
            and breadth.loc[idx, "new_low_250_pct"] > nl_q80.loc[idx]
        ):
            states.append("剧烈分化")
        elif net.loc[idx] > 0.5 and delta5.loc[idx] >= 0.25:
            states.append("新高扩散")
        elif net.loc[idx] < -0.5 and delta5.loc[idx] <= -0.25:
            states.append("新低扩散")
        elif abs(net.loc[idx]) <= 0.5:
            states.append("多空平衡")
        else:
            states.append("结构分化")
    return pd.Series(states, index=breadth.index, dtype="string")


def build_stock_breadth(stock_factors: pd.DataFrame) -> pd.DataFrame:
    required = {
        "code",
        "market",
        "name",
        "date",
        "qfq_close",
        "amount",
        "volume",
        "ma20",
        "ma50",
        "ma200",
        "history_days",
        "new_high_20",
        "new_low_20",
        "new_high_250",
        "new_low_250",
        "rps_20",
        "rps_50",
    }
    missing = required - set(stock_factors.columns)
    if missing:
        raise ValueError(f"Stock factors missing columns: {sorted(missing)}")

    stock = stock_factors.sort_values(["code", "date"]).copy()
    stock = stock[stock["market"].astype(str).str.lower().isin(["sh", "sz"])].copy()
    names = stock["name"].fillna("").astype(str).str.upper()
    risk_name = names.str.match(r"^(?:S\*?ST|\*?ST)") | names.str.contains(
        r"退市|退$", regex=True
    )
    stock["eligible_name"] = ~risk_name
    stock["expected_base"] = (
        stock["eligible_name"]
        & stock["qfq_close"].gt(0)
        & stock["history_days"].ge(20)
    )
    stock["base_valid"] = stock["expected_base"] & stock["volume"].gt(0)
    by_code = stock.groupby("code", sort=False)
    stock["ret_1"] = by_code["qfq_close"].pct_change()
    stock["ret_5"] = by_code["qfq_close"].pct_change(5)
    stock["ret_20_breadth"] = by_code["qfq_close"].pct_change(20)

    rows = []
    for date, day in stock.groupby("date", sort=True):
        expected = day[day["expected_base"]]
        base = day[day["base_valid"]]
        valid_return = base["ret_1"].dropna()
        up = base["ret_1"] > 0
        down = base["ret_1"] < 0
        flat = base["ret_1"] == 0
        advance_decline_total = int(up.sum() + down.sum())
        up_amount = base.loc[up, "amount"].sum(min_count=1)
        down_amount = base.loc[down, "amount"].sum(min_count=1)
        amount_total = up_amount + down_amount

        denominators = {
            "b20": base[base["history_days"].ge(20)],
            "b50": base[base["history_days"].ge(50)],
            "b200": base[base["history_days"].ge(200)],
            "nh20": base[base["history_days"].ge(21)],
            "nh250": base[base["history_days"].ge(251)],
        }

        def pct_above(frame: pd.DataFrame, ma: str) -> float:
            valid = frame[frame[ma].notna()]
            return (
                float(valid["qfq_close"].gt(valid[ma]).mean() * 100.0)
                if len(valid)
                else np.nan
            )

        def event_stats(frame: pd.DataFrame, high_col: str, low_col: str) -> tuple[int, int, float, float]:
            denominator = len(frame)
            nh = int(frame[high_col].fillna(False).astype(bool).sum())
            nl = int(frame[low_col].fillna(False).astype(bool).sum())
            if not denominator:
                return nh, nl, np.nan, np.nan
            return nh, nl, nh / denominator * 100.0, nl / denominator * 100.0

        nh20, nl20, nh20_pct, nl20_pct = event_stats(
            denominators["nh20"], "new_high_20", "new_low_20"
        )
        nh250, nl250, nh250_pct, nl250_pct = event_stats(
            denominators["nh250"], "new_high_250", "new_low_250"
        )
        rows.append(
            {
                "date": pd.Timestamp(date),
                "stock_count": int(base["code"].nunique()),
                "expected_stock_count": int(expected["code"].nunique()),
                "base_coverage_pct": (
                    float(len(base) / len(expected) * 100.0) if len(expected) else np.nan
                ),
                "b20_denominator": len(denominators["b20"]),
                "b50_denominator": len(denominators["b50"]),
                "b200_denominator": len(denominators["b200"]),
                "nhnl20_denominator": len(denominators["nh20"]),
                "nhnl250_denominator": len(denominators["nh250"]),
                "up_count": int(up.sum()),
                "down_count": int(down.sum()),
                "flat_count": int(flat.sum()),
                "advance_decline_denominator": advance_decline_total,
                "net_advance_pct": (
                    float((up.sum() - down.sum()) / advance_decline_total * 100.0)
                    if advance_decline_total
                    else np.nan
                ),
                "up_share_pct": (
                    float(up.sum() / len(valid_return) * 100.0)
                    if len(valid_return)
                    else np.nan
                ),
                "up_amount_share_pct": (
                    float(up_amount / amount_total * 100.0)
                    if pd.notna(amount_total) and amount_total > 0
                    else np.nan
                ),
                "above_ma20_pct": pct_above(denominators["b20"], "ma20"),
                "above_ma50_pct": pct_above(denominators["b50"], "ma50"),
                "above_ma200_pct": pct_above(denominators["b200"], "ma200"),
                "new_high_20_count": nh20,
                "new_low_20_count": nl20,
                "new_high_20_pct": nh20_pct,
                "new_low_20_pct": nl20_pct,
                "new_high_250_count": nh250,
                "new_low_250_count": nl250,
                "new_high_250_pct": nh250_pct,
                "new_low_250_pct": nl250_pct,
                "median_ret_1_pct": float(base["ret_1"].median() * 100.0),
                "median_ret_5_pct": float(base["ret_5"].median() * 100.0),
                "median_ret_20_pct": float(
                    base["ret_20_breadth"].median() * 100.0
                ),
                "rps90_count": int(
                    ((base["rps_20"] >= 90) | (base["rps_50"] >= 90)).sum()
                ),
                "rps90_share_pct": float(
                    ((base["rps_20"] >= 90) | (base["rps_50"] >= 90)).mean()
                    * 100.0
                ),
            }
        )
    breadth = pd.DataFrame(rows)
    nh_nl_total = breadth["new_high_20_count"] + breadth["new_low_20_count"]
    breadth["new_high_ratio_pct"] = np.where(
        nh_nl_total > 0,
        breadth["new_high_20_count"] / nh_nl_total * 100.0,
        50.0,
    )
    breadth["breadth_score"] = (
        breadth["up_share_pct"].map(lambda value: _scale(value, 35, 65)) * 0.25
        + breadth["above_ma20_pct"].map(lambda value: _scale(value, 30, 70)) * 0.25
        + breadth["above_ma50_pct"].map(lambda value: _scale(value, 30, 70)) * 0.20
        + breadth["above_ma200_pct"].map(lambda value: _scale(value, 30, 70)) * 0.15
        + breadth["new_high_ratio_pct"].map(lambda value: _scale(value, 35, 65))
        * 0.15
    )
    breadth["net_nh_nl_250_pct"] = (
        breadth["new_high_250_pct"] - breadth["new_low_250_pct"]
    )
    breadth["net_nh_nl_250_ma5"] = breadth["net_nh_nl_250_pct"].rolling(
        5, min_periods=3
    ).mean()
    breadth["net_advance_ma5"] = breadth["net_advance_pct"].rolling(
        5, min_periods=3
    ).mean()
    breadth["net_nh_nl_250_change_10_pp"] = (
        breadth["net_nh_nl_250_pct"]
        - breadth["net_nh_nl_250_pct"].shift(10)
    )
    for column, days in [
        ("above_ma20_pct", 5),
        ("above_ma50_pct", 5),
        ("above_ma50_pct", 20),
        ("above_ma200_pct", 10),
        ("above_ma200_pct", 50),
    ]:
        breadth[f"{column}_change_{days}_pp"] = breadth[column] - breadth[column].shift(days)

    breadth["market_breadth_state"] = breadth.apply(_market_breadth_state, axis=1)
    breadth["nh_nl_state"] = _nh_nl_states(breadth)
    return breadth


REFERENCE_INDEX_NAMES = {"000001": "上证综指", "399106": "深证综指"}


def _signal_direction(index_return: float, breadth_change: float, horizon: str) -> int:
    if pd.isna(index_return) or pd.isna(breadth_change):
        return 0
    if horizon == "tactical":
        if index_return >= 3.0 and breadth_change <= -10.0:
            return -1
        if index_return <= -3.0 and breadth_change >= 10.0:
            return 1
    else:
        if index_return >= 5.0 and breadth_change <= -10.0:
            return -1
        if index_return <= -5.0 and breadth_change >= 10.0:
            return 1
    return 0


def _event_columns(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    event_ids: list[str | None] = []
    durations: list[int] = []
    sequence = 0
    prior_direction = 0
    duration = 0
    for row in out.itertuples(index=False):
        direction = int(row.direction)
        if direction and direction == prior_direction:
            duration += 1
        elif direction:
            sequence += 1
            duration = 1
        else:
            duration = 0
        event_ids.append(
            f"{row.index_code}-{row.horizon}-{sequence:04d}" if direction else None
        )
        durations.append(duration)
        prior_direction = direction
    out["event_id"] = event_ids
    out["event_duration_days"] = durations
    return out


def build_market_divergence(
    breadth: pd.DataFrame, index_daily: pd.DataFrame
) -> pd.DataFrame:
    """Build per-index and combined same-date divergence diagnostics."""
    refs = index_daily[index_daily["index_code"].astype(str).isin(REFERENCE_INDEX_NAMES)].copy()
    if refs.empty:
        return pd.DataFrame()
    refs["index_code"] = refs["index_code"].astype(str)
    refs = refs.sort_values(["index_code", "date"])
    refs["index_return_20_pct"] = refs.groupby("index_code")["close"].pct_change(20) * 100.0
    refs["index_return_50_pct"] = refs.groupby("index_code")["close"].pct_change(50) * 100.0
    breadth_cols = [
        "date",
        "above_ma50_pct_change_20_pp",
        "above_ma200_pct_change_50_pp",
        "net_nh_nl_250_ma5",
    ]
    merged = refs.merge(breadth[breadth_cols], on="date", how="inner")
    merged["net_change_5_pp"] = (
        merged["net_nh_nl_250_ma5"]
        - merged.groupby("index_code")["net_nh_nl_250_ma5"].shift(5)
    )
    rows: list[dict[str, object]] = []
    for row in merged.itertuples(index=False):
        for horizon, ret_col, breadth_col in [
            ("tactical", "index_return_20_pct", "above_ma50_pct_change_20_pp"),
            ("structural", "index_return_50_pct", "above_ma200_pct_change_50_pp"),
        ]:
            index_return = float(getattr(row, ret_col))
            breadth_change = float(getattr(row, breadth_col))
            direction = _signal_direction(index_return, breadth_change, horizon)
            confirmation = (
                "新高/新低确认"
                if (direction < 0 and row.net_change_5_pp <= -0.5)
                or (direction > 0 and row.net_change_5_pp >= 0.5)
                else "未确认"
            )
            rows.append(
                {
                    "date": row.date,
                    "index_code": row.index_code,
                    "index_name": REFERENCE_INDEX_NAMES[row.index_code],
                    "horizon": horizon,
                    "market_scope": "上海" if row.index_code == "000001" else "深圳",
                    "index_return_pct": index_return,
                    "breadth_change_pp": breadth_change,
                    "net_change_5_pp": row.net_change_5_pp,
                    "direction": direction,
                    "direction_label": {1: "看多背离", -1: "看空背离", 0: "无背离"}[direction],
                    "breadth_confirmation": confirmation,
                    "matrix_value": direction * (2 if confirmation == "新高/新低确认" else 1),
                    "source": row.source,
                }
            )
    result = pd.DataFrame(rows).sort_values(["index_code", "horizon", "date"])
    result = pd.concat(
        [_event_columns(group) for _, group in result.groupby(["index_code", "horizon"])],
        ignore_index=True,
    )

    combined_rows: list[dict[str, object]] = []
    for (date, horizon), group in result.groupby(["date", "horizon"], sort=True):
        directions = set(group.loc[group["direction"].ne(0), "direction"].astype(int))
        if len(directions) == 1:
            direction = directions.pop()
            label = {1: "看多背离", -1: "看空背离"}[direction]
        elif len(directions) > 1:
            direction = 0
            label = "多空混合"
        else:
            direction = 0
            label = "无背离"
        confirmed = group.loc[group["direction"].ne(0), "breadth_confirmation"].eq(
            "新高/新低确认"
        ).any()
        combined_rows.append(
            {
                "date": date,
                "index_code": "ALL",
                "index_name": "沪深综合",
                "horizon": horizon,
                "market_scope": "全市场" if len(group) == 2 else group["market_scope"].iloc[0],
                "index_return_pct": group["index_return_pct"].median(),
                "breadth_change_pp": group["breadth_change_pp"].median(),
                "net_change_5_pp": group["net_change_5_pp"].median(),
                "direction": direction,
                "direction_label": label,
                "breadth_confirmation": "新高/新低确认" if confirmed else "未确认",
                "matrix_value": direction * (2 if confirmed else 1),
                "source": ",".join(sorted(group["source"].dropna().astype(str).unique())),
            }
        )
    combined = pd.DataFrame(combined_rows).sort_values(["horizon", "date"])
    combined = pd.concat(
        [_event_columns(group) for _, group in combined.groupby("horizon")],
        ignore_index=True,
    )
    return pd.concat([result, combined], ignore_index=True).sort_values(
        ["date", "index_code", "horizon"]
    ).reset_index(drop=True)


def build_leadership(
    group_factors: pd.DataFrame,
    stock_breadth: pd.DataFrame,
    stock_signals: pd.DataFrame,
) -> pd.DataFrame:
    sector = group_factors[
        group_factors["group_type"].isin(["industry", "concept"])
    ].copy()
    sector = sector.sort_values(["group_code", "date"])
    sector["day_return"] = sector.groupby("group_code")["close"].pct_change()
    sector["momentum_score"] = (
        sector["rps_5"] * 0.30
        + sector["rps_10"] * 0.30
        + sector["rps_20"] * 0.25
        + sector["rps_50"] * 0.15
    )
    sector["strong"] = (
        (sector["momentum_score"] >= 65) & (sector["rps_5"] >= 55)
    )
    sector["improving"] = (
        sector["momentum_score"]
        > sector.groupby("group_code")["momentum_score"].shift(5)
    )
    sector_daily = (
        sector.groupby("date")
        .agg(
            sector_count=("group_code", "nunique"),
            strong_sector_count=("strong", "sum"),
            improving_sector_count=("improving", "sum"),
            sector_up_share_pct=("day_return", lambda values: (values > 0).mean() * 100),
            median_sector_momentum=("momentum_score", "median"),
        )
        .reset_index()
    )
    sector_daily["strong_sector_share_pct"] = (
        sector_daily["strong_sector_count"] / sector_daily["sector_count"] * 100.0
    )
    sector_daily["improving_sector_share_pct"] = (
        sector_daily["improving_sector_count"] / sector_daily["sector_count"] * 100.0
    )

    signals = stock_signals.copy()
    signals["final_signal"] = signals["final_signal"].fillna(False)
    signal_daily = (
        signals.groupby("date")["final_signal"]
        .sum()
        .rename("final_signal_count")
        .reset_index()
    )
    leadership = stock_breadth[
        ["date", "rps90_count", "rps90_share_pct"]
    ].merge(sector_daily, on="date", how="left")
    leadership = leadership.merge(signal_daily, on="date", how="left")
    leadership["final_signal_count"] = leadership["final_signal_count"].fillna(0)
    component_scores = pd.DataFrame(
        {
            "strong": leadership["strong_sector_share_pct"].map(
                lambda value: _scale(value, 10, 35)
            ),
            "improving": leadership["improving_sector_share_pct"].map(
                lambda value: _scale(value, 35, 65)
            ),
            "rps90": leadership["rps90_share_pct"].map(
                lambda value: _scale(value, 8, 18)
            ),
            "signals": leadership["final_signal_count"].map(
                lambda value: _scale(value, 10, 100)
            ),
        },
        index=leadership.index,
    )
    weights = pd.Series(
        {"strong": 0.35, "improving": 0.20, "rps90": 0.25, "signals": 0.20}
    )
    available_weight = component_scores.notna().mul(weights, axis=1).sum(axis=1)
    leadership["leadership_score"] = (
        component_scores.mul(weights, axis=1).sum(axis=1, min_count=1)
        / available_weight.replace(0, np.nan)
    )
    return leadership


def _segment_trend(index_factors: pd.DataFrame) -> pd.DataFrame:
    segment = (
        index_factors.groupby(["date", "segment"])["index_trend_score"]
        .median()
        .unstack("segment")
    )
    segment = segment.rename(
        columns={key: f"trend_{key}" for key in SEGMENT_NAMES}
    ).reset_index()
    trend_columns = [column for column in segment.columns if column.startswith("trend_")]
    segment["trend_score"] = segment[trend_columns].mean(axis=1)
    return segment


def build_distribution_pressure(
    index_factors: pd.DataFrame,
    config: MarketHealthConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    core = index_factors[index_factors["is_distribution_core"]].copy()
    event_daily = (
        core.groupby("date")
        .agg(
            distribution_day=("distribution_day", "max"),
            suspected_distribution_day=("suspected_distribution_day", "max"),
            distribution_index_count=("distribution_day", "sum"),
            suspected_index_count=("suspected_distribution_day", "sum"),
        )
        .reset_index()
        .sort_values("date")
    )
    event_daily["distribution_day"] = event_daily["distribution_day"].astype(bool)
    event_daily["suspected_distribution_day"] = event_daily[
        "suspected_distribution_day"
    ].astype(bool)

    weighted_counts = []
    raw_counts = []
    suspected_counts = []
    for idx in range(len(event_daily)):
        window = event_daily.iloc[
            max(0, idx - config.distribution_window + 1) : idx + 1
        ].copy()
        ages = np.arange(len(window) - 1, -1, -1)
        weights = np.where(ages <= 9, 1.0, np.where(ages <= 19, 0.7, 0.4))
        weighted_counts.append(
            float((window["distribution_day"].astype(float).to_numpy() * weights).sum())
        )
        raw_counts.append(int(window["distribution_day"].sum()))
        suspected_counts.append(int(window["suspected_distribution_day"].sum()))
    event_daily["distribution_count_25"] = raw_counts
    event_daily["distribution_weighted_25"] = weighted_counts
    event_daily["suspected_distribution_count_25"] = suspected_counts
    event_daily["distribution_score"] = (
        100.0
        - event_daily["distribution_weighted_25"] * 15.0
        - event_daily["suspected_distribution_count_25"] * 3.0
    ).clip(0, 100)
    return event_daily, event_daily[
        [
            "date",
            "distribution_day",
            "suspected_distribution_day",
            "distribution_index_count",
            "suspected_index_count",
        ]
    ].copy()


def _health_label(score: float) -> str:
    if score >= 75:
        return "健康"
    if score >= 60:
        return "偏健康"
    if score >= 45:
        return "震荡分化"
    if score >= 30:
        return "偏弱"
    return "风险"


def apply_market_state_machine(
    health: pd.DataFrame,
    index_factors: pd.DataFrame,
    config: MarketHealthConfig,
) -> pd.DataFrame:
    out = health.sort_values("date").copy()
    core = index_factors[index_factors["is_distribution_core"]].copy()
    core_daily = (
        core.groupby("date")
        .agg(
            core_ret_max=("ret_1", "max"),
            core_ftd_count=(
                "ret_1",
                lambda values: int((values >= config.follow_through_gain).sum()),
            ),
            core_up_volume_count=(
                "turnover_higher",
                lambda values: int(pd.Series(values).fillna(False).sum()),
            ),
            core_close_location_max=("close_location", "max"),
            core_drawdown20_median=("drawdown_20", "median"),
        )
        .reset_index()
    )
    out = out.merge(core_daily, on="date", how="left")

    states = []
    rally_days = []
    follow_through = []
    strong_follow_through = []
    state = "市场调整"
    attempt_day = 0
    correction_low = np.inf
    synthetic_level = 100.0
    prior_above_ma20 = np.nan

    for row in out.itertuples(index=False):
        median_return = (
            float(row.median_ret_1_pct) / 100.0
            if pd.notna(row.median_ret_1_pct)
            else 0.0
        )
        synthetic_level *= 1.0 + median_return
        correction = (
            (pd.notna(row.trend_score) and row.trend_score < 42)
            or (
                pd.notna(row.core_drawdown20_median)
                and row.core_drawdown20_median <= -0.07
            )
        )
        breadth_improving = (
            pd.isna(prior_above_ma20)
            or row.above_ma20_pct >= prior_above_ma20
        )
        is_ftd = False
        is_strong_ftd = False

        if correction:
            state = "市场调整"
            if synthetic_level <= correction_low:
                correction_low = synthetic_level
                attempt_day = 0
            elif median_return > 0 and attempt_day == 0:
                state = "反弹尝试"
                attempt_day = 1
        elif state == "市场调整" and median_return > 0:
            state = "反弹尝试"
            correction_low = min(correction_low, synthetic_level / (1.0 + median_return))
            attempt_day = 1
        elif state == "反弹尝试":
            attempt_day += 1
            if synthetic_level < correction_low:
                state = "市场调整"
                correction_low = synthetic_level
                attempt_day = 0
            elif (
                config.follow_through_start_day
                <= attempt_day
                <= config.follow_through_end_day
                and row.core_ret_max >= config.follow_through_gain
                and row.core_up_volume_count >= 1
                and row.core_close_location_max >= 0.6
                and row.up_share_pct >= 55
                and breadth_improving
            ):
                is_ftd = True
                is_strong_ftd = row.core_ftd_count >= 2
                state = "确认上涨"
                attempt_day = 0
        elif state in {"确认上涨", "上涨承压"}:
            if correction:
                state = "市场调整"
                correction_low = synthetic_level
                attempt_day = 0
            elif (
                row.distribution_weighted_25 >= 4
                or (pd.notna(row.trend_score) and row.trend_score < 55)
            ):
                state = "上涨承压"
            elif (
                state == "上涨承压"
                and row.distribution_weighted_25 < 3
                and row.trend_score >= 65
            ):
                state = "确认上涨"

        states.append(state)
        rally_days.append(attempt_day)
        follow_through.append(is_ftd)
        strong_follow_through.append(is_strong_ftd)
        prior_above_ma20 = row.above_ma20_pct

    out["market_state"] = states
    out["rally_attempt_day"] = rally_days
    out["follow_through_day"] = follow_through
    out["strong_follow_through_day"] = strong_follow_through
    return out


def build_market_health_dataset(
    config: MarketHealthConfig = MarketHealthConfig(),
    *,
    index_daily: pd.DataFrame | None = None,
    stock_factors: pd.DataFrame | None = None,
    stock_signals: pd.DataFrame | None = None,
    group_factors: pd.DataFrame | None = None,
    write_outputs: bool = True,
) -> dict[str, object]:
    ensure_data_dirs()
    index_daily = (
        load_market_index_daily() if index_daily is None else index_daily.copy()
    )
    if index_daily.empty:
        raise RuntimeError("No market index data. Run scripts/refresh_market_indexes.py.")
    stock_factors = (
        pd.read_parquet(STOCK_FACTORS_PATH)
        if stock_factors is None
        else stock_factors.copy()
    )
    stock_signals = (
        pd.read_parquet(STOCK_SIGNALS_PATH)
        if stock_signals is None
        else stock_signals.copy()
    )
    group_factors = (
        pd.read_parquet(GROUP_FACTORS_PATH)
        if group_factors is None
        else group_factors.copy()
    )
    for frame in [index_daily, stock_factors, stock_signals, group_factors]:
        frame["date"] = pd.to_datetime(frame["date"])

    index_factors = add_index_health_factors(index_daily, config)
    breadth = build_stock_breadth(stock_factors)
    divergence = build_market_divergence(breadth, index_daily)
    leadership = build_leadership(group_factors, breadth, stock_signals)
    segment = _segment_trend(index_factors)
    distribution, events = build_distribution_pressure(index_factors, config)

    health = breadth.merge(segment, on="date", how="left")
    health = health.merge(distribution, on="date", how="left")
    leadership_columns = [
        column
        for column in leadership.columns
        if column not in {"rps90_count", "rps90_share_pct"}
    ]
    health = health.merge(leadership[leadership_columns], on="date", how="left")
    if not divergence.empty:
        combined_divergence = divergence[divergence["index_code"].eq("ALL")][
            [
                "date",
                "horizon",
                "direction_label",
                "breadth_confirmation",
                "event_duration_days",
            ]
        ].copy()
        for horizon in ("tactical", "structural"):
            subset = combined_divergence[combined_divergence["horizon"].eq(horizon)].drop(
                columns="horizon"
            )
            subset = subset.rename(
                columns={
                    column: f"{horizon}_{column}"
                    for column in subset.columns
                    if column != "date"
                }
            )
            health = health.merge(subset, on="date", how="left")
    health_components = health[
        ["trend_score", "breadth_score", "distribution_score", "leadership_score"]
    ].copy()
    health_weights = pd.Series(
        {
            "trend_score": 0.30,
            "breadth_score": 0.30,
            "distribution_score": 0.20,
            "leadership_score": 0.20,
        }
    )
    health_available_weight = (
        health_components.notna().mul(health_weights, axis=1).sum(axis=1)
    )
    health["overall_health_score"] = (
        health_components.mul(health_weights, axis=1).sum(axis=1, min_count=1)
        / health_available_weight.replace(0, np.nan)
    )
    health["health_label"] = health["overall_health_score"].map(_health_label)
    health = apply_market_state_machine(health, index_factors, config)
    health = health.sort_values("date").reset_index(drop=True)

    latest_date = health["date"].max()
    latest = health[health["date"] == latest_date].copy()
    available_codes = set(
        index_factors.loc[index_factors["date"] == latest_date, "index_code"].astype(str)
    )
    configured_codes = {spec.code for spec in MARKET_INDEX_SPECS}
    summary = {
        "latest_date": latest_date,
        "health_rows": len(health),
        "index_factor_rows": len(index_factors),
        "available_index_count": len(available_codes),
        "configured_index_count": len(configured_codes),
        "missing_indexes": ",".join(sorted(configured_codes - available_codes)),
        "overall_health_score": (
            float(latest["overall_health_score"].iloc[0]) if not latest.empty else np.nan
        ),
        "health_label": latest["health_label"].iloc[0] if not latest.empty else None,
        "market_state": latest["market_state"].iloc[0] if not latest.empty else None,
        "market_breadth_state": (
            latest["market_breadth_state"].iloc[0] if not latest.empty else None
        ),
        "nh_nl_state": latest["nh_nl_state"].iloc[0] if not latest.empty else None,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }

    if write_outputs:
        health.to_parquet(MARKET_HEALTH_DAILY_PATH, index=False)
        latest.to_parquet(LATEST_MARKET_HEALTH_PATH, index=False)
        index_factors.to_parquet(INDEX_HEALTH_DAILY_PATH, index=False)
        events.to_parquet(MARKET_EVENTS_PATH, index=False)
        divergence.to_parquet(MARKET_DIVERGENCE_DAILY_PATH, index=False)
        pd.DataFrame([summary]).to_parquet(MARKET_HEALTH_SUMMARY_PATH, index=False)

    return {
        "summary": summary,
        "health": health,
        "latest": latest,
        "index_factors": index_factors,
        "events": events,
        "divergence": divergence,
    }
