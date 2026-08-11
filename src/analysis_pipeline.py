from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .financial_reader import latest_share_capital
from .tdx_paths import ANALYSIS_DIR, DAILY_QFQ_DIR, METADATA_DIR, ensure_data_dirs


@dataclass(frozen=True)
class AnalysisConfig:
    store_days: int = 460
    lookback_days: int = 760


FACTORS_PATH = ANALYSIS_DIR / "stock_daily_factors.parquet"
SIGNALS_PATH = ANALYSIS_DIR / "stock_daily_signals.parquet"
LATEST_FACTORS_PATH = ANALYSIS_DIR / "latest_factors.parquet"
LATEST_SIGNALS_PATH = ANALYSIS_DIR / "latest_signals.parquet"
SUMMARY_PATH = ANALYSIS_DIR / "analysis_build_summary.parquet"
DAILY_QFQ_STATE_PATH = METADATA_DIR / "daily_qfq_state.parquet"


def _read_stock_tail(path: Path, lookback_days: int) -> pd.DataFrame:
    cols = [
        "code",
        "market",
        "date",
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "raw_close",
        "amount",
        "volume",
    ]
    df = pd.read_parquet(path, columns=cols)
    if df.empty:
        return df
    return df.sort_values("date").tail(lookback_days)


def load_recent_stock_daily(lookback_days: int) -> pd.DataFrame:
    frames = []
    for path in sorted(DAILY_QFQ_DIR.glob("*.parquet")):
        try:
            df = _read_stock_tail(path, lookback_days)
        except Exception:  # noqa: BLE001
            continue
        if not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"])
    return out.sort_values(["code", "date"]).reset_index(drop=True)


def _rps_from_return(df: pd.DataFrame, ret_col: str) -> pd.Series:
    rank = df.groupby("date")[ret_col].rank(method="first", ascending=True)
    count = df.groupby("date")[ret_col].transform("count")
    rps = 1.0 + (rank - 1.0) * 99.0 / (count - 1.0)
    rps = rps.where(count > 1)
    return rps.round(2)


def _bars_since_rolling_high(values: np.ndarray, window: int) -> np.ndarray:
    result = np.full(len(values), np.nan)
    for idx in range(len(values)):
        start = max(0, idx - window + 1)
        segment = values[start : idx + 1]
        if segment.size == 0 or np.all(np.isnan(segment)):
            continue
        high_pos = int(np.nanargmax(segment))
        result[idx] = idx - (start + high_pos)
    return result


def _drawdown_since_rolling_high(high: np.ndarray, low: np.ndarray, window: int) -> np.ndarray:
    result = np.full(len(high), np.nan)
    for idx in range(len(high)):
        start = max(0, idx - window + 1)
        high_segment = high[start : idx + 1]
        if high_segment.size == 0 or np.all(np.isnan(high_segment)):
            continue
        high_idx = start + int(np.nanargmax(high_segment))
        high_price = high[high_idx]
        low_after_high = np.nanmin(low[high_idx : idx + 1])
        if high_price and not np.isnan(high_price):
            result[idx] = (high_price - low_after_high) / high_price
    return result


def _dynamic_count_since_high(mask: np.ndarray, bars_since_high: np.ndarray) -> np.ndarray:
    result = np.zeros(len(mask), dtype=float)
    mask = np.nan_to_num(mask.astype(float), nan=0.0).astype(bool)
    for idx, bars in enumerate(bars_since_high):
        if np.isnan(bars):
            result[idx] = np.nan
            continue
        start = max(0, idx - int(bars))
        result[idx] = int(mask[start : idx + 1].sum())
    return result


def _add_group_factors(stock: pd.DataFrame) -> pd.DataFrame:
    stock = stock.sort_values("date").copy()
    close = stock["qfq_close"]
    high = stock["qfq_high"]
    low = stock["qfq_low"]
    prev_close = close.shift(1)

    # Keep eligibility and breadth events on the full pre-trim history.  The
    # strict event definition compares today's close with the *previous* N
    # closes, so an unchanged repeat at the old high/low is not counted again.
    stock["history_days"] = np.arange(1, len(stock) + 1, dtype=np.int32)

    for days in [20, 30, 50, 120, 250]:
        stock[f"ret_{days}"] = close / close.shift(days) - 1.0

    stock["h250"] = high.rolling(250, min_periods=1).max()
    stock["hc250"] = close.rolling(250, min_periods=1).max()
    stock["ma20"] = close.rolling(20, min_periods=1).mean()
    stock["ma50"] = close.rolling(50, min_periods=1).mean()
    stock["ma200"] = close.rolling(200, min_periods=1).mean()
    stock["ma250"] = close.rolling(250, min_periods=1).mean()
    for days in (20, 250):
        prior_high = close.shift(1).rolling(days, min_periods=days).max()
        prior_low = close.shift(1).rolling(days, min_periods=days).min()
        stock[f"new_high_{days}"] = (close > prior_high).fillna(False)
        stock[f"new_low_{days}"] = (close < prior_low).fillna(False)

    high_arr = high.to_numpy(dtype=float)
    low_arr = low.to_numpy(dtype=float)
    stock["hhv_high_120_bars"] = _bars_since_rolling_high(high_arr, 120)
    stock["hhv_high_20_bars"] = _bars_since_rolling_high(high_arr, 20)
    stock["dd_120"] = _drawdown_since_rolling_high(high_arr, low_arr, 120)
    stock["dd_20"] = _drawdown_since_rolling_high(high_arr, low_arr, 20)

    trp = pd.concat([(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    stock["trp"] = trp / prev_close * 100.0
    stock["adr5"] = stock["trp"].rolling(5, min_periods=1).mean()
    stock["adr10"] = stock["trp"].rolling(10, min_periods=1).mean()
    stock["adr20"] = stock["trp"].rolling(20, min_periods=1).mean()
    return stock


def build_factors(config: AnalysisConfig = AnalysisConfig()) -> pd.DataFrame:
    ensure_data_dirs()
    daily = load_recent_stock_daily(config.lookback_days)
    if daily.empty:
        raise RuntimeError("No qfq daily data found. Run scripts/init_build.py first.")

    universe_path = METADATA_DIR / "stock_universe.parquet"
    if universe_path.exists():
        names = pd.read_parquet(universe_path)[["code", "name"]].drop_duplicates("code")
        daily = daily.merge(names, on="code", how="left")
    else:
        daily["name"] = pd.NA

    capital = latest_share_capital()
    daily = daily.merge(capital[["code", "report_date", "float_shares", "capital_hands"]], on="code", how="left")
    daily["turnover_rate"] = daily["volume"] / daily["capital_hands"] * 100.0

    factor_frames = []
    for code, stock in daily.groupby("code", sort=False):
        stock_factors = _add_group_factors(stock)
        if "code" not in stock_factors.columns:
            stock_factors.insert(0, "code", code)
        factor_frames.append(stock_factors)
    factors = pd.concat(factor_frames, ignore_index=True)
    for days in [20, 30, 50, 120, 250]:
        factors[f"rps_{days}"] = _rps_from_return(factors, f"ret_{days}")

    factors = factors.sort_values(["code", "date"]).reset_index(drop=True)
    factors["turnover_ma10"] = factors.groupby("code")["turnover_rate"].transform(
        lambda s: s.rolling(10, min_periods=1).mean()
    )
    factors["cap_rt"] = pd.Series(
        np.where(factors["turnover_rate"].isna(), pd.NA, factors["turnover_rate"] < 15.0),
        dtype="boolean",
    )
    factors["low_hsl"] = pd.Series(
        np.where(factors["turnover_ma10"].isna(), pd.NA, factors["turnover_ma10"] < 15.0),
        dtype="boolean",
    )

    keep_dates = sorted(factors["date"].dropna().unique())[-config.store_days :]
    factors = factors[factors["date"].isin(keep_dates)].copy()

    numeric_round = [
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "raw_close",
        "ret_20",
        "ret_30",
        "ret_50",
        "ret_120",
        "ret_250",
        "h250",
        "hc250",
        "ma20",
        "ma50",
        "ma200",
        "ma250",
        "turnover_rate",
        "turnover_ma10",
        "dd_120",
        "dd_20",
        "trp",
        "adr5",
        "adr10",
        "adr20",
    ]
    for col in numeric_round:
        if col in factors.columns:
            factors[col] = factors[col].round(4)

    ordered_cols = [
        "code",
        "market",
        "name",
        "date",
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "raw_close",
        "amount",
        "volume",
        "ret_20",
        "ret_30",
        "ret_50",
        "ret_120",
        "ret_250",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "h250",
        "hc250",
        "ma20",
        "ma50",
        "ma200",
        "ma250",
        "history_days",
        "new_high_20",
        "new_low_20",
        "new_high_250",
        "new_low_250",
        "float_shares",
        "capital_hands",
        "turnover_rate",
        "turnover_ma10",
        "cap_rt",
        "low_hsl",
        "hhv_high_120_bars",
        "hhv_high_20_bars",
        "dd_120",
        "dd_20",
        "trp",
        "adr5",
        "adr10",
        "adr20",
        "report_date",
    ]
    return factors[[col for col in ordered_cols if col in factors.columns]].reset_index(drop=True)


def _add_signal_group(stock: pd.DataFrame) -> pd.DataFrame:
    stock = stock.sort_values("date").copy()
    close = stock["qfq_close"]
    high = stock["qfq_high"]
    low = stock["qfq_low"]
    h250_prev = stock["h250"].shift(1)

    cap_rt_only = stock["cap_rt"].fillna(False)
    turnover_filter = cap_rt_only | stock["low_hsl"].fillna(False)
    stock["turnover_filter_pass"] = turnover_filter

    count_dd120_gt_50 = _dynamic_count_since_high((stock["dd_120"] > 0.5).to_numpy(), stock["hhv_high_120_bars"].to_numpy())
    count_dd120_gt_35 = _dynamic_count_since_high((stock["dd_120"] > 0.35).to_numpy(), stock["hhv_high_120_bars"].to_numpy())
    count_dd120_gt_30 = _dynamic_count_since_high((stock["dd_120"] > 0.30).to_numpy(), stock["hhv_high_120_bars"].to_numpy())
    count_dd20_gt_25 = _dynamic_count_since_high((stock["dd_20"] > 0.25).to_numpy(), stock["hhv_high_20_bars"].to_numpy())

    stock["mrgc01"] = (stock["dd_120"] <= 0.5) & (count_dd120_gt_50 == 0) & (close / stock["hc250"] > 0.70)
    stock["mrgc_hc"] = (stock["dd_120"] <= 0.35) & (count_dd120_gt_35 == 0) & (close / stock["hc250"] > 0.80)
    stock["mrgc03"] = (stock["dd_120"] <= 0.30) & (count_dd120_gt_30 == 0) & (close / stock["hc250"] > 0.92)

    close_new_high_5 = (close >= stock["hc250"]).rolling(5, min_periods=1).sum() >= 1
    stock["xg1"] = close_new_high_5 & (
        (stock["rps_120"] > 95.99) | ((stock["rps_120"] > 94.99) & (stock["rps_50"] > 94.99))
    )
    stock["xg2"] = (close / stock["h250"] >= 0.85) & ((stock["rps_120"] > 96.99) | (stock["rps_250"] > 96.99))
    stock["xg3"] = (close / stock["h250"] >= 0.70) & ((stock["rps_120"] > 97.99) | (stock["rps_250"] > 97.99))
    stock["xg4"] = stock["mrgc_hc"] & (
        (stock["rps_120"] > 94.99)
        | (stock["rps_250"] > 94.99)
        | ((stock["rps_120"] + stock["rps_250"]) > 183.0)
        | ((stock["rps_120"] + stock["rps_250"] + stock["rps_50"]) > 275.0)
    )
    stock["xg5"] = stock["mrgc03"] & ((stock["rps_120"] > 92.99) | (stock["rps_250"] > 92.99))
    stock["xg6"] = (
        stock["mrgc03"]
        & ((stock["rps_120"] + stock["rps_250"]) > 177.0)
        & ((stock["rps_120"] - stock["rps_250"]).abs() > 5.0)
        & (stock["hhv_high_120_bars"] > 40)
    )
    stock["mrgc_final"] = turnover_filter & stock["mrgc01"] & (
        stock["xg1"] | stock["xg2"] | stock["xg3"] | stock["xg4"] | stock["xg5"] | stock["xg6"]
    )

    stock["sx_rps"] = (
        ((stock["rps_120"] + stock["rps_250"]) > 186.0)
        | (((stock["rps_50"] + stock["rps_250"]) > 186.0) & (stock["rps_120"] > 80.0))
        | (((stock["rps_120"] + stock["rps_50"]) > 186.0) & (stock["rps_250"] > 80.0))
    )
    above_ma250_30 = (close > stock["ma250"]).rolling(30, min_periods=1).sum() >= 25
    above_ma200_30 = (close > stock["ma200"]).rolling(30, min_periods=1).sum() >= 25
    stock["sx_trd"] = (close > stock["ma20"]) & above_ma250_30 & above_ma200_30
    stock["sx_shape"] = (stock["dd_20"] <= 0.25) & (count_dd20_gt_25 == 0) & (close / stock["hc250"] > 0.80)
    stock["sxhcg_final"] = stock["sx_rps"] & stock["sx_trd"] & stock["sx_shape"] & turnover_filter & stock["mrgc_hc"]

    stock["recent_rps_ok"] = (stock["rps_50"] >= 91.0) & (
        (stock["rps_30"] > 96.0) | (stock["rps_20"] > 96.0)
    )
    stock["new_high"] = high > h250_prev
    stock["nh_day"] = stock["new_high"] & stock["recent_rps_ok"]
    stock["nh_exist_10"] = stock["nh_day"].rolling(10, min_periods=1).sum() >= 1
    stock["near_h250_89"] = close >= stock["h250"] * 0.89
    recent_new_high_4 = stock["new_high"].rolling(4, min_periods=1).sum() >= 1
    stock["recent_alt_breakout"] = (
        (stock["rps_50"] >= 85.0)
        & ((stock["rps_30"] > 93.0) | (stock["rps_20"] > 95.0))
        & recent_new_high_4
    )
    stock["adr_filter"] = stock["adr10"] >= 5.0
    stock["qsxg_final"] = (
        stock["nh_exist_10"] & stock["near_h250_89"] & stock["adr_filter"] & turnover_filter
    ) | stock["recent_alt_breakout"]

    stock["mrgc_watch_final"] = (stock["mrgc_final"] | stock["sxhcg_final"]) & cap_rt_only
    stock["final_signal"] = stock["qsxg_final"] | stock["mrgc_watch_final"]
    sources = []
    for _, row in stock.iterrows():
        parts = []
        if bool(row["qsxg_final"]):
            parts.append("QSXG")
        if bool(row["mrgc_watch_final"]):
            parts.append("MRGC")
        sources.append("|".join(parts))
    stock["signal_source"] = sources
    near_high_score = (close / stock["h250"] * 100.0).clip(upper=120.0)
    stock["signal_score"] = (
        stock["rps_50"].fillna(0) * 0.25
        + stock["rps_120"].fillna(0) * 0.25
        + stock["rps_250"].fillna(0) * 0.25
        + stock["rps_30"].fillna(0) * 0.15
        + near_high_score.fillna(0) * 0.10
    ).round(2)
    return stock


def build_signals(factors: pd.DataFrame) -> pd.DataFrame:
    signal_frames = []
    for code, stock in factors.groupby("code", sort=False):
        stock_signals = _add_signal_group(stock)
        if "code" not in stock_signals.columns:
            stock_signals.insert(0, "code", code)
        signal_frames.append(stock_signals)
    signals = pd.concat(signal_frames, ignore_index=True)
    cols = [
        "code",
        "market",
        "name",
        "date",
        "qfq_close",
        "amount",
        "volume",
        "turnover_rate",
        "turnover_ma10",
        "cap_rt",
        "low_hsl",
        "turnover_filter_pass",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "h250",
        "hc250",
        "dd_120",
        "dd_20",
        "adr5",
        "adr10",
        "adr20",
        "mrgc01",
        "mrgc_hc",
        "mrgc03",
        "xg1",
        "xg2",
        "xg3",
        "xg4",
        "xg5",
        "xg6",
        "mrgc_final",
        "sx_rps",
        "sx_trd",
        "sx_shape",
        "sxhcg_final",
        "recent_rps_ok",
        "new_high",
        "nh_day",
        "nh_exist_10",
        "near_h250_89",
        "recent_alt_breakout",
        "adr_filter",
        "qsxg_final",
        "mrgc_watch_final",
        "final_signal",
        "signal_source",
        "signal_score",
    ]
    return signals[[col for col in cols if col in signals.columns]].reset_index(drop=True)


def attach_base_stock_flags(signals: pd.DataFrame) -> pd.DataFrame:
    base_path = ANALYSIS_DIR / "base_stock_set.parquet"
    signals = signals.copy()
    signals = signals.drop(columns=["is_base_stock", "base_reason"], errors="ignore")
    if not base_path.exists():
        signals["is_base_stock"] = False
        signals["base_reason"] = ""
        signals["final_signal"] = False
        return signals

    try:
        base = pd.read_parquet(base_path, columns=["code", "base_reason"])
    except Exception:  # noqa: BLE001
        signals["is_base_stock"] = False
        signals["base_reason"] = ""
        signals["final_signal"] = False
        return signals

    base = base.drop_duplicates("code").copy()
    base["is_base_stock"] = True
    signals = signals.merge(base[["code", "is_base_stock", "base_reason"]], on="code", how="left")
    signals["is_base_stock"] = signals["is_base_stock"].fillna(False).astype(bool)
    signals["base_reason"] = signals["base_reason"].fillna("")
    signals["final_signal"] = signals["is_base_stock"] & (
        signals["qsxg_final"].fillna(False) | signals["mrgc_watch_final"].fillna(False)
    )
    return signals


def latest_source_daily_date() -> pd.Timestamp | None:
    if DAILY_QFQ_STATE_PATH.exists():
        try:
            state_dates = pd.read_parquet(DAILY_QFQ_STATE_PATH, columns=["last_date"])["last_date"]
            if not state_dates.empty:
                return pd.to_datetime(state_dates).max()
        except Exception:  # noqa: BLE001
            pass

    latest = None
    for path in DAILY_QFQ_DIR.glob("*.parquet"):
        try:
            dates = pd.read_parquet(path, columns=["date"])["date"]
        except Exception:  # noqa: BLE001
            continue
        if dates.empty:
            continue
        stock_latest = pd.to_datetime(dates).max()
        if latest is None or stock_latest > latest:
            latest = stock_latest
    return latest


def _latest_parquet_date(path: Path) -> pd.Timestamp | None:
    if not path.exists():
        return None
    try:
        dates = pd.read_parquet(path, columns=["date"])["date"]
    except Exception:  # noqa: BLE001
        return None
    if dates.empty:
        return None
    return pd.to_datetime(dates).max()


def _latest_source_daily_mtime() -> float:
    mtimes = [path.stat().st_mtime for path in DAILY_QFQ_DIR.glob("*.parquet")]
    return max(mtimes, default=0.0)


def _trim_recent_dates(df: pd.DataFrame, store_days: int) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    keep_dates = sorted(out["date"].dropna().unique())[-store_days:]
    return out[out["date"].isin(keep_dates)].sort_values(["code", "date"]).reset_index(drop=True)


def _write_analysis_outputs(
    factors: pd.DataFrame,
    signals: pd.DataFrame,
    config: AnalysisConfig,
    refresh_mode: str,
    appended_factor_rows: int = 0,
    appended_signal_rows: int = 0,
) -> dict[str, object]:
    latest_date = pd.to_datetime(factors["date"]).max()
    latest_factors = factors[factors["date"] == latest_date].copy()
    latest_signals = signals[signals["date"] == latest_date].copy()

    factors.to_parquet(FACTORS_PATH, index=False)
    signals.to_parquet(SIGNALS_PATH, index=False)
    latest_factors.to_parquet(LATEST_FACTORS_PATH, index=False)
    latest_signals.to_parquet(LATEST_SIGNALS_PATH, index=False)

    summary = {
        "refresh_mode": refresh_mode,
        "latest_date": latest_date,
        "factor_rows": len(factors),
        "signal_rows": len(signals),
        "latest_factor_rows": len(latest_factors),
        "latest_signal_rows": len(latest_signals),
        "final_signal_count": int(latest_signals["final_signal"].fillna(False).sum()),
        "base_stock_count": int(latest_signals["is_base_stock"].fillna(False).sum()),
        "appended_factor_rows": appended_factor_rows,
        "appended_signal_rows": appended_signal_rows,
        "store_days": config.store_days,
        "lookback_days": config.lookback_days,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    pd.DataFrame([summary]).to_parquet(SUMMARY_PATH, index=False)
    return summary


def _write_summary_from_existing(config: AnalysisConfig, refresh_mode: str) -> dict[str, object]:
    factor_dates = pd.read_parquet(FACTORS_PATH, columns=["date"])["date"]
    signal_dates = pd.read_parquet(SIGNALS_PATH, columns=["date"])["date"]
    latest_factors = pd.read_parquet(LATEST_FACTORS_PATH)
    latest_signals = pd.read_parquet(LATEST_SIGNALS_PATH)
    latest_date = pd.to_datetime(factor_dates).max()
    summary = {
        "refresh_mode": refresh_mode,
        "latest_date": latest_date,
        "factor_rows": len(factor_dates),
        "signal_rows": len(signal_dates),
        "latest_factor_rows": len(latest_factors),
        "latest_signal_rows": len(latest_signals),
        "final_signal_count": int(latest_signals["final_signal"].fillna(False).sum()),
        "base_stock_count": int(latest_signals["is_base_stock"].fillna(False).sum()),
        "appended_factor_rows": 0,
        "appended_signal_rows": 0,
        "store_days": config.store_days,
        "lookback_days": config.lookback_days,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    pd.DataFrame([summary]).to_parquet(SUMMARY_PATH, index=False)
    return summary


def _build_full_analysis_dataset(config: AnalysisConfig, refresh_mode: str = "full") -> dict[str, object]:
    factors = build_factors(config)
    signals = attach_base_stock_flags(build_signals(factors))
    return _write_analysis_outputs(factors, signals, config, refresh_mode)


def _refresh_existing_base_flags(config: AnalysisConfig) -> dict[str, object]:
    base_path = ANALYSIS_DIR / "base_stock_set.parquet"
    base_mtime = base_path.stat().st_mtime if base_path.exists() else 0.0
    signals_mtime = SIGNALS_PATH.stat().st_mtime if SIGNALS_PATH.exists() else -1.0
    latest_outputs_ready = LATEST_FACTORS_PATH.exists() and LATEST_SIGNALS_PATH.exists()
    if latest_outputs_ready and base_mtime <= signals_mtime:
        return _write_summary_from_existing(config, "no_new_daily_noop")

    signals = attach_base_stock_flags(pd.read_parquet(SIGNALS_PATH))
    latest_date = pd.to_datetime(signals["date"]).max()
    latest_signals = signals[signals["date"] == latest_date].copy()
    signals.to_parquet(SIGNALS_PATH, index=False)
    latest_signals.to_parquet(LATEST_SIGNALS_PATH, index=False)
    return _write_summary_from_existing(config, "no_new_daily_base_flags")


def _build_incremental_analysis_dataset(config: AnalysisConfig) -> dict[str, object]:
    existing_latest = _latest_parquet_date(FACTORS_PATH)
    source_latest = latest_source_daily_date()

    if existing_latest is None or source_latest is None or not SIGNALS_PATH.exists():
        return _build_full_analysis_dataset(config, "full_initial")

    source_changed = _latest_source_daily_mtime() > FACTORS_PATH.stat().st_mtime
    if source_latest < existing_latest or (source_latest == existing_latest and not source_changed):
        return _refresh_existing_base_flags(config)

    existing_factors = pd.read_parquet(FACTORS_PATH)
    existing_signals = pd.read_parquet(SIGNALS_PATH)

    recalculated_factors = build_factors(config)
    new_factors = recalculated_factors[pd.to_datetime(recalculated_factors["date"]) >= existing_latest].copy()
    if new_factors.empty:
        return _refresh_existing_base_flags(config)

    new_signals = attach_base_stock_flags(build_signals(recalculated_factors))
    new_signals = new_signals[pd.to_datetime(new_signals["date"]) >= existing_latest].copy()

    factors = pd.concat(
        [existing_factors[pd.to_datetime(existing_factors["date"]) < existing_latest], new_factors],
        ignore_index=True,
    )
    signals = pd.concat(
        [existing_signals[pd.to_datetime(existing_signals["date"]) < existing_latest], new_signals],
        ignore_index=True,
    )
    factors = _trim_recent_dates(factors, config.store_days)
    signals = _trim_recent_dates(attach_base_stock_flags(signals), config.store_days)
    return _write_analysis_outputs(
        factors,
        signals,
        config,
        "incremental_replace_latest",
        appended_factor_rows=len(new_factors),
        appended_signal_rows=len(new_signals),
    )


def build_analysis_dataset(
    config: AnalysisConfig = AnalysisConfig(),
    *,
    incremental: bool = True,
    force_full: bool = False,
) -> dict[str, object]:
    ensure_data_dirs()
    if force_full or not incremental:
        return _build_full_analysis_dataset(config, "full_forced" if force_full else "full")
    return _build_incremental_analysis_dataset(config)
