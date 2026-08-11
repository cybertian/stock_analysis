from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
OUTPUT_DIR = ROOT / "outputs" / "market_decision"
WINDOWS = {"2w": 10, "3w": 15}


def _latest_qualifying_run(
    values: list[bool],
    cutoff: int,
    min_run_days: int,
) -> tuple[int, int, int] | None:
    latest: tuple[int, int, int] | None = None
    start: int | None = None

    for index, value in enumerate(values[:cutoff]):
        if value and start is None:
            start = index
        if start is not None and (not value or index == cutoff - 1):
            end = index - 1 if not value else index
            run_days = end - start + 1
            if run_days >= min_run_days:
                latest = (start, end, run_days)
            start = None

    return latest


def screen_sparse_signals(
    signals: pd.DataFrame,
    max_recent_signal_days: int = 3,
    min_prior_streak_days: int = 5,
    max_prior_gap_days: int = 5,
    min_long_rps: float = 90.0,
) -> tuple[pd.Timestamp, pd.DataFrame, pd.DataFrame]:
    required = {"code", "date", "final_signal"}
    missing = required.difference(signals.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    work = signals.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["date"] = pd.to_datetime(work["date"])
    work["final_signal"] = work["final_signal"].fillna(False).astype(bool)
    work = work.sort_values(["code", "date"])

    trading_dates = pd.Index(sorted(work["date"].dropna().unique()))
    if len(trading_dates) < max(WINDOWS.values()) + min_prior_streak_days:
        raise ValueError("Insufficient trading dates for the requested windows.")

    signal_matrix = (
        work.pivot_table(
            index="code",
            columns="date",
            values="final_signal",
            aggfunc="max",
            fill_value=False,
        )
        .reindex(columns=trading_dates, fill_value=False)
        .astype(bool)
    )
    latest_rows = work.groupby("code", as_index=False).tail(1).set_index("code")
    latest_date = pd.Timestamp(trading_dates[-1])
    current_rows = work[work["date"].eq(latest_date)].set_index("code")

    detail_rows: list[dict[str, object]] = []
    for window, window_days in WINDOWS.items():
        window_start_index = len(trading_dates) - window_days
        for code, series in signal_matrix.iterrows():
            values = series.to_numpy(dtype=bool).tolist()
            recent_indexes = [
                index
                for index in range(window_start_index, len(trading_dates))
                if values[index]
            ]
            if len(recent_indexes) > max_recent_signal_days:
                continue

            prior_run = _latest_qualifying_run(
                values,
                cutoff=window_start_index,
                min_run_days=min_prior_streak_days,
            )
            if prior_run is None:
                continue

            run_start, run_end, run_days = prior_run
            gap_days = window_start_index - run_end - 1
            if gap_days > max_prior_gap_days:
                continue

            latest_row = latest_rows.loc[code]
            long_rps_values = pd.to_numeric(
                latest_row.reindex(["rps_50", "rps_120", "rps_250"]),
                errors="coerce",
            )
            if not long_rps_values.gt(min_long_rps).any():
                continue

            current_row = current_rows.loc[code] if code in current_rows.index else None
            detail_rows.append(
                {
                    "window": window,
                    "window_trading_days": window_days,
                    "window_start": pd.Timestamp(
                        trading_dates[window_start_index]
                    ),
                    "window_end": latest_date,
                    "code": code,
                    "market": latest_row.get("market", ""),
                    "name": latest_row.get("name", ""),
                    "recent_signal_days": len(recent_indexes),
                    "recent_signal_dates": "|".join(
                        pd.Timestamp(trading_dates[index]).date().isoformat()
                        for index in recent_indexes
                    ),
                    "prior_streak_start": pd.Timestamp(
                        trading_dates[run_start]
                    ),
                    "prior_streak_end": pd.Timestamp(trading_dates[run_end]),
                    "prior_streak_days": run_days,
                    "trading_days_from_streak_to_window": gap_days,
                    "current_final_signal": values[-1],
                    "current_signal_source": (
                        current_row.get("signal_source", "")
                        if current_row is not None
                        else ""
                    ),
                    "current_signal_score": (
                        current_row.get("signal_score", pd.NA)
                        if current_row is not None
                        else pd.NA
                    ),
                    "qfq_close": latest_row.get("qfq_close", pd.NA),
                    "rps_20": latest_row.get("rps_20", pd.NA),
                    "rps_30": latest_row.get("rps_30", pd.NA),
                    "rps_50": latest_row.get("rps_50", pd.NA),
                    "rps_120": latest_row.get("rps_120", pd.NA),
                    "rps_250": latest_row.get("rps_250", pd.NA),
                }
            )

    if not detail_rows:
        return latest_date, pd.DataFrame(), pd.DataFrame()

    details = pd.DataFrame(detail_rows)
    details = details.sort_values(
        [
            "window_trading_days",
            "recent_signal_days",
            "prior_streak_end",
            "prior_streak_days",
            "rps_30",
        ],
        ascending=[True, True, False, False, False],
    ).reset_index(drop=True)
    details.insert(0, "rank_in_window", details.groupby("window").cumcount() + 1)

    identity_columns = [
        "code",
        "market",
        "name",
        "current_final_signal",
        "current_signal_source",
        "current_signal_score",
        "qfq_close",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
    ]
    final = details[identity_columns].drop_duplicates("code").set_index("code")
    for window in WINDOWS:
        window_rows = details[details["window"].eq(window)].set_index("code")
        final[f"qualifies_{window}"] = final.index.isin(window_rows.index)
        for source, target in [
            ("recent_signal_days", f"recent_{window}_signal_days"),
            ("recent_signal_dates", f"recent_{window}_signal_dates"),
            ("prior_streak_start", f"prior_{window}_streak_start"),
            ("prior_streak_end", f"prior_{window}_streak_end"),
            ("prior_streak_days", f"prior_{window}_streak_days"),
            (
                "trading_days_from_streak_to_window",
                f"prior_{window}_gap_trading_days",
            ),
        ]:
            final[target] = window_rows[source]

    final["matched_windows"] = (
        final["qualifies_2w"].map({True: "2w", False: ""})
        + final["qualifies_3w"].map({True: "|3w", False: ""})
    ).str.strip("|")
    final = final.reset_index()
    final = final.sort_values(
        [
            "qualifies_3w",
            "recent_2w_signal_days",
            "prior_2w_streak_end",
            "prior_2w_streak_days",
            "rps_30",
        ],
        ascending=[False, True, False, False, False],
        na_position="last",
    ).reset_index(drop=True)
    final.insert(0, "rank", range(1, len(final) + 1))
    return latest_date, details, final


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Find stocks with no more than N final-signal days in the latest "
            "2/3 trading weeks and an earlier final-signal streak."
        )
    )
    parser.add_argument("--max-recent-signal-days", type=int, default=3)
    parser.add_argument("--min-prior-streak-days", type=int, default=5)
    parser.add_argument("--max-prior-gap-days", type=int, default=5)
    parser.add_argument("--min-long-rps", type=float, default=90.0)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    signals = pd.read_parquet(SIGNALS_PATH)
    latest_date, details, final = screen_sparse_signals(
        signals,
        max_recent_signal_days=args.max_recent_signal_days,
        min_prior_streak_days=args.min_prior_streak_days,
        max_prior_gap_days=args.max_prior_gap_days,
        min_long_rps=args.min_long_rps,
    )

    date_text = latest_date.date().isoformat()
    rps_suffix = f"_rps_gt_{args.min_long_rps:g}".replace(".", "_")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for window in WINDOWS:
        path = args.output_dir / (
            f"{date_text}_sparse_final_signal_after_streak"
            f"{rps_suffix}_{window}.csv"
        )
        details[details["window"].eq(window)].to_csv(
            path, index=False, encoding="utf-8-sig"
        )
        print(f"{window}_output={path}")

    final_path = args.output_dir / (
        f"{date_text}_sparse_final_signal_after_streak"
        f"{rps_suffix}_final.csv"
    )
    final.to_csv(final_path, index=False, encoding="utf-8-sig")
    print(
        f"latest_date={date_text} final={len(final)} "
        f"2w={int(final['qualifies_2w'].sum())} "
        f"3w={int(final['qualifies_3w'].sum())}"
    )
    print(f"final_output={final_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
