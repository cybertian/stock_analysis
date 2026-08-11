from __future__ import annotations

import argparse
import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
QFQ_DIR = ROOT / "data" / "daily_qfq"
OUTPUT_DIR = ROOT / "outputs" / "enhanced_vcp"
STOCK_PATTERN_UTILS = (
    ROOT / ".tmp_stock_pattern_src" / "stock-pattern-main" / "src" / "utils.py"
)


@dataclass(frozen=True)
class VcpParams:
    lookback_days: int = 160
    peak_exclude_recent_days: int = 9
    recent_month_days: int = 20
    peak_prior_search_gap: int = 10
    retest_age_days: int = 40
    high_tolerance: float = 0.05
    max_drawdown: float = 0.50
    min_in_range_ratio: float = 0.90
    max_recent3_range: float = 0.07
    max_recent3_close_range: float = 0.03
    min_close_position: float = 0.60


def load_stock_pattern_utils():
    if not STOCK_PATTERN_UTILS.exists():
        raise FileNotFoundError(
            f"stock-pattern utils.py not found: {STOCK_PATTERN_UTILS}. "
            "Download or clone https://github.com/BennyThadikaran/stock-pattern first."
        )
    spec = importlib.util.spec_from_file_location(
        "stock_pattern_utils", STOCK_PATTERN_UTILS
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {STOCK_PATTERN_UTILS}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def to_pattern_frame(qfq: pd.DataFrame) -> pd.DataFrame:
    frame = qfq.rename(
        columns={
            "qfq_open": "Open",
            "qfq_high": "High",
            "qfq_low": "Low",
            "qfq_close": "Close",
            "volume": "Volume",
        }
    )[["date", "Open", "High", "Low", "Close", "Volume"]].copy()
    frame["date"] = pd.to_datetime(frame["date"])
    return (
        frame.dropna(subset=["Open", "High", "Low", "Close"])
        .drop_duplicates("date")
        .sort_values("date")
        .set_index("date")
    )


def latest_signal_date() -> pd.Timestamp:
    dates = pd.read_parquet(SIGNALS_PATH, columns=["date"])
    return pd.Timestamp(pd.to_datetime(dates["date"]).max()).normalize()


def parse_window(month: str | None, date: str | None) -> tuple[pd.Timestamp, pd.Timestamp, str]:
    if date:
        target = latest_signal_date() if date == "latest" else pd.Timestamp(date)
        target = target.normalize()
        return target, target, target.date().isoformat()
    if not month:
        target = latest_signal_date()
        return target, target, target.date().isoformat()
    period = pd.Period(month, freq="M")
    return period.start_time, period.end_time, month


def window_range(frame: pd.DataFrame, size: int) -> float | None:
    if len(frame) < size:
        return None
    recent = frame.tail(size)
    low = float(recent["Low"].min())
    if low <= 0:
        return None
    return float(recent["High"].max()) / low - 1.0


def window_close_range(frame: pd.DataFrame, size: int) -> float | None:
    if len(frame) < size:
        return None
    recent = frame.tail(size)
    low = float(recent["Close"].min())
    if low <= 0:
        return None
    return float(recent["Close"].max()) / low - 1.0


def pct(value: float | None) -> float | None:
    return None if value is None or pd.isna(value) else round(value * 100.0, 2)


def evaluate_user_vcp(history: pd.DataFrame, params: VcpParams) -> dict[str, Any]:
    failures: list[str] = []
    if len(history) < params.lookback_days:
        failures.append("insufficient_lookback")
        return {"user_vcp_pass": False, "failures": "|".join(failures)}

    current_date = pd.Timestamp(history.index[-1])
    current_close = float(history["Close"].iloc[-1])
    current_pos = len(history) - 1

    lookback = history.tail(params.lookback_days)
    peak_candidates = lookback.iloc[: -params.peak_exclude_recent_days]
    if peak_candidates.empty:
        failures.append("no_peak_candidate")
        return {"user_vcp_pass": False, "failures": "|".join(failures)}

    peak_date = pd.Timestamp(peak_candidates["High"].idxmax())
    peak_high = float(peak_candidates.at[peak_date, "High"])
    peak_pos = history.index.get_loc(peak_date)
    if not isinstance(peak_pos, int):
        raise TypeError("Expected unique DatetimeIndex.")
    peak_age = current_pos - peak_pos

    if peak_high <= current_close:
        failures.append("peak_not_above_current_close")

    lookback_start = pd.Timestamp(lookback.index[0])
    lookback_start_pos = history.index.get_loc(lookback_start)
    if not isinstance(lookback_start_pos, int):
        raise TypeError("Expected unique DatetimeIndex.")
    high_platform_search_end_date = None
    vcp_start_source = "PEAK_DATE"
    if peak_age <= params.recent_month_days:
        high_zone = pd.DataFrame()
        platform_end_pos = peak_pos - params.peak_prior_search_gap
        if platform_end_pos >= lookback_start_pos:
            high_platform_search_end_date = pd.Timestamp(history.index[platform_end_pos])
            before_peak = history.loc[lookback_start:high_platform_search_end_date]
            high_zone = before_peak[
                before_peak["High"].between(
                    peak_high * (1.0 - params.high_tolerance),
                    peak_high * (1.0 + params.high_tolerance),
                )
            ]
        if not high_zone.empty:
            vcp_start_date = pd.Timestamp(high_zone.index[0])
            vcp_start_source = "EARLY_HIGH_ZONE"
        else:
            vcp_start_date = peak_date
    else:
        vcp_start_date = peak_date

    vcp_start_high = float(history.at[vcp_start_date, "High"])
    start_pos = history.index.get_loc(vcp_start_date)
    if not isinstance(start_pos, int):
        raise TypeError("Expected unique DatetimeIndex.")
    start_age = current_pos - start_pos
    vcp_window = history.loc[vcp_start_date:current_date]
    bottom_date = pd.Timestamp(vcp_window["Low"].idxmin())
    vcp_bottom = float(vcp_window.at[bottom_date, "Low"])
    drawdown = (vcp_start_high - vcp_bottom) / vcp_start_high
    if drawdown > params.max_drawdown:
        failures.append("drawdown_too_deep")

    retest_required = start_age >= params.retest_age_days
    retest_hits = pd.DataFrame()
    if retest_required:
        after_start_before_current = history.iloc[start_pos + 1 : current_pos]
        retest_hits = after_start_before_current[
            after_start_before_current["High"].between(
                vcp_start_high * (1.0 - params.high_tolerance),
                vcp_start_high * (1.0 + params.high_tolerance),
            )
        ]
        if retest_hits.empty:
            failures.append("missing_high_retest")

    in_range = vcp_window["Close"].between(vcp_bottom, vcp_start_high)
    in_range_ratio = float(in_range.mean()) if len(in_range) else 0.0
    if in_range_ratio < params.min_in_range_ratio:
        failures.append("in_range_ratio_low")

    range2 = window_range(history, 2)
    range3 = window_range(history, 3)
    range5 = window_range(history, 5)
    range12 = window_range(history, 12)
    close_range3 = window_close_range(history, 3)
    range5_lt_range12 = bool(
        range5 is not None and range12 is not None and range5 < range12
    )
    short_range_contraction = bool(
        range2 is not None
        and range3 is not None
        and range5 is not None
        and (range2 < range5 or range3 < range5)
    )
    recent3_high_low_tight = bool(
        range3 is not None and range3 <= params.max_recent3_range
    )
    recent3_close_tight = bool(
        close_range3 is not None
        and close_range3 <= params.max_recent3_close_range
    )
    recent3_tight = recent3_high_low_tight or recent3_close_tight
    contraction_core = range5_lt_range12 or short_range_contraction
    short_tight_contraction = short_range_contraction and recent3_tight
    contraction_pass = contraction_core and recent3_tight
    if not contraction_core:
        failures.append("no_range_contraction")
    if not recent3_tight:
        failures.append("recent3_not_tight")

    price_span = vcp_start_high - vcp_bottom
    close_position = (
        (current_close - vcp_bottom) / price_span if price_span > 0 else None
    )
    if close_position is None or close_position < params.min_close_position:
        failures.append("close_position_low")

    user_vcp_pass = not failures
    return {
        "user_vcp_pass": user_vcp_pass,
        "failures": "|".join(failures),
        "peak_date": peak_date.date().isoformat(),
        "peak_high": round(peak_high, 2),
        "peak_age_days": peak_age,
        "high_platform_search_end_date": (
            high_platform_search_end_date.date().isoformat()
            if high_platform_search_end_date is not None
            else None
        ),
        "vcp_start_date": vcp_start_date.date().isoformat(),
        "vcp_start_high": round(vcp_start_high, 2),
        "vcp_start_age_days": start_age,
        "vcp_start_source": vcp_start_source,
        "vcp_bottom_date": bottom_date.date().isoformat(),
        "vcp_bottom": round(vcp_bottom, 2),
        "drawdown_pct": pct(drawdown),
        "retest_required": retest_required,
        "high_retest": (not retest_required) or not retest_hits.empty,
        "in_range_ratio_pct": pct(in_range_ratio),
        "range2_pct": pct(range2),
        "range3_pct": pct(range3),
        "close_range3_pct": pct(close_range3),
        "range5_pct": pct(range5),
        "range12_pct": pct(range12),
        "range5_lt_range12": range5_lt_range12,
        "short_range_contraction": short_range_contraction,
        "contraction_core": contraction_core,
        "recent3_high_low_tight": recent3_high_low_tight,
        "recent3_close_tight": recent3_close_tight,
        "recent3_tight": recent3_tight,
        "short_tight_contraction": short_tight_contraction,
        "contraction_pass": contraction_pass,
        "close_position_pct": pct(close_position),
        "current_close": round(current_close, 2),
    }


def evaluate_stock_pattern_vcp(
    utils: Any, history: pd.DataFrame, bars_left: int, bars_right: int
) -> dict[str, Any]:
    pivots = utils.get_max_min(history, barsLeft=bars_left, barsRight=bars_right)
    if pivots.empty:
        return {"stock_pattern_vcpu": False, "stock_pattern_points": ""}
    try:
        result = utils.find_bullish_vcp("symbol", history, pivots, {})
    except Exception:
        return {"stock_pattern_vcpu": False, "stock_pattern_points": ""}
    if not result:
        return {"stock_pattern_vcpu": False, "stock_pattern_points": ""}
    points = result.get("points", {})
    return {
        "stock_pattern_vcpu": True,
        "stock_pattern_start": pd.Timestamp(result["start"]).date().isoformat(),
        "stock_pattern_points": "|".join(points.keys()),
    }


def source_label(user_pass: bool, stock_pass: bool) -> str:
    labels = []
    if user_pass:
        labels.append("USER_VCP")
    if stock_pass:
        labels.append("STOCK_PATTERN_VCPU")
    return "|".join(labels)


def scan_window(
    start: pd.Timestamp,
    end: pd.Timestamp,
    params: VcpParams,
    bars_left: int,
    bars_right: int,
    eligibility_lookback_days: int,
    min_recent_final_signal_days: int,
    secondary_eligibility_lookback_days: int = 30,
    min_secondary_recent_final_signal_days: int = 5,
    candidate_pool: str = "legacy",
) -> pd.DataFrame:
    try:
        utils = load_stock_pattern_utils()
    except FileNotFoundError:
        utils = None
    signals = pd.read_parquet(
        SIGNALS_PATH,
        columns=[
            "code",
            "market",
            "name",
            "date",
            "final_signal",
            "is_base_stock",
            "signal_source",
            "signal_score",
            "rps_20",
            "rps_30",
            "rps_50",
            "rps_120",
            "rps_250",
        ],
    )
    signals["code"] = signals["code"].astype(str).str.zfill(6)
    signals["date"] = pd.to_datetime(signals["date"])
    signals = signals.sort_values(["code", "date"]).copy()
    signals["current_final_signal"] = signals["final_signal"].fillna(False).astype(bool)
    signals["is_base_stock"] = signals["is_base_stock"].fillna(False).astype(bool)
    signals["recent_final_signal_days"] = (
        signals.groupby("code", sort=False)["current_final_signal"]
        .transform(
            lambda values: values.rolling(
                eligibility_lookback_days,
                min_periods=1,
            ).sum()
        )
        .astype(int)
    )
    signals["recent_final_signal_days_30"] = (
        signals.groupby("code", sort=False)["current_final_signal"]
        .transform(
            lambda values: values.rolling(
                secondary_eligibility_lookback_days,
                min_periods=1,
            ).sum()
        )
        .astype(int)
    )
    signals["recent_final_signal_eligible"] = signals[
        "recent_final_signal_days"
    ].ge(min_recent_final_signal_days)
    signals["recent_final_signal_eligible_30"] = signals[
        "recent_final_signal_days_30"
    ].ge(min_secondary_recent_final_signal_days)
    if candidate_pool == "is_base_stock":
        signals["eligible_for_scan"] = signals["is_base_stock"]
        signals["eligibility_reason"] = ""
        signals.loc[signals["is_base_stock"], "eligibility_reason"] = "BASE_STOCK"
    elif candidate_pool == "legacy":
        signals["eligible_for_scan"] = (
            signals["current_final_signal"]
            | signals["recent_final_signal_eligible"]
            | signals["recent_final_signal_eligible_30"]
        )
        signals["eligibility_reason"] = ""
        signals.loc[signals["current_final_signal"], "eligibility_reason"] = "CURRENT_FINAL"
        for column, label in [
            ("recent_final_signal_eligible", "RECENT_FINAL_COUNT"),
            ("recent_final_signal_eligible_30", "RECENT_FINAL_COUNT_30"),
        ]:
            mask = signals[column]
            existing = signals.loc[mask, "eligibility_reason"]
            signals.loc[mask, "eligibility_reason"] = existing.where(
                existing.eq(""),
                existing + "|",
            ) + label
    else:
        raise ValueError(f"Unsupported candidate_pool: {candidate_pool}")
    signal_hits = signals[
        signals["date"].between(start, end) & signals["eligible_for_scan"]
    ].copy()

    rows: list[dict[str, Any]] = []
    for code, stock_signals in signal_hits.groupby("code", sort=True):
        qfq_path = QFQ_DIR / f"{code}.parquet"
        if not qfq_path.exists():
            continue
        price = to_pattern_frame(pd.read_parquet(qfq_path))
        for signal in stock_signals.sort_values("date").itertuples(index=False):
            signal_date = pd.Timestamp(signal.date)
            history = price.loc[:signal_date]
            if history.empty:
                continue
            user = evaluate_user_vcp(history, params)
            stock_pattern = (
                evaluate_stock_pattern_vcp(
                    utils,
                    history.tail(max(params.lookback_days + 80, 260)),
                    bars_left,
                    bars_right,
                )
                if utils is not None
                else {
                    "stock_pattern_vcpu": False,
                    "stock_pattern_points": "",
                    "stock_pattern_status": "dependency_missing",
                }
            )
            combined = bool(user["user_vcp_pass"] or stock_pattern["stock_pattern_vcpu"])
            rows.append(
                {
                    "code": code,
                    "market": signal.market,
                    "name": signal.name,
                    "signal_date": signal_date.date().isoformat(),
                    "current_final_signal": signal.current_final_signal,
                    "is_base_stock": signal.is_base_stock,
                    "recent_final_signal_days": signal.recent_final_signal_days,
                    "recent_final_signal_days_30": signal.recent_final_signal_days_30,
                    "eligibility_reason": signal.eligibility_reason,
                    "signal_source": signal.signal_source,
                    "signal_score": signal.signal_score,
                    "rps_20": signal.rps_20,
                    "rps_30": signal.rps_30,
                    "rps_50": signal.rps_50,
                    "rps_120": signal.rps_120,
                    "rps_250": signal.rps_250,
                    "combined_vcp": combined,
                    "combined_source": source_label(
                        bool(user["user_vcp_pass"]),
                        bool(stock_pattern["stock_pattern_vcpu"]),
                    ),
                    **user,
                    **stock_pattern,
                }
            )
    return pd.DataFrame(rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Screen final_signal stocks with user-defined VCP plus stock-pattern VCPU."
    )
    parser.add_argument("--date", default=None)
    parser.add_argument("--month", default=None)
    parser.add_argument("--lookback-days", type=int, default=160)
    parser.add_argument("--exclude-recent-days", type=int, default=9)
    parser.add_argument("--recent-month-days", type=int, default=20)
    parser.add_argument(
        "--peak-prior-search-gap",
        "--platform-exclude-before-peak-days",
        dest="peak_prior_search_gap",
        type=int,
        default=10,
    )
    parser.add_argument("--retest-age-days", type=int, default=40)
    parser.add_argument("--high-tolerance-pct", type=float, default=5.0)
    parser.add_argument("--max-drawdown-pct", type=float, default=50.0)
    parser.add_argument("--min-in-range-ratio-pct", type=float, default=90.0)
    parser.add_argument("--max-recent3-range-pct", type=float, default=7.0)
    parser.add_argument("--max-recent3-close-range-pct", type=float, default=3.0)
    parser.add_argument("--min-close-position-pct", type=float, default=60.0)
    parser.add_argument("--eligibility-lookback-days", type=int, default=60)
    parser.add_argument("--min-recent-final-signal-days", type=int, default=20)
    parser.add_argument("--secondary-eligibility-lookback-days", type=int, default=30)
    parser.add_argument("--min-secondary-recent-final-signal-days", type=int, default=5)
    parser.add_argument(
        "--candidate-pool",
        choices=["legacy", "is_base_stock"],
        default="legacy",
    )
    parser.add_argument("--bars-left", type=int, default=6)
    parser.add_argument("--bars-right", type=int, default=6)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    params = VcpParams(
        lookback_days=args.lookback_days,
        peak_exclude_recent_days=args.exclude_recent_days,
        recent_month_days=args.recent_month_days,
        peak_prior_search_gap=args.peak_prior_search_gap,
        retest_age_days=args.retest_age_days,
        high_tolerance=args.high_tolerance_pct / 100.0,
        max_drawdown=args.max_drawdown_pct / 100.0,
        min_in_range_ratio=args.min_in_range_ratio_pct / 100.0,
        max_recent3_range=args.max_recent3_range_pct / 100.0,
        max_recent3_close_range=args.max_recent3_close_range_pct / 100.0,
        min_close_position=args.min_close_position_pct / 100.0,
    )
    start, end, label = parse_window(args.month, args.date)
    diagnostics = scan_window(
        start,
        end,
        params,
        args.bars_left,
        args.bars_right,
        args.eligibility_lookback_days,
        args.min_recent_final_signal_days,
        args.secondary_eligibility_lookback_days,
        args.min_secondary_recent_final_signal_days,
        args.candidate_pool,
    )
    candidates = (
        diagnostics[diagnostics["combined_vcp"]].copy()
        if not diagnostics.empty
        else diagnostics
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    diagnostics_path = args.output_dir / f"{label}_enhanced_vcp_diagnostics_all.csv"
    candidates_path = args.output_dir / f"{label}_enhanced_vcp_candidates.csv"
    diagnostics.to_csv(diagnostics_path, index=False, encoding="utf-8-sig")
    candidates.to_csv(candidates_path, index=False, encoding="utf-8-sig")

    stock_pattern_available = STOCK_PATTERN_UTILS.exists()
    metadata = {
        "screen": "enhanced_vcp",
        "screen_version": 1,
        "status": "ok" if stock_pattern_available else "degraded",
        "as_of_date": label,
        "candidate_pool": args.candidate_pool,
        "eligibility": {
            "lookback_days": args.eligibility_lookback_days,
            "min_recent_final_signal_days": args.min_recent_final_signal_days,
            "secondary_lookback_days": args.secondary_eligibility_lookback_days,
            "min_secondary_recent_final_signal_days": args.min_secondary_recent_final_signal_days,
        },
        "active_engines": ["user_vcp"] + (["stock_pattern_vcpu"] if stock_pattern_available else []),
        "disabled_engines": [] if stock_pattern_available else ["stock_pattern_vcpu"],
        "candidate_count": int(len(candidates)),
        "diagnostic_count": int(len(diagnostics)),
        "error": None
        if stock_pattern_available
        else f"stock_pattern_dependency_missing: {STOCK_PATTERN_UTILS}",
        "candidates_file": candidates_path.name,
        "diagnostics_file": diagnostics_path.name,
    }
    metadata_path = args.output_dir / f"{label}_enhanced_vcp_metadata.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"window={start.date()}..{end.date()} eligible_rows={len(diagnostics)} "
        f"candidate_pool={args.candidate_pool} "
        f"candidates={len(candidates)} status={metadata['status']}"
    )
    if not candidates.empty:
        print(candidates["combined_source"].value_counts().to_string())
        show_cols = [
            "code",
            "name",
            "signal_date",
            "eligibility_reason",
            "recent_final_signal_days",
            "recent_final_signal_days_30",
            "combined_source",
            "current_close",
            "peak_date",
            "peak_high",
            "high_platform_search_end_date",
            "vcp_start_date",
            "vcp_start_high",
            "vcp_start_source",
            "vcp_bottom_date",
            "vcp_bottom",
            "drawdown_pct",
            "range3_pct",
            "close_range3_pct",
            "range5_pct",
            "range12_pct",
            "close_position_pct",
            "failures",
        ]
        print(candidates[show_cols].to_string(index=False))
    print(f"candidates={candidates_path}")
    print(f"diagnostics={diagnostics_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
