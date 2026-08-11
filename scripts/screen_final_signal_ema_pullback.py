from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs" / "ema_pullback"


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
    if "qfq_high" not in history.columns:
        history["qfq_high"] = history["qfq_close"]
    if "qfq_low" not in history.columns:
        history["qfq_low"] = history["qfq_close"]
    history["date"] = pd.to_datetime(history["date"]).dt.date
    history = history.sort_values("date").reset_index(drop=True)
    history["ema9"] = history["qfq_close"].ewm(
        span=9, adjust=False, min_periods=9
    ).mean()
    history["ema21"] = history["qfq_close"].ewm(
        span=21, adjust=False, min_periods=21
    ).mean()
    return history


def _pullback_quality(history: pd.DataFrame, latest_date: object) -> dict[str, float | None]:
    rows = history[history["date"].le(latest_date)].tail(250).copy()
    if rows.empty:
        return {"close_to_250d_high_pct": None, "high20_pullback_pct": None}

    latest = rows.tail(1).iloc[0]
    latest_close = float(latest["qfq_close"])
    high_250_close = pd.to_numeric(rows["qfq_close"], errors="coerce").max()
    close_to_250d_high_pct = (
        latest_close / float(high_250_close) * 100.0
        if pd.notna(high_250_close) and float(high_250_close) > 0
        else None
    )

    recent = rows.tail(20).copy()
    highs = pd.to_numeric(recent["qfq_high"], errors="coerce")
    if highs.dropna().empty:
        return {
            "close_to_250d_high_pct": close_to_250d_high_pct,
            "high20_pullback_pct": None,
        }
    high_idx = highs.idxmax()
    high_value = float(highs.loc[high_idx])
    lows_after_high = pd.to_numeric(recent.loc[high_idx:, "qfq_low"], errors="coerce").dropna()
    if high_value <= 0 or lows_after_high.empty:
        high20_pullback_pct = None
    else:
        high20_pullback_pct = (high_value - float(lows_after_high.min())) / high_value * 100.0
    return {
        "close_to_250d_high_pct": close_to_250d_high_pct,
        "high20_pullback_pct": high20_pullback_pct,
    }


def build_candidates(
    data_dir: Path = DATA_DIR,
    as_of_date: str | None = "latest",
    recent_days: int = 20,
    recent_rps_threshold: float = 98.0,
    ema_distance_pct: float = 3.0,
    any_rps_threshold: float = 90.0,
) -> tuple[pd.Timestamp | None, pd.Timestamp | None, pd.DataFrame]:
    factor_path = data_dir / "analysis" / "stock_daily_factors.parquet"
    signal_path = data_dir / "analysis" / "stock_daily_signals.parquet"
    factor_cols = [
        "code",
        "market",
        "name",
        "date",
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
    signal_cols = [
        "code",
        "date",
        "final_signal",
        "signal_source",
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
        "is_base_stock",
    ]
    factors = pd.read_parquet(factor_path, columns=factor_cols)
    available_signal_cols = set(pq.read_schema(signal_path).names)
    signals = pd.read_parquet(signal_path, columns=[column for column in signal_cols if column in available_signal_cols])
    if "is_base_stock" not in signals.columns:
        signals["is_base_stock"] = True
    for frame in (factors, signals):
        frame["code"] = frame["code"].astype(str).str.zfill(6)
        frame["date"] = pd.to_datetime(frame["date"]).dt.date
    factors = factors.sort_values(["code", "date"]).copy()
    trading_dates = sorted(factors["date"].dropna().unique())
    if as_of_date and str(as_of_date).lower() != "latest":
        target = pd.Timestamp(as_of_date).date()
        trading_dates = [value for value in trading_dates if value <= target]
    if len(trading_dates) < recent_days:
        return None, None, pd.DataFrame()

    latest_date = trading_dates[-1]
    factors = factors[factors["date"].le(latest_date)].copy()
    signals = signals[signals["date"].le(latest_date)].copy()
    recent_start = trading_dates[-recent_days]
    recent_dates = set(trading_dates[-recent_days:])

    recent_factors = factors[factors["date"].isin(recent_dates)]
    rps_hits = (
        recent_factors.assign(
            recent_rps20_gt98=recent_factors["rps_20"].gt(recent_rps_threshold),
            recent_rps30_gt98=recent_factors["rps_30"].gt(recent_rps_threshold),
            recent_rps20_or_30_gt98=recent_factors["rps_20"].gt(recent_rps_threshold)
            | recent_factors["rps_30"].gt(recent_rps_threshold),
        )
        .groupby("code", as_index=False)
        .agg(
            recent_rps20_gt98=("recent_rps20_gt98", "any"),
            recent_rps30_gt98=("recent_rps30_gt98", "any"),
            recent_rps20_or_30_gt98=("recent_rps20_or_30_gt98", "any"),
            max_rps20_20d=("rps_20", "max"),
            max_rps30_20d=("rps_30", "max"),
        )
    )
    recent_signals = signals[
        signals["date"].isin(recent_dates)
        & signals["final_signal"].fillna(False).astype(bool)
    ]
    signal_hits = (
        recent_signals.sort_values(["code", "date"])
        .groupby("code", as_index=False)
        .agg(
            latest_signal_date=("date", "max"),
            recent_final_signal_days=("date", "nunique"),
        )
    )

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
        latest["change_pct"] = (
            latest["qfq_close"] / latest["prev_qfq_close"] - 1.0
        ) * 100.0
    else:
        latest["change_pct"] = None
    rps_cols = ["rps_20", "rps_30", "rps_50", "rps_120", "rps_250"]
    latest["any_rps_gt90"] = latest[rps_cols].gt(any_rps_threshold).any(axis=1)
    preliminary = (
        latest[latest["any_rps_gt90"]]
        .merge(signal_hits, on="code", how="inner")
        .merge(rps_hits[rps_hits["recent_rps20_or_30_gt98"]], on="code", how="inner")
    )

    price_rows: list[dict[str, object]] = []
    for code in preliminary["code"].dropna().astype(str).str.zfill(6).unique():
        history = _load_price_history(data_dir, code)
        history = history[history["date"].le(latest_date)].copy()
        if history.empty:
            continue
        row = history[history["date"].eq(latest_date)].tail(1)
        if row.empty:
            continue
        price_row = row.iloc[0]
        prior = history[history["date"].lt(latest_date)].tail(1)
        prev_qfq_close = prior.iloc[0].get("qfq_close") if not prior.empty else None
        price_rows.append(
            {
                "code": code,
                "price_qfq_close": price_row.get("qfq_close"),
                "price_prev_qfq_close": prev_qfq_close,
                "ema9": price_row.get("ema9"),
                "ema21": price_row.get("ema21"),
                "pullback_touch_date": latest_date,
                "latest_open": price_row.get("qfq_open"),
                "latest_high": price_row.get("qfq_high"),
                "latest_low": price_row.get("qfq_low"),
                "volume_ratio20": (
                    price_row.get("volume") / history.tail(21).head(20)["volume"].mean()
                    if len(history) >= 21 and history.tail(21).head(20)["volume"].mean() > 0
                    else None
                ),
                "ema21_slope10_pct": (
                    (price_row.get("ema21") / history.iloc[-11].get("ema21") - 1.0) * 100.0
                    if len(history) >= 11
                    and pd.notna(price_row.get("ema21"))
                    and pd.notna(history.iloc[-11].get("ema21"))
                    and history.iloc[-11].get("ema21") != 0
                    else None
                ),
                **_pullback_quality(history, latest_date),
            }
        )
    price_latest = pd.DataFrame(price_rows)
    if price_latest.empty:
        return pd.Timestamp(latest_date), pd.Timestamp(recent_start), pd.DataFrame()
    latest = preliminary.merge(price_latest, on="code", how="inner")
    latest["qfq_close"] = latest["price_qfq_close"]
    latest["prev_qfq_close"] = latest["price_prev_qfq_close"]
    latest["change_pct"] = (
        latest["qfq_close"] / latest["prev_qfq_close"] - 1.0
    ) * 100.0
    latest = latest.drop(columns=["price_qfq_close", "price_prev_qfq_close"])
    latest_signal_meta = (
        signals[signals["date"].eq(latest_date)]
        .drop_duplicates("code", keep="last")
        [["code", "signal_source", "signal_score", "qsxg_final", "mrgc_watch_final", "final_signal", "is_base_stock"]]
        .rename(columns={"final_signal": "current_final_signal", "is_base_stock": "current_is_base_stock"})
    )
    latest = latest.merge(latest_signal_meta, on="code", how="left")
    latest["dev_ema9"] = latest["qfq_close"] / latest["ema9"] - 1.0
    latest["dev_ema21"] = latest["qfq_close"] / latest["ema21"] - 1.0
    use_ema9 = latest["dev_ema9"].abs().le(latest["dev_ema21"].abs())
    latest["nearby_ema"] = use_ema9.map({True: "EMA9", False: "EMA21"})
    latest["nearby_ema_value"] = latest["ema9"].where(use_ema9, latest["ema21"])
    latest["ema_deviation_pct"] = (
        latest["dev_ema9"].where(use_ema9, latest["dev_ema21"]) * 100.0
    )
    candidates = latest[latest["ema_deviation_pct"].abs().le(ema_distance_pct)].copy()
    candidates = candidates[
        candidates["close_to_250d_high_pct"].gt(80.0)
        & candidates["high20_pullback_pct"].le(25.0)
    ].copy()
    day_range = candidates["latest_high"] - candidates["latest_low"]
    candidates["latest_close_position_pct"] = (
        (candidates["qfq_close"] - candidates["latest_low"]) / day_range.where(day_range.gt(0)) * 100.0
    ).fillna(50.0).clip(0.0, 100.0)
    candidates["ema_reclaim_confirmed"] = (
        candidates["qfq_close"].ge(candidates["nearby_ema_value"])
        & candidates["latest_close_position_pct"].ge(60.0)
    )
    candidates["current_short_rps_max"] = candidates[["rps_20", "rps_30", "rps_50"]].max(axis=1)
    candidates["setup_tier"] = "primary"
    candidates.loc[
        ~candidates["current_is_base_stock"].fillna(False)
        | candidates["current_short_rps_max"].lt(60.0)
        | pd.to_numeric(candidates["ema21_slope10_pct"], errors="coerce").le(0.0),
        "setup_tier",
    ] = "watch"
    candidates["setup_status"] = "touch"
    candidates.loc[candidates["ema_reclaim_confirmed"], "setup_status"] = "reclaimed"
    candidates["setup_score"] = (
        candidates["current_short_rps_max"].clip(0, 100) * 0.45
        + candidates["latest_close_position_pct"].clip(0, 100) * 0.20
        + (3.0 - candidates["ema_deviation_pct"].abs()).clip(0, 3) / 3.0 * 20.0
        + candidates["ema_reclaim_confirmed"].astype(float) * 15.0
    ).clip(0, 100).round(2)
    candidates = candidates.sort_values(
        "rps_30", ascending=False, na_position="last"
    ).reset_index(drop=True)
    return pd.Timestamp(latest_date), pd.Timestamp(recent_start), candidates


def output_columns(candidates: pd.DataFrame) -> list[str]:
    preferred = [
        "code",
        "market",
        "name",
        "date",
        "pullback_touch_date",
        "setup_tier",
        "setup_status",
        "setup_score",
        "qfq_close",
        "change_pct",
        "nearby_ema",
        "nearby_ema_value",
        "ema_deviation_pct",
        "ema21_slope10_pct",
        "latest_close_position_pct",
        "volume_ratio20",
        "ema_reclaim_confirmed",
        "current_short_rps_max",
        "close_to_250d_high_pct",
        "high20_pullback_pct",
        "latest_signal_date",
        "recent_final_signal_days",
        "recent_rps20_gt98",
        "recent_rps30_gt98",
        "recent_rps20_or_30_gt98",
        "max_rps20_20d",
        "max_rps30_20d",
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
        "qsxg_final",
        "mrgc_watch_final",
    ]
    return [col for col in preferred if col in candidates.columns]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Screen stocks with recent final_signal, recent RPS20/RPS30 strength, "
            "and latest close near EMA9/EMA21."
        )
    )
    parser.add_argument("--date", default="latest", help="As-of date, or latest.")
    parser.add_argument("--recent-days", type=int, default=20)
    parser.add_argument(
        "--recent-rps-threshold",
        "--rps30-threshold",
        dest="recent_rps_threshold",
        type=float,
        default=98.0,
        help="Recent-window threshold passed when either RPS20 or RPS30 is above it.",
    )
    parser.add_argument("--ema-distance-pct", type=float, default=3.0)
    parser.add_argument("--any-rps-threshold", type=float, default=90.0)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    latest_date, recent_start, candidates = build_candidates(
        as_of_date=args.date,
        recent_days=args.recent_days,
        recent_rps_threshold=args.recent_rps_threshold,
        ema_distance_pct=args.ema_distance_pct,
        any_rps_threshold=args.any_rps_threshold,
    )
    label = latest_date.date().isoformat() if latest_date is not None else "no-data"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"{label}_ema_pullback_candidates.csv"
    candidates[output_columns(candidates)].to_csv(output_path, index=False, encoding="utf-8-sig")
    recent_start_text = recent_start.date().isoformat() if recent_start is not None else "n/a"
    latest_text = latest_date.date().isoformat() if latest_date is not None else "n/a"
    print(
        f"latest_date={latest_text} recent_start={recent_start_text} "
        f"recent_days={args.recent_days} rps20_or_rps30_threshold>{args.recent_rps_threshold:g} "
        f"ema_distance_pct<={args.ema_distance_pct:g} candidates={len(candidates)}"
    )
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
