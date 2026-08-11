from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import font_manager
from matplotlib.patches import Rectangle


ROOT = Path(__file__).resolve().parents[1]
QFQ_DIR = ROOT / "data" / "daily_qfq"
STOCK_PATTERN_UTILS = (
    ROOT / ".tmp_stock_pattern_src" / "stock-pattern-main" / "src" / "utils.py"
)
DEFAULT_INPUT = (
    ROOT
    / "outputs"
    / "stock_patterns"
    / "2025-12_bullish_all_patterns_with_forward.csv"
)
DEFAULT_OUTPUT_DIR = ROOT / "outputs" / "stock_patterns" / "plots_2025-12_bullish_all"


def configure_font() -> None:
    for candidate in [
        Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
    ]:
        if candidate.exists():
            font_manager.fontManager.addfont(str(candidate))
            name = font_manager.FontProperties(fname=str(candidate)).get_name()
            plt.rcParams["font.family"] = name
            plt.rcParams["font.sans-serif"] = [name]
            break
    plt.rcParams["axes.unicode_minus"] = False


def load_stock_pattern_utils():
    spec = importlib.util.spec_from_file_location(
        "stock_pattern_utils", STOCK_PATTERN_UTILS
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {STOCK_PATTERN_UTILS}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pattern_function(utils, pattern: str):
    mapping = {
        "FLAGU": utils.find_bullish_flag,
        "VCPU": utils.find_bullish_vcp,
        "DBOT": utils.find_double_bottom,
        "HNSU": utils.find_reverse_hns,
        "TRNG": utils.find_triangles,
        "UPTL": utils.find_uptrend_line,
        "ABCDU": utils.find_bullish_abcd,
        "BATU": utils.find_bullish_bat,
        "GARTU": utils.find_bullish_gartley,
        "CRABU": utils.find_bullish_crab,
        "BFLYU": utils.find_bullish_butterfly,
        "FLAGD": utils.find_bearish_flag,
        "VCPD": utils.find_bearish_vcp,
        "DTOP": utils.find_double_top,
        "HNSD": utils.find_hns,
        "DNTL": utils.find_downtrend_line,
        "ABCDD": utils.find_bearish_abcd,
        "BATD": utils.find_bearish_bat,
        "GARTD": utils.find_bearish_gartley,
        "CRABD": utils.find_bearish_crab,
        "BFLYD": utils.find_bearish_butterfly,
    }
    return mapping[pattern]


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


def point_kind(df: pd.DataFrame, ts: pd.Timestamp, y: float) -> str:
    if ts not in df.index:
        return "point"
    row = df.loc[ts]
    checks = [
        ("High", abs(float(row["High"]) - y)),
        ("Low", abs(float(row["Low"]) - y)),
        ("Close", abs(float(row["Close"]) - y)),
        ("Open", abs(float(row["Open"]) - y)),
    ]
    checks.sort(key=lambda item: item[1])
    return checks[0][0] if checks[0][1] <= 0.03 else "Level"


def point_to_timestamp_value(value) -> tuple[pd.Timestamp, float]:
    ts, y = value
    return pd.Timestamp(ts), float(y)


def plot_hit(
    code: str,
    name: str,
    signal_date: pd.Timestamp,
    pattern: str,
    result: dict,
    full_history: pd.DataFrame,
    output_path: Path,
) -> None:
    start = pd.Timestamp(result["start"])
    end = pd.Timestamp(result["end"])
    start_pos = max(0, full_history.index.get_loc(start) - 18)
    end_pos = min(len(full_history) - 1, full_history.index.get_loc(end) + 8)
    df = full_history.iloc[start_pos : end_pos + 1].copy()
    x_lookup = {ts: i for i, ts in enumerate(df.index)}

    fig, (ax, axv) = plt.subplots(
        2,
        1,
        figsize=(13.5, 7.5),
        sharex=True,
        gridspec_kw={"height_ratios": [4, 1]},
    )
    fig.patch.set_facecolor("#fbfbfd")
    for axis in (ax, axv):
        axis.set_facecolor("#ffffff")

    for i, row in enumerate(df.itertuples()):
        color = "#d62728" if row.Close >= row.Open else "#1f77b4"
        ax.vlines(i, row.Low, row.High, color=color, linewidth=1.0)
        lower = min(row.Open, row.Close)
        height = abs(row.Close - row.Open)
        if height < 0.02:
            ax.hlines(row.Close, i - 0.32, i + 0.32, color=color, linewidth=1.2)
        else:
            ax.add_patch(
                Rectangle(
                    (i - 0.32, lower),
                    0.64,
                    height,
                    facecolor=color,
                    edgecolor=color,
                    linewidth=0.7,
                    alpha=0.88,
                )
            )
        axv.bar(i, row.Volume, color=color, width=0.65, alpha=0.75)

    for window, color in [(9, "#e3a008"), (21, "#2ca02c"), (50, "#6366f1")]:
        ma = full_history["Close"].rolling(window).mean().reindex(df.index)
        ax.plot(range(len(df)), ma, color=color, linewidth=1.0, label=f"MA{window}")

    points = result.get("points", {})
    path_x = []
    path_y = []
    for label, raw in points.items():
        ts, y = point_to_timestamp_value(raw)
        if ts not in x_lookup:
            continue
        x = x_lookup[ts]
        kind = point_kind(full_history, ts, y)
        path_x.append(x)
        path_y.append(y)
        ax.scatter(
            x,
            y,
            s=85,
            color="#ffbf00",
            edgecolor="#1f2430",
            linewidth=0.9,
            zorder=5,
        )
        offset_y = 18 if kind in {"Low", "Close"} else -22
        ax.annotate(
            f"{label}\n{kind}\n{ts.date()}\n{y:.2f}",
            xy=(x, y),
            xytext=(0, offset_y),
            textcoords="offset points",
            ha="center",
            va="center",
            fontsize=8,
            bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#8a8f98", alpha=0.95),
            arrowprops=dict(arrowstyle="->", color="#4b5563", lw=0.8),
        )

    if len(path_x) >= 2:
        ax.plot(
            path_x,
            path_y,
            color="#6f42c1",
            linestyle="--",
            linewidth=1.1,
            alpha=0.8,
            label="pattern points",
        )

    extra_points = result.get("extra_points", {})
    for label, raw in extra_points.items():
        try:
            ts, y = point_to_timestamp_value(raw)
        except Exception:
            continue
        if ts not in x_lookup:
            continue
        ax.axhline(y, color="#9ca3af", linestyle=":", linewidth=0.8, alpha=0.7)

    title_name = name if pd.notna(name) else ""
    alt_name = result.get("alt_name", "")
    ax.set_title(
        f"{code} {title_name} {pattern} {alt_name} signal={signal_date.date()}",
        fontsize=13,
        weight="semibold",
    )
    ax.set_ylabel("QFQ price")
    ax.grid(True, color="#e5e7eb", linewidth=0.8, alpha=0.8)
    ax.legend(loc="best", frameon=False, fontsize=9)
    axv.set_ylabel("Volume")
    axv.grid(True, axis="y", color="#e5e7eb", linewidth=0.8, alpha=0.8)

    step = max(1, len(df) // 9)
    ticks = list(range(0, len(df), step))
    if len(df) - 1 not in ticks:
        ticks.append(len(df) - 1)
    axv.set_xticks(ticks)
    axv.set_xticklabels([df.index[i].strftime("%m-%d") for i in ticks])

    fig.tight_layout()
    fig.savefig(output_path, dpi=170, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description="Plot stock-pattern hit charts.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--bars-left", type=int, default=6)
    parser.add_argument("--bars-right", type=int, default=6)
    args = parser.parse_args()

    configure_font()
    utils = load_stock_pattern_utils()
    hits = pd.read_csv(args.input, dtype={"code": str})
    hits["code"] = hits["code"].str.zfill(6)
    hits["signal_date"] = pd.to_datetime(hits["signal_date"])
    args.output_dir.mkdir(parents=True, exist_ok=True)

    manifest = []
    cache: dict[str, pd.DataFrame] = {}
    for idx, row in hits.reset_index(drop=True).iterrows():
        code = row["code"]
        if code not in cache:
            cache[code] = to_pattern_frame(pd.read_parquet(QFQ_DIR / f"{code}.parquet"))
        history = cache[code].loc[: row["signal_date"]].tail(360)
        pivots = utils.get_max_min(
            history, barsLeft=args.bars_left, barsRight=args.bars_right
        )
        fn = pattern_function(utils, row["pattern"])
        result = fn(code, history, pivots, {})
        if not result:
            manifest.append(
                {
                    "row": idx + 1,
                    "code": code,
                    "name": row.get("name", ""),
                    "signal_date": row["signal_date"].date().isoformat(),
                    "pattern": row["pattern"],
                    "status": "missing_on_recompute",
                    "png": "",
                }
            )
            continue
        output_path = (
            args.output_dir
            / f"{idx + 1:03d}_{code}_{row['signal_date'].date()}_{row['pattern']}.png"
        )
        plot_hit(
            code=code,
            name=row.get("name", ""),
            signal_date=row["signal_date"],
            pattern=row["pattern"],
            result=result,
            full_history=history,
            output_path=output_path,
        )
        manifest.append(
            {
                "row": idx + 1,
                "code": code,
                "name": row.get("name", ""),
                "signal_date": row["signal_date"].date().isoformat(),
                "pattern": row["pattern"],
                "alt_name": result.get("alt_name", ""),
                "status": "plotted",
                "png": str(output_path),
            }
        )

    manifest_df = pd.DataFrame(manifest)
    manifest_path = args.output_dir / "manifest.csv"
    manifest_df.to_csv(manifest_path, index=False, encoding="utf-8-sig")
    print(
        f"input_rows={len(hits)} plotted={(manifest_df['status'] == 'plotted').sum()} "
        f"missing={(manifest_df['status'] != 'plotted').sum()}"
    )
    print(f"output_dir={args.output_dir}")
    print(f"manifest={manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
