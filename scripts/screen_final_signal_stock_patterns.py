from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from typing import Callable

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
QFQ_DIR = ROOT / "data" / "daily_qfq"
OUTPUT_DIR = ROOT / "outputs" / "stock_patterns"
STOCK_PATTERN_UTILS = (
    ROOT / ".tmp_stock_pattern_src" / "stock-pattern-main" / "src" / "utils.py"
)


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


def to_stock_pattern_frame(qfq: pd.DataFrame) -> pd.DataFrame:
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


def parse_month(month: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    period = pd.Period(month, freq="M")
    return period.start_time, period.end_time


def pattern_functions(utils, mode: str) -> list[tuple[str, Callable]]:
    bullish = [
        ("FLAGU", utils.find_bullish_flag),
        ("VCPU", utils.find_bullish_vcp),
        ("DBOT", utils.find_double_bottom),
        ("HNSU", utils.find_reverse_hns),
        ("TRNG", utils.find_triangles),
        ("UPTL", utils.find_uptrend_line),
    ]
    bullish_harmonic = [
        ("ABCDU", utils.find_bullish_abcd),
        ("BATU", utils.find_bullish_bat),
        ("GARTU", utils.find_bullish_gartley),
        ("CRABU", utils.find_bullish_crab),
        ("BFLYU", utils.find_bullish_butterfly),
    ]
    bearish = [
        ("FLAGD", utils.find_bearish_flag),
        ("VCPD", utils.find_bearish_vcp),
        ("DTOP", utils.find_double_top),
        ("HNSD", utils.find_hns),
        ("DNTL", utils.find_downtrend_line),
    ]
    bearish_harmonic = [
        ("ABCDD", utils.find_bearish_abcd),
        ("BATD", utils.find_bearish_bat),
        ("GARTD", utils.find_bearish_gartley),
        ("CRABD", utils.find_bearish_crab),
        ("BFLYD", utils.find_bearish_butterfly),
    ]
    if mode == "bullish":
        return bullish
    if mode == "bullish_harmonic":
        return bullish_harmonic
    if mode == "bullish_all":
        return bullish + bullish_harmonic
    if mode == "all":
        return bullish + bullish_harmonic + bearish + bearish_harmonic
    raise ValueError(f"Unsupported mode: {mode}")


def scan_window(
    start: pd.Timestamp,
    end: pd.Timestamp,
    mode: str,
    bars_left: int,
    bars_right: int,
) -> pd.DataFrame:
    utils = load_stock_pattern_utils()
    fns = pattern_functions(utils, mode)

    signals = pd.read_parquet(
        SIGNALS_PATH,
        columns=[
            "code",
            "market",
            "name",
            "date",
            "final_signal",
            "signal_source",
            "signal_score",
            "rps_20",
            "rps_30",
            "rps_50",
        ],
    )
    signals["code"] = signals["code"].astype(str).str.zfill(6)
    signals["date"] = pd.to_datetime(signals["date"])
    signal_hits = signals[
        signals["date"].between(start, end)
        & signals["final_signal"].fillna(False).astype(bool)
    ].copy()

    rows: list[dict[str, object]] = []
    for code, stock_signals in signal_hits.groupby("code", sort=True):
        qfq_path = QFQ_DIR / f"{code}.parquet"
        if not qfq_path.exists():
            continue
        price = to_stock_pattern_frame(pd.read_parquet(qfq_path))
        if price.empty:
            continue
        stock_signals = stock_signals.sort_values("date")
        for signal in stock_signals.itertuples(index=False):
            signal_date = pd.Timestamp(signal.date)
            history = price.loc[:signal_date].tail(360)
            if len(history) < 60:
                continue
            pivots = utils.get_max_min(
                history, barsLeft=bars_left, barsRight=bars_right
            )
            if pivots.empty:
                continue
            for expected_pattern, fn in fns:
                try:
                    result = fn(code, history, pivots, {})
                except Exception:
                    continue
                if not result:
                    continue
                pattern = result.get("pattern", expected_pattern)
                alt_name = result.get("alt_name", "")
                points = result.get("points", {})
                rows.append(
                    {
                        "code": code,
                        "market": signal.market,
                        "name": signal.name,
                        "signal_date": signal_date.date().isoformat(),
                        "signal_source": signal.signal_source,
                        "signal_score": signal.signal_score,
                        "rps_20": signal.rps_20,
                        "rps_30": signal.rps_30,
                        "rps_50": signal.rps_50,
                        "pattern": pattern,
                        "alt_name": alt_name,
                        "pattern_start": pd.Timestamp(result["start"])
                        .date()
                        .isoformat(),
                        "pattern_end": pd.Timestamp(result["end"]).date().isoformat(),
                        "close": float(history["Close"].iloc[-1]),
                        "point_labels": "|".join(points.keys()),
                    }
                )
    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows).drop_duplicates(
        ["code", "signal_date", "pattern", "alt_name", "pattern_start"]
    )
    return out.sort_values(["signal_date", "code", "pattern"]).reset_index(drop=True)


def scan_month(month: str, mode: str, bars_left: int, bars_right: int) -> pd.DataFrame:
    start, end = parse_month(month)
    return scan_window(start, end, mode, bars_left, bars_right)


def latest_signal_date() -> pd.Timestamp:
    signals = pd.read_parquet(SIGNALS_PATH, columns=["date"])
    return pd.Timestamp(pd.to_datetime(signals["date"]).max())


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan stock-pattern shapes on historical final_signal stock dates."
    )
    parser.add_argument("--month", default="2025-12")
    parser.add_argument(
        "--date",
        default=None,
        help="Exact signal date to scan, or 'latest'. Overrides --month when set.",
    )
    parser.add_argument(
        "--mode",
        default="bullish_all",
        choices=["bullish", "bullish_harmonic", "bullish_all", "all"],
    )
    parser.add_argument("--bars-left", type=int, default=6)
    parser.add_argument("--bars-right", type=int, default=6)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    if args.date:
        target_date = latest_signal_date() if args.date == "latest" else pd.Timestamp(args.date)
        result = scan_window(
            target_date,
            target_date,
            args.mode,
            args.bars_left,
            args.bars_right,
        )
        label = target_date.date().isoformat()
    else:
        result = scan_month(args.month, args.mode, args.bars_left, args.bars_right)
        label = args.month
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = args.output or OUTPUT_DIR / f"{label}_{args.mode}_patterns.csv"
    result.to_csv(output, index=False, encoding="utf-8-sig")

    print(
        f"window={label} mode={args.mode} "
        f"rows={len(result)} stocks={result['code'].nunique() if not result.empty else 0}"
    )
    if not result.empty:
        print("pattern_counts")
        print(result["pattern"].value_counts().to_string())
        print("stock_counts")
        print(
            result.groupby(["code", "name"], as_index=False)
            .agg(
                first_signal_date=("signal_date", "min"),
                patterns=("pattern", lambda values: "|".join(sorted(set(values)))),
                hits=("pattern", "size"),
            )
            .sort_values(["hits", "first_signal_date", "code"], ascending=[False, True, True])
            .head(50)
            .to_string(index=False)
        )
    print(f"output={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
