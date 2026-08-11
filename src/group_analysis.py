from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from .analysis_pipeline import _rps_from_return
from .tdx_paths import GROUP_DAILY_DIR, GROUPS_DIR, ensure_data_dirs


GROUP_ANALYSIS_PATH = GROUPS_DIR / "group_daily_factors.parquet"
GROUP_ANALYSIS_LATEST_PATH = GROUPS_DIR / "latest_group_factors.parquet"
GROUP_ANALYSIS_SUMMARY_PATH = GROUPS_DIR / "group_analysis_summary.parquet"
RPS_WINDOWS = [5, 10, 15, 20, 50]


@dataclass(frozen=True)
class GroupAnalysisConfig:
    store_days: int = 30
    lookback_days: int = 80


def _read_group_tail(path: Path, lookback_days: int) -> pd.DataFrame:
    cols = [
        "group_code",
        "market",
        "group_type",
        "group_name",
        "date",
        "open",
        "high",
        "low",
        "close",
        "amount",
        "volume",
    ]
    df = pd.read_parquet(path, columns=cols)
    if df.empty:
        return df
    return df.sort_values("date").tail(lookback_days)


def load_recent_group_daily(lookback_days: int) -> pd.DataFrame:
    frames = []
    universe_path = GROUPS_DIR / "group_universe.parquet"
    current_codes = None
    if universe_path.exists():
        current_codes = set(
            pd.read_parquet(universe_path, columns=["group_code"])["group_code"].astype(str)
        )
    for path in sorted(GROUP_DAILY_DIR.glob("*.parquet")):
        if current_codes is not None and path.stem not in current_codes:
            continue
        try:
            df = _read_group_tail(path, lookback_days)
        except Exception:  # noqa: BLE001
            continue
        if not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"])
    return out.sort_values(["group_code", "date"]).reset_index(drop=True)


def build_group_factors(config: GroupAnalysisConfig = GroupAnalysisConfig()) -> pd.DataFrame:
    ensure_data_dirs()
    daily = load_recent_group_daily(config.lookback_days)
    if daily.empty:
        raise RuntimeError("No group daily data found. Run scripts/init_groups.py first.")

    frames = []
    for group_code, group in daily.groupby("group_code", sort=False):
        group = group.sort_values("date").copy()
        close = group["close"]
        for days in RPS_WINDOWS:
            group[f"ret_{days}"] = close / close.shift(days) - 1.0
        if "group_code" not in group.columns:
            group.insert(0, "group_code", group_code)
        frames.append(group)

    factors = pd.concat(frames, ignore_index=True)
    for days in RPS_WINDOWS:
        factors[f"rps_{days}"] = _rps_from_return(factors, f"ret_{days}")

    factors = factors.sort_values(["group_code", "date"]).reset_index(drop=True)
    keep_dates = sorted(factors["date"].dropna().unique())[-config.store_days :]
    factors = factors[factors["date"].isin(keep_dates)].copy()

    round_cols = ["open", "high", "low", "close", "amount", "volume"] + [f"ret_{days}" for days in RPS_WINDOWS]
    for col in round_cols:
        if col in factors.columns:
            factors[col] = factors[col].round(4)

    cols = [
        "group_code",
        "market",
        "group_type",
        "group_name",
        "date",
        "open",
        "high",
        "low",
        "close",
        "amount",
        "volume",
    ]
    for days in RPS_WINDOWS:
        cols.extend([f"ret_{days}", f"rps_{days}"])
    return factors[[col for col in cols if col in factors.columns]].reset_index(drop=True)


def build_group_analysis_dataset(config: GroupAnalysisConfig = GroupAnalysisConfig()) -> dict[str, object]:
    ensure_data_dirs()
    factors = build_group_factors(config)
    latest_date = pd.to_datetime(factors["date"]).max()
    latest = factors[factors["date"] == latest_date].copy()

    factors.to_parquet(GROUP_ANALYSIS_PATH, index=False)
    latest.to_parquet(GROUP_ANALYSIS_LATEST_PATH, index=False)

    summary = {
        "latest_date": latest_date,
        "factor_rows": len(factors),
        "latest_rows": len(latest),
        "group_count": factors["group_code"].nunique(),
        "store_days": config.store_days,
        "lookback_days": config.lookback_days,
        "rps_windows": ",".join(str(days) for days in RPS_WINDOWS),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    pd.DataFrame([summary]).to_parquet(GROUP_ANALYSIS_SUMMARY_PATH, index=False)
    return summary
