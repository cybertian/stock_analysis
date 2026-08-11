from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Rectangle


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "daily_qfq"
OUTPUT_DIR = ROOT / "outputs" / "charts"

TOKENS = {
    "surface": "#FCFCFD",
    "panel": "#FFFFFF",
    "ink": "#1F2430",
    "muted": "#6F768A",
    "grid": "#E6E8F0",
    "axis": "#D7DBE7",
    "blue": "#5477C4",
    "blue_dark": "#2E4780",
    "up": "#CC6F47",
    "down": "#71B436",
    "volume_up": "#FFBDA1",
    "volume_down": "#BEEB96",
}


def calculate_anchored_vwap(
    frame: pd.DataFrame,
    anchor_date: pd.Timestamp,
) -> pd.DataFrame:
    work = frame.sort_values("date").copy()
    work["date"] = pd.to_datetime(work["date"])
    anchored = work[work["date"].ge(anchor_date)].copy()
    if anchored.empty or anchored["date"].iloc[0] != anchor_date:
        raise ValueError(f"Anchor date {anchor_date.date()} is not a trading date.")

    shares = anchored["volume"] * 100.0
    adjustment_factor = anchored["qfq_close"] / anchored["raw_close"]
    anchored["daily_vwap"] = (
        anchored["amount"] / shares * adjustment_factor
    )
    anchored["avwap"] = (
        (anchored["amount"] * adjustment_factor).cumsum()
        / shares.cumsum()
    )
    return anchored


def plot_chart(
    frame: pd.DataFrame,
    anchored: pd.DataFrame,
    code: str,
    name: str,
    anchor_date: pd.Timestamp,
    pre_anchor_days: int,
    ma_windows: tuple[int, ...],
    output_path: Path,
) -> None:
    anchor_position = frame.index[frame["date"].eq(anchor_date)]
    if anchor_position.empty:
        raise ValueError("Anchor date is missing from the source data.")
    anchor_index = int(anchor_position[0])
    display = frame.iloc[max(0, anchor_index - pre_anchor_days) :].copy()
    display = display.reset_index(drop=True)
    for window in ma_windows:
        full_ma = frame["qfq_close"].rolling(window, min_periods=window).mean()
        display[f"ma{window}"] = full_ma.iloc[
            max(0, anchor_index - pre_anchor_days) :
        ].to_numpy()
    anchored_plot = display.merge(
        anchored[["date", "avwap"]], on="date", how="left"
    )

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": [
                "Microsoft YaHei",
                "SimHei",
                "Segoe UI",
                "DejaVu Sans",
            ],
            "axes.unicode_minus": False,
        }
    )
    fig = plt.figure(figsize=(14, 8.5), facecolor=TOKENS["surface"])
    grid = fig.add_gridspec(5, 1, hspace=0.06)
    ax = fig.add_subplot(grid[:4, 0])
    volume_ax = fig.add_subplot(grid[4, 0], sharex=ax)
    for axis in (ax, volume_ax):
        axis.set_facecolor(TOKENS["panel"])
        axis.spines["top"].set_visible(False)
        axis.spines["right"].set_visible(False)
        axis.spines["left"].set_color(TOKENS["axis"])
        axis.spines["bottom"].set_color(TOKENS["axis"])
        axis.tick_params(colors=TOKENS["muted"], labelsize=9, length=0)
        axis.grid(axis="y", color=TOKENS["grid"], linewidth=0.8, linestyle=":")

    x = np.arange(len(display))
    up = display["qfq_close"].ge(display["qfq_open"])
    colors = np.where(up, TOKENS["up"], TOKENS["down"])
    volume_colors = np.where(up, TOKENS["volume_up"], TOKENS["volume_down"])

    candle_width = 0.62
    for index, row in display.iterrows():
        color = colors[index]
        ax.vlines(
            index,
            row["qfq_low"],
            row["qfq_high"],
            color=color,
            linewidth=1.0,
            zorder=2,
        )
        body_low = min(row["qfq_open"], row["qfq_close"])
        body_height = abs(row["qfq_close"] - row["qfq_open"])
        if body_height == 0:
            ax.hlines(
                row["qfq_close"],
                index - candle_width / 2,
                index + candle_width / 2,
                color=color,
                linewidth=1.0,
                zorder=3,
            )
        else:
            ax.add_patch(
                Rectangle(
                    (index - candle_width / 2, body_low),
                    candle_width,
                    body_height,
                    facecolor=color,
                    edgecolor=color,
                    linewidth=0.8,
                    zorder=3,
                )
            )

    avwap_mask = anchored_plot["avwap"].notna()
    ax.plot(
        x[avwap_mask],
        anchored_plot.loc[avwap_mask, "avwap"],
        color=TOKENS["blue"],
        linewidth=2.0,
        label=f"AVWAP（锚定于{anchor_date.date()}）",
        zorder=4,
    )
    ma_styles = [
        ("#B8A037", "--"),
        ("#8A3A6F", "-."),
        ("#386411", ":"),
    ]
    for index, window in enumerate(ma_windows):
        color, linestyle = ma_styles[index % len(ma_styles)]
        ax.plot(
            x,
            display[f"ma{window}"],
            color=color,
            linewidth=1.4,
            linestyle=linestyle,
            label=f"MA{window}",
            zorder=3.7,
        )

    display_anchor_index = int(
        display.index[display["date"].eq(anchor_date)][0]
    )
    ax.axvline(
        display_anchor_index,
        color=TOKENS["ink"],
        linewidth=1.0,
        linestyle=":",
        zorder=1,
    )
    ax.annotate(
        f"锚点 {anchor_date.strftime('%m-%d')}",
        xy=(
            display_anchor_index,
            display.loc[display_anchor_index, "qfq_high"],
        ),
        xytext=(12, -28),
        textcoords="offset points",
        fontsize=9,
        color=TOKENS["ink"],
        va="top",
        arrowprops={
            "arrowstyle": "-",
            "color": TOKENS["muted"],
            "linewidth": 0.8,
        },
    )

    latest = anchored.iloc[-1]
    latest_x = len(display) - 1
    ax.scatter(
        latest_x,
        latest["avwap"],
        s=34,
        facecolor=TOKENS["panel"],
        edgecolor=TOKENS["blue_dark"],
        linewidth=1.2,
        zorder=5,
    )
    ax.annotate(
        (
            f"最新收盘 {latest['qfq_close']:.2f}\n"
            f"AVWAP {latest['avwap']:.2f}\n"
            f"偏离 {(latest['qfq_close'] / latest['avwap'] - 1) * 100:+.2f}%"
        ),
        xy=(latest_x, latest["avwap"]),
        xytext=(-100, 22),
        textcoords="offset points",
        fontsize=9,
        color=TOKENS["ink"],
        bbox={
            "boxstyle": "round,pad=0.4",
            "facecolor": TOKENS["panel"],
            "edgecolor": TOKENS["axis"],
            "linewidth": 0.8,
        },
        arrowprops={
            "arrowstyle": "-",
            "color": TOKENS["blue_dark"],
            "linewidth": 0.8,
        },
    )

    volume_ax.bar(
        x,
        display["volume"],
        width=candle_width,
        color=volume_colors,
        edgecolor="none",
    )
    volume_ax.set_ylabel("成交量（手）", color=TOKENS["muted"], fontsize=9)
    ax.set_ylabel("前复权价格（元）", color=TOKENS["muted"], fontsize=9)
    ax.legend(loc="upper left", frameon=False, fontsize=9)

    tick_count = min(8, len(display))
    tick_indexes = np.unique(
        np.linspace(0, len(display) - 1, tick_count, dtype=int)
    )
    volume_ax.set_xticks(tick_indexes)
    volume_ax.set_xticklabels(
        [
            display.loc[index, "date"].strftime("%m-%d")
            for index in tick_indexes
        ]
    )
    plt.setp(ax.get_xticklabels(), visible=False)

    title = f"{name}（{code}）锚定VWAP日K图"
    subtitle = (
        f"锚点：{anchor_date.date()}；AVWAP = 累计成交额 ÷ 累计成交股数；"
        f"数据截至 {latest['date'].date()}"
    )
    fig.text(
        0.08,
        0.97,
        title,
        ha="left",
        va="top",
        fontsize=16,
        fontweight="semibold",
        color=TOKENS["ink"],
    )
    fig.text(
        0.08,
        0.935,
        subtitle,
        ha="left",
        va="top",
        fontsize=10,
        color=TOKENS["muted"],
    )
    fig.text(
        0.08,
        0.025,
        "注：红色为上涨K线，绿色为下跌K线；价格使用本地前复权日线。",
        ha="left",
        va="bottom",
        fontsize=8.5,
        color=TOKENS["muted"],
    )
    fig.subplots_adjust(left=0.08, right=0.96, top=0.89, bottom=0.09)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description="Plot an anchored VWAP K-line chart.")
    parser.add_argument("--code", default="002192")
    parser.add_argument("--name", default="融捷股份")
    parser.add_argument("--anchor-date", default="2026-05-06")
    parser.add_argument("--pre-anchor-days", type=int, default=20)
    parser.add_argument("--ma-windows", type=int, nargs="*", default=[])
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    code = str(args.code).zfill(6)
    anchor_date = pd.Timestamp(args.anchor_date)
    source_path = DATA_DIR / f"{code}.parquet"
    frame = pd.read_parquet(source_path).sort_values("date").reset_index(drop=True)
    frame["date"] = pd.to_datetime(frame["date"])
    anchored = calculate_anchored_vwap(frame, anchor_date)

    date_text = anchor_date.date().isoformat()
    png_path = args.output_dir / f"{code}_avwap_anchor_{date_text}.png"
    csv_path = args.output_dir / f"{code}_avwap_anchor_{date_text}.csv"
    plot_chart(
        frame,
        anchored,
        code=code,
        name=args.name,
        anchor_date=anchor_date,
        pre_anchor_days=args.pre_anchor_days,
        ma_windows=tuple(args.ma_windows),
        output_path=png_path,
    )
    for window in args.ma_windows:
        frame[f"ma{window}"] = frame["qfq_close"].rolling(
            window, min_periods=window
        ).mean()
    ma_columns = [f"ma{window}" for window in args.ma_windows]
    anchored = anchored.merge(
        frame[["date", *ma_columns]], on="date", how="left"
    )
    anchored[
        [
            "code",
            "market",
            "date",
            "qfq_open",
            "qfq_high",
            "qfq_low",
            "qfq_close",
            "amount",
            "volume",
            "daily_vwap",
            "avwap",
            *ma_columns,
        ]
    ].to_csv(csv_path, index=False, encoding="utf-8-sig")

    latest = anchored.iloc[-1]
    print(f"anchor_date={anchor_date.date()} latest_date={latest['date'].date()}")
    print(
        f"anchor_close={anchored.iloc[0]['qfq_close']:.2f} "
        f"latest_close={latest['qfq_close']:.2f} "
        f"latest_avwap={latest['avwap']:.2f} "
        f"deviation_pct={(latest['qfq_close'] / latest['avwap'] - 1) * 100:.2f}"
    )
    print(f"png={png_path.resolve()}")
    print(f"csv={csv_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
