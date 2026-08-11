from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SIGNALS_PATH = ROOT / "data" / "analysis" / "stock_daily_signals.parquet"
GROUP_FACTORS_PATH = ROOT / "data" / "groups" / "latest_group_factors.parquet"
GROUP_MEMBERS_PATH = ROOT / "data" / "groups" / "group_members.parquet"
OUTPUT_DIR = ROOT / "outputs"


def _add_forward_returns(signals: pd.DataFrame, horizons: list[int]) -> pd.DataFrame:
    out = signals.sort_values(["code", "date"]).copy()
    for horizon in horizons:
        out[f"fwd_{horizon}d"] = out.groupby("code")["qfq_close"].shift(-horizon) / out["qfq_close"] - 1.0
    return out


def _summarize(df: pd.DataFrame, name: str, horizons: list[int]) -> dict[str, object]:
    row: dict[str, object] = {
        "name": name,
        "rows": int(len(df)),
        "dates": int(df["date"].nunique()) if not df.empty else 0,
    }
    if not df.empty and df["date"].nunique():
        row["avg_candidates_per_day"] = round(len(df) / df["date"].nunique(), 2)
    else:
        row["avg_candidates_per_day"] = 0.0

    for horizon in horizons:
        col = f"fwd_{horizon}d"
        valid = df.dropna(subset=[col])
        if valid.empty:
            row[f"{horizon}d_mean_pct"] = pd.NA
            row[f"{horizon}d_median_pct"] = pd.NA
            row[f"{horizon}d_win_pct"] = pd.NA
            row[f"{horizon}d_daily_port_mean_pct"] = pd.NA
            row[f"{horizon}d_daily_win_pct"] = pd.NA
            continue
        daily = valid.groupby("date")[col].mean()
        row[f"{horizon}d_mean_pct"] = round(valid[col].mean() * 100.0, 2)
        row[f"{horizon}d_median_pct"] = round(valid[col].median() * 100.0, 2)
        row[f"{horizon}d_win_pct"] = round((valid[col] > 0).mean() * 100.0, 2)
        row[f"{horizon}d_daily_port_mean_pct"] = round(daily.mean() * 100.0, 2)
        row[f"{horizon}d_daily_win_pct"] = round((daily > 0).mean() * 100.0, 2)
    return row


def _condition_table(signals: pd.DataFrame) -> dict[str, pd.Series]:
    daily_score_pct = signals.groupby("date")["signal_score"].rank(pct=True)
    return {
        "final_all": signals["final_signal"].fillna(False),
        "both_QSXG_MRGC": signals["signal_source"].eq("QSXG|MRGC"),
        "QSXG_any": signals["signal_source"].str.contains("QSXG", na=False),
        "MRGC_only": signals["signal_source"].eq("MRGC"),
        "dd20_le12": signals["dd_20"] <= 0.12,
        "turnover_lt10": signals["turnover_rate"] < 10,
        "turnover_2_12": (signals["turnover_rate"] >= 2) & (signals["turnover_rate"] <= 12),
        "adr5_lt_adr10": signals["adr5"] < signals["adr10"],
        "score_top30_daily": daily_score_pct >= 0.70,
        "score_top20_daily": daily_score_pct >= 0.80,
        "both_or_dd20_le12": signals["signal_source"].eq("QSXG|MRGC") | (signals["dd_20"] <= 0.12),
        "risk_tight": (signals["dd_20"] <= 0.12) & (signals["turnover_rate"] < 10),
        "core_refined": signals["signal_source"].eq("QSXG|MRGC")
        | ((signals["dd_20"] <= 0.12) & (signals["turnover_rate"] < 10)),
    }


def _latest_with_group_strength(latest: pd.DataFrame) -> pd.DataFrame:
    if not GROUP_FACTORS_PATH.exists() or not GROUP_MEMBERS_PATH.exists():
        latest["best_group_rps20"] = pd.NA
        latest["best_group_rps50"] = pd.NA
        latest["best_group_name"] = ""
        return latest

    groups = pd.read_parquet(
        GROUP_FACTORS_PATH,
        columns=["group_code", "group_name", "group_type", "rps_20", "rps_50"],
    )
    members = pd.read_parquet(
        GROUP_MEMBERS_PATH,
        columns=["group_code", "component_code"],
    ).rename(columns={"component_code": "code"})

    member_groups = members.merge(groups, on="group_code", how="left")
    member_groups["group_strength"] = member_groups[["rps_20", "rps_50"]].max(axis=1)
    best_idx = member_groups.groupby("code")["group_strength"].idxmax()
    best = member_groups.loc[best_idx, ["code", "group_name", "rps_20", "rps_50"]].rename(
        columns={
            "group_name": "best_group_name",
            "rps_20": "best_group_rps20",
            "rps_50": "best_group_rps50",
        }
    )
    return latest.merge(best, on="code", how="left")


def run() -> tuple[pd.DataFrame, pd.DataFrame]:
    horizons = [3, 5, 10, 20]
    signals = pd.read_parquet(SIGNALS_PATH)
    signals["date"] = pd.to_datetime(signals["date"])
    signals = _add_forward_returns(signals, horizons)

    completed = signals.dropna(subset=["fwd_10d"]).copy()
    final = completed[completed["final_signal"].fillna(False)].copy()
    base = completed[completed["is_base_stock"].fillna(False)].copy()

    rows = [_summarize(base, "base_all", horizons)]
    conditions = _condition_table(final)
    for name, mask in conditions.items():
        rows.append(_summarize(final[mask.fillna(False)], name, horizons))
    summary = pd.DataFrame(rows)

    latest_date = signals["date"].max()
    latest = signals[(signals["date"] == latest_date) & signals["final_signal"].fillna(False)].copy()
    latest = _latest_with_group_strength(latest)
    latest["refined_core"] = latest["signal_source"].eq("QSXG|MRGC") | (
        (latest["dd_20"] <= 0.12) & (latest["turnover_rate"] < 10)
    )
    latest["refined_watch"] = latest["refined_core"] | (
        (latest["best_group_rps20"] >= 90) & (latest["dd_20"] <= 0.22)
    )
    latest = latest.sort_values(
        ["refined_core", "refined_watch", "signal_score", "best_group_rps20"],
        ascending=[False, False, False, False],
    )

    OUTPUT_DIR.mkdir(exist_ok=True)
    summary.to_csv(OUTPUT_DIR / "signal_refinement_backtest.csv", index=False, encoding="utf-8-sig")
    latest_cols = [
        "date",
        "code",
        "name",
        "signal_source",
        "refined_core",
        "refined_watch",
        "signal_score",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "dd_20",
        "dd_120",
        "adr5",
        "adr10",
        "turnover_rate",
        "best_group_name",
        "best_group_rps20",
        "best_group_rps50",
    ]
    latest[[col for col in latest_cols if col in latest.columns]].to_csv(
        OUTPUT_DIR / "latest_refined_signals.csv",
        index=False,
        encoding="utf-8-sig",
    )
    return summary, latest


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest second-stage filters for latest final signals.")
    parser.add_argument("--top", type=int, default=20, help="Rows of the latest refined list to print.")
    args = parser.parse_args()

    summary, latest = run()
    show_cols = [
        "name",
        "rows",
        "dates",
        "avg_candidates_per_day",
        "10d_mean_pct",
        "10d_median_pct",
        "10d_win_pct",
        "10d_daily_port_mean_pct",
        "10d_daily_win_pct",
        "20d_daily_port_mean_pct",
    ]
    print(summary[show_cols].to_string(index=False))
    print()
    print(
        "latest_date=",
        latest["date"].max().date() if not latest.empty else "",
        "final=",
        len(latest),
        "refined_core=",
        int(latest["refined_core"].sum()) if not latest.empty else 0,
        "refined_watch=",
        int(latest["refined_watch"].sum()) if not latest.empty else 0,
    )
    latest_show_cols = [
        "code",
        "name",
        "signal_source",
        "refined_core",
        "refined_watch",
        "signal_score",
        "dd_20",
        "turnover_rate",
        "best_group_name",
        "best_group_rps20",
    ]
    print(latest[latest_show_cols].head(args.top).to_string(index=False))


if __name__ == "__main__":
    main()
