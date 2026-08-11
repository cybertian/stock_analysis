from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs" / "persistent_signal_ma_pullback"

SIGNAL_WINDOWS = (
    ("250d>=110", 250, 110),
    ("120d>=50", 120, 50),
    ("60d>=35", 60, 35),
)
TARGET_MAS = (50, 120, 200)
DEFAULT_SUPPORT_CEILING_PCT_BY_MA = {
    50: 5.0,
    120: 7.0,
    200: 10.0,
}


def _signal_counts(signals: pd.DataFrame, trading_dates: list[Any]) -> pd.DataFrame:
    final = signals[signals["final_signal"].fillna(False).astype(bool)].copy()
    rows = pd.DataFrame({"code": sorted(signals["code"].dropna().unique())})
    for label, window, threshold in SIGNAL_WINDOWS:
        dates = set(trading_dates[-window:])
        counts = (
            final[final["date"].isin(dates)]
            .groupby("code", as_index=False)
            .agg(**{f"signal_days_{window}": ("date", "nunique")})
        )
        rows = rows.merge(counts, on="code", how="left")
        rows[f"signal_days_{window}"] = rows[f"signal_days_{window}"].fillna(0).astype(int)
        rows[f"signal_window_{window}_pass"] = rows[f"signal_days_{window}"].ge(threshold)
    pass_cols = [f"signal_window_{window}_pass" for _, window, _ in SIGNAL_WINDOWS]
    rows["persistent_signal_pass"] = rows[pass_cols].any(axis=1)

    def matched(row: pd.Series) -> str:
        return "|".join(
            label
            for label, window, _ in SIGNAL_WINDOWS
            if bool(row.get(f"signal_window_{window}_pass", False))
        )

    rows["matched_signal_window"] = rows.apply(matched, axis=1)
    return rows


def _add_moving_averages(factors: pd.DataFrame) -> pd.DataFrame:
    factors = factors.sort_values(["code", "date"]).copy()
    grouped_close = factors.groupby("code", sort=False)["qfq_close"]
    for window in (9, 21, *TARGET_MAS):
        factors[f"ma{window}"] = grouped_close.transform(
            lambda close, window=window: close.rolling(window=window, min_periods=window).mean()
        )
    return factors


def _load_price_history(data_dir: Path, code: str) -> pd.DataFrame:
    path = data_dir / "daily_qfq" / f"{code}.parquet"
    if not path.exists():
        return pd.DataFrame()
    columns = [
        "code",
        "market",
        "date",
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "amount",
        "volume",
        "turnover_rate",
    ]
    history = pd.read_parquet(path)
    history = history[[col for col in columns if col in history.columns]].copy()
    if "code" not in history.columns:
        history["code"] = code
    history["code"] = history["code"].astype(str).str.zfill(6)
    history["date"] = pd.to_datetime(history["date"]).dt.date
    return _add_moving_averages(history)


def _evaluate_stock(
    history: pd.DataFrame,
    latest_date: Any,
    recent_dates: set[Any],
    ma_distance_pct: float,
    latest_support_floor_pct: float,
    support_ceiling_pct_by_ma: dict[int, float],
) -> list[dict[str, Any]]:
    recent = history[history["date"].isin(recent_dates)].copy()
    if recent.empty or recent["qfq_low"].isna().all():
        return []
    pullback_idx = recent["qfq_low"].idxmin()
    pullback = history.loc[pullback_idx]
    latest = history[history["date"].eq(latest_date)].tail(1)
    if latest.empty:
        return []
    latest_row = latest.iloc[0]
    matches: list[dict[str, Any]] = []
    for window in TARGET_MAS:
        target_col = f"ma{window}"
        target = pullback.get(target_col)
        latest_target = latest_row.get(target_col)
        ma9 = pullback.get("ma9")
        ma21 = pullback.get("ma21")
        if pd.isna(target) or pd.isna(latest_target) or pd.isna(ma9) or pd.isna(ma21):
            continue
        ma_deviation_pct = (pullback["qfq_low"] / target - 1.0) * 100.0
        if abs(ma_deviation_pct) > ma_distance_pct:
            continue
        ma9_vs_target_pct = (ma9 / target - 1.0) * 100.0
        ma21_vs_target_pct = (ma21 / target - 1.0) * 100.0
        short_above = bool(ma9 > target and ma21 > target)
        short_converged = bool(abs(ma9_vs_target_pct) <= ma_distance_pct and abs(ma21_vs_target_pct) <= ma_distance_pct)
        if not (short_above or short_converged):
            continue
        latest_support_deviation_pct = (latest_row["qfq_close"] / latest_target - 1.0) * 100.0
        if latest_support_deviation_pct < -latest_support_floor_pct:
            continue
        latest_support_ceiling_pct = support_ceiling_pct_by_ma.get(window)
        if (
            latest_support_ceiling_pct is not None
            and latest_support_deviation_pct > latest_support_ceiling_pct
        ):
            continue
        target_slope20_pct = None
        if len(history) >= 21:
            prior_target = history.iloc[-21].get(target_col)
            if pd.notna(prior_target) and float(prior_target) != 0:
                target_slope20_pct = (float(latest_target) / float(prior_target) - 1.0) * 100.0
        latest_high = latest_row.get("qfq_high", latest_row.get("qfq_close"))
        latest_low = latest_row.get("qfq_low", latest_row.get("qfq_close"))
        latest_open = latest_row.get("qfq_open", latest_row.get("qfq_close"))
        day_range = latest_high - latest_low
        latest_close_position_pct = (
            (latest_row.get("qfq_close") - latest_low) / day_range * 100.0
            if pd.notna(day_range) and day_range > 0
            else 50.0
        )
        prior_volume = pd.to_numeric(
            history.tail(21).head(20).get("volume", pd.Series(dtype="float64")),
            errors="coerce",
        )
        volume_ratio20 = (
            float(latest_row.get("volume")) / float(prior_volume.mean())
            if len(prior_volume) and prior_volume.mean() > 0 and pd.notna(latest_row.get("volume"))
            else None
        )
        matches.append(
            {
                "nearby_ma": f"MA{window}",
                "nearby_ema": f"MA{window}",
                "ma_value_on_pullback": target,
                "nearby_ema_value": target,
                "ma_deviation_pct": ma_deviation_pct,
                "ema_deviation_pct": ma_deviation_pct,
                "pullback_low_date": pullback["date"],
                "pullback_low": pullback["qfq_low"],
                "ma9_on_pullback": ma9,
                "ma21_on_pullback": ma21,
                "ma9_vs_target_pct": ma9_vs_target_pct,
                "ma21_vs_target_pct": ma21_vs_target_pct,
                "short_ma_above_target": short_above,
                "short_ma_converged": short_converged,
                "latest_target_ma_value": latest_target,
                "latest_support_deviation_pct": latest_support_deviation_pct,
                "latest_support_ceiling_pct": latest_support_ceiling_pct,
                "target_ma_slope20_pct": target_slope20_pct,
                "latest_close_position_pct": latest_close_position_pct,
                "volume_ratio20": volume_ratio20,
                "bounce_confirmed": bool(
                    latest_row.get("qfq_close") >= latest_open
                    and latest_close_position_pct >= 60.0
                ),
                "close_above_ma200": bool(
                    pd.notna(latest_row.get("ma200"))
                    and latest_row.get("qfq_close") > latest_row.get("ma200")
                ),
                "bullish_ma_stack": bool(
                    pd.notna(latest_row.get("ma50"))
                    and pd.notna(latest_row.get("ma120"))
                    and pd.notna(latest_row.get("ma200"))
                    and latest_row.get("ma50") > latest_row.get("ma120") > latest_row.get("ma200")
                ),
            }
        )
    return sorted(matches, key=lambda item: abs(item["ma_deviation_pct"]))[:1]


def build_candidates(
    data_dir: Path = DATA_DIR,
    as_of_date: str | None = "latest",
    recent_pullback_days: int = 5,
    ma_distance_pct: float = 3.0,
    latest_support_floor_pct: float = 3.0,
    support_ceiling_pct_by_ma: dict[int, float] | None = None,
) -> tuple[pd.Timestamp | None, pd.Timestamp | None, pd.DataFrame]:
    factor_path = data_dir / "analysis" / "stock_daily_factors.parquet"
    signal_path = data_dir / "analysis" / "stock_daily_signals.parquet"
    factor_cols = [
        "code",
        "market",
        "name",
        "date",
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
        "amount",
        "volume",
        "turnover_rate",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
    ]
    signal_cols = ["code", "date", "final_signal", "is_base_stock", "signal_source", "signal_score"]
    factors = pd.read_parquet(factor_path, columns=factor_cols)
    available_signal_cols = set(pq.read_schema(signal_path).names)
    signals = pd.read_parquet(signal_path, columns=[column for column in signal_cols if column in available_signal_cols])
    if "is_base_stock" not in signals.columns:
        signals["is_base_stock"] = True
    for frame in (factors, signals):
        frame["code"] = frame["code"].astype(str).str.zfill(6)
        frame["date"] = pd.to_datetime(frame["date"]).dt.date
    trading_dates = sorted(factors["date"].dropna().unique())
    if as_of_date and str(as_of_date).lower() != "latest":
        target = pd.Timestamp(as_of_date).date()
        trading_dates = [value for value in trading_dates if value <= target]
    min_required_days = max(max(window for _, window, _ in SIGNAL_WINDOWS), max(TARGET_MAS), recent_pullback_days)
    if len(trading_dates) < min_required_days:
        return None, None, pd.DataFrame()
    support_ceiling_pct_by_ma = support_ceiling_pct_by_ma or DEFAULT_SUPPORT_CEILING_PCT_BY_MA
    latest_date = trading_dates[-1]
    factors = factors[factors["date"].le(latest_date)].copy()
    signals = signals[signals["date"].le(latest_date)].copy()
    recent_start = trading_dates[-recent_pullback_days]
    recent_dates = set(trading_dates[-recent_pullback_days:])

    counts = _signal_counts(signals, trading_dates)
    latest = factors[factors["date"].eq(latest_date)].copy()
    prior_dates = [item for item in trading_dates if item < latest_date]
    if prior_dates:
        prev_date = prior_dates[-1]
        prev_close = (
            factors[factors["date"].eq(prev_date)][["code", "qfq_close"]]
            .drop_duplicates("code", keep="last")
            .rename(columns={"qfq_close": "prev_qfq_close"})
        )
        latest = latest.merge(prev_close, on="code", how="left")
        latest["change_pct"] = (latest["qfq_close"] / latest["prev_qfq_close"] - 1.0) * 100.0
    else:
        latest["change_pct"] = None
    latest_signal_meta = (
        signals[signals["date"].eq(latest_date)]
        .drop_duplicates("code", keep="last")
        [["code", "signal_source", "signal_score", "final_signal", "is_base_stock"]]
        .rename(columns={"final_signal": "current_final_signal", "is_base_stock": "current_is_base_stock"})
    )
    latest = latest.merge(latest_signal_meta, on="code", how="left")

    rows: list[dict[str, Any]] = []
    eligible_codes = set(counts.loc[counts["persistent_signal_pass"], "code"])
    for code in sorted(eligible_codes):
        history = _load_price_history(data_dir, code)
        history = history[history["date"].le(latest_date)].copy()
        if history.empty:
            continue
        matches = _evaluate_stock(
            history.sort_values("date").reset_index(drop=True),
            latest_date,
            recent_dates,
            ma_distance_pct,
            latest_support_floor_pct,
            support_ceiling_pct_by_ma,
        )
        if not matches:
            continue
        row = {"code": code, **matches[0]}
        rows.append(row)
    if not rows:
        return pd.Timestamp(latest_date), pd.Timestamp(recent_start), pd.DataFrame()
    candidates = pd.DataFrame(rows)
    candidates = (
        candidates.merge(counts, on="code", how="left")
        .merge(latest, on="code", how="left", suffixes=("", "_latest"))
        .sort_values(
            ["pullback_low_date", "rps_30", "signal_days_120"],
            ascending=[False, False, False],
            na_position="last",
        )
        .reset_index(drop=True)
    )
    candidates["current_short_rps_max"] = candidates[["rps_20", "rps_30", "rps_50"]].max(axis=1)
    primary_guard = (
        candidates["current_is_base_stock"].fillna(False)
        & candidates["current_short_rps_max"].ge(60.0)
        & pd.to_numeric(candidates["target_ma_slope20_pct"], errors="coerce").gt(0.0)
        & candidates["close_above_ma200"].fillna(False)
    )
    candidates["setup_tier"] = "deep_repair"
    candidates.loc[primary_guard, "setup_tier"] = "primary"
    candidates["setup_status"] = "touch"
    candidates.loc[candidates["bounce_confirmed"].fillna(False), "setup_status"] = "confirmed"
    candidates["setup_score"] = (
        candidates["current_short_rps_max"].clip(0, 100) * 0.35
        + pd.to_numeric(candidates["latest_close_position_pct"], errors="coerce").clip(0, 100) * 0.20
        + (pd.to_numeric(candidates["target_ma_slope20_pct"], errors="coerce").clip(0, 10) / 10.0 * 20.0)
        + candidates["bounce_confirmed"].fillna(False).astype(float) * 15.0
        + candidates["bullish_ma_stack"].fillna(False).astype(float) * 10.0
    ).clip(0, 100).round(2)
    return pd.Timestamp(latest_date), pd.Timestamp(recent_start), candidates


def output_columns(candidates: pd.DataFrame) -> list[str]:
    preferred = [
        "code",
        "market",
        "name",
        "date",
        "setup_tier",
        "setup_status",
        "setup_score",
        "qfq_close",
        "change_pct",
        "nearby_ma",
        "ma_value_on_pullback",
        "ma_deviation_pct",
        "pullback_low_date",
        "pullback_low",
        "signal_days_250",
        "signal_days_120",
        "signal_days_60",
        "matched_signal_window",
        "ma9_vs_target_pct",
        "ma21_vs_target_pct",
        "latest_support_deviation_pct",
        "latest_support_ceiling_pct",
        "target_ma_slope20_pct",
        "latest_close_position_pct",
        "volume_ratio20",
        "bounce_confirmed",
        "close_above_ma200",
        "bullish_ma_stack",
        "current_short_rps_max",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "turnover_rate",
        "amount",
        "volume",
        "current_final_signal",
        "current_is_base_stock",
        "signal_source",
        "signal_score",
    ]
    return [col for col in preferred if col in candidates.columns]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Screen persistent final_signal stocks that pulled back to MA50/120/200 "
            "in the recent trading week."
        )
    )
    parser.add_argument("--date", default="latest", help="As-of date, or latest.")
    parser.add_argument("--recent-pullback-days", type=int, default=5)
    parser.add_argument("--ma-distance-pct", type=float, default=3.0)
    parser.add_argument("--latest-support-floor-pct", type=float, default=3.0)
    parser.add_argument("--ma50-support-ceiling-pct", type=float, default=5.0)
    parser.add_argument("--ma120-support-ceiling-pct", type=float, default=7.0)
    parser.add_argument("--ma200-support-ceiling-pct", type=float, default=10.0)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    latest_date, recent_start, candidates = build_candidates(
        as_of_date=args.date,
        recent_pullback_days=args.recent_pullback_days,
        ma_distance_pct=args.ma_distance_pct,
        latest_support_floor_pct=args.latest_support_floor_pct,
        support_ceiling_pct_by_ma={
            50: args.ma50_support_ceiling_pct,
            120: args.ma120_support_ceiling_pct,
            200: args.ma200_support_ceiling_pct,
        },
    )
    label = latest_date.date().isoformat() if latest_date is not None else "no-data"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"{label}_persistent_signal_ma_pullback_candidates.csv"
    candidates[output_columns(candidates)].to_csv(output_path, index=False, encoding="utf-8-sig")
    latest_text = latest_date.date().isoformat() if latest_date is not None else "n/a"
    recent_start_text = recent_start.date().isoformat() if recent_start is not None else "n/a"
    print(
        f"latest_date={latest_text} recent_start={recent_start_text} "
        f"recent_pullback_days={args.recent_pullback_days} "
        f"ma_distance_pct<={args.ma_distance_pct:g} "
        f"candidates={len(candidates)}"
    )
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
