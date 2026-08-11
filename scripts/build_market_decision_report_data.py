from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.group_momentum_report import (
    attach_group_signals,
    build_final_signals,
    build_group_momentum,
)


OUTPUT_DIR = ROOT / "outputs" / "market_decision"
ANALYSIS_GROUP_TYPES = ("industry", "concept")
ETF_GROUP_TYPES = ("etf",)
STATUS_LABELS = {
    0: "向上反转",
    1: "延续走强",
    2: "向下反转",
    3: "走弱",
    4: "震荡/中性",
}


def clean_rows(frame: pd.DataFrame, columns: list[str], limit: int) -> list[dict[str, object]]:
    if frame.empty:
        return []
    output = frame[columns].head(limit).copy()
    numeric = output.select_dtypes(include="number").columns
    output[numeric] = output[numeric].round(2)
    return output.astype(object).where(pd.notna(output), None).to_dict("records")


def _status_rows(frame: pd.DataFrame, return_column: str) -> list[dict[str, object]]:
    rows = []
    for status_order, label in STATUS_LABELS.items():
        group = frame[frame["status_order"] == status_order]
        rows.append(
            {
                "momentum_status": label,
                "sector_count": int(len(group)),
                "sector_share_pct": round(len(group) / len(frame) * 100.0, 2),
                "median_period_pct": round(float(group[return_column].median()), 2),
                "median_ret20_pct": round(float(group["ret_20_pct"].median()), 2),
            }
        )
    return rows


def main() -> None:
    factors = pd.read_parquet(ROOT / "data/groups/group_daily_factors.parquet")
    factors["group_code"] = factors["group_code"].astype(str)
    factors["date"] = pd.to_datetime(factors["date"])
    factors = factors.sort_values(["group_code", "date"])
    factors["day_return"] = factors.groupby("group_code")["close"].pct_change()
    latest_date = factors["date"].max()

    signals = pd.read_parquet(ROOT / "data/analysis/stock_daily_signals.parquet")
    signals["date"] = pd.to_datetime(signals["date"])
    signals["code"] = signals["code"].astype(str).str.zfill(6)
    members = pd.read_parquet(ROOT / "data/groups/group_members.parquet")

    momentum = build_group_momentum(factors.drop(columns=["day_return"]), latest_date, "daily")
    momentum["group_code"] = momentum["group_code"].astype(str)
    momentum = attach_group_signals(
        momentum,
        build_final_signals(signals, latest_date),
        members,
        representative_stocks=11,
    )
    latest_return = factors.loc[factors["date"] == latest_date, ["group_code", "day_return"]]
    momentum = momentum.merge(latest_return, on="group_code", how="left")
    sectors = momentum[momentum["group_type"].isin(ANALYSIS_GROUP_TYPES)].copy()
    etfs = momentum[momentum["group_type"].isin(ETF_GROUP_TYPES)].copy()

    for column in ["day_return", "ret_5", "ret_10", "ret_20", "ret_50"]:
        sectors[f"{column}_pct"] = sectors[column] * 100.0
        etfs[f"{column}_pct"] = etfs[column] * 100.0

    latest_signals = signals[
        (signals["date"] == latest_date) & signals["final_signal"].fillna(False)
    ]
    detail_columns = [
        "group_code",
        "group_name",
        "group_type",
        "day_return_pct",
        "ret_5_pct",
        "ret_20_pct",
        "rps_5",
        "rps_20",
        "momentum_score",
        "momentum_delta_short",
        "momentum_delta_long",
        "status_order",
        "signal_stock_count",
        "representative_stocks",
    ]

    confirmed = sectors[
        sectors["status_order"].eq(1)
        & sectors["day_return_pct"].gt(0)
        & sectors["ret_5_pct"].gt(0)
        & sectors["ret_10_pct"].gt(0)
        & sectors["ret_20_pct"].gt(0)
    ].sort_values(["momentum_score", "day_return_pct"], ascending=False)
    pullbacks = sectors[
        sectors["status_order"].eq(1)
        & sectors["day_return_pct"].lt(0)
        & sectors["ret_5_pct"].gt(0)
        & sectors["ret_20_pct"].gt(0)
    ].sort_values(["momentum_score", "signal_stock_count"], ascending=False)
    reversals = sectors[sectors["status_order"].eq(0)].sort_values(
        ["momentum_score", "momentum_delta_long"], ascending=False
    )

    payload = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(),
        "latest_date": latest_date.date().isoformat(),
        "breadth": {
            "scope": "industry/concept",
            "sector_count": int(len(sectors)),
            "etf_count": int(len(etfs)),
            "up_count": int(sectors["day_return"].gt(0).sum()),
            "down_count": int(sectors["day_return"].lt(0).sum()),
            "up_share_pct": round(float(sectors["day_return"].gt(0).mean() * 100), 2),
            "median_day_pct": round(float(sectors["day_return_pct"].median()), 2),
            "continued_strong_count": int(sectors["status_order"].eq(1).sum()),
            "strict_confirmed_count": int(len(confirmed)),
            "up_reversal_count": int(sectors["status_order"].eq(0).sum()),
            "final_signal_count": int(latest_signals["code"].nunique()),
        },
        "status_distribution": _status_rows(sectors, "day_return_pct"),
        "top_gainers": clean_rows(sectors.sort_values("day_return_pct", ascending=False), detail_columns, 12),
        "confirmed_trends": clean_rows(confirmed, detail_columns, 12),
        "uptrend_pullbacks": clean_rows(pullbacks, detail_columns, 12),
        "up_reversals": clean_rows(reversals, detail_columns, 12),
        "etf_leaders": clean_rows(etfs.sort_values("day_return_pct", ascending=False), detail_columns, 8),
    }

    output_path = OUTPUT_DIR / f"{latest_date.date().isoformat()}_snapshot.json"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output_path)
    print(json.dumps(payload["breadth"], ensure_ascii=False))


if __name__ == "__main__":
    main()
