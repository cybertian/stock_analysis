from __future__ import annotations

from typing import Any

import pandas as pd


def fill_latest_change_pct(
    candidates: pd.DataFrame,
    factors: pd.DataFrame,
    latest_date: Any,
) -> pd.DataFrame:
    """Fill missing qfq_close/change_pct from the latest factor snapshot."""
    if candidates.empty or "code" not in candidates.columns:
        return candidates
    if factors.empty or not {"code", "date", "qfq_close"}.issubset(factors.columns):
        return candidates

    target_date = pd.to_datetime(latest_date, errors="coerce")
    if pd.isna(target_date):
        return candidates
    target_date = pd.Timestamp(target_date).normalize()

    prices = factors[["code", "date", "qfq_close"]].copy()
    prices["code"] = prices["code"].astype(str).str.zfill(6)
    prices["date"] = pd.to_datetime(prices["date"], errors="coerce").dt.normalize()
    prices["qfq_close"] = pd.to_numeric(prices["qfq_close"], errors="coerce")
    prices = prices.dropna(subset=["code", "date"]).sort_values(["code", "date"])

    available_dates = prices.loc[prices["date"].le(target_date), "date"].dropna().drop_duplicates()
    if available_dates.empty:
        return candidates
    current_date = available_dates.max()
    previous_dates = prices.loc[prices["date"].lt(current_date), "date"].dropna().drop_duplicates()
    if previous_dates.empty:
        return candidates
    previous_date = previous_dates.max()

    current = (
        prices.loc[prices["date"].eq(current_date), ["code", "qfq_close"]]
        .drop_duplicates("code", keep="last")
        .rename(columns={"qfq_close": "_latest_qfq_close"})
    )
    previous = (
        prices.loc[prices["date"].eq(previous_date), ["code", "qfq_close"]]
        .drop_duplicates("code", keep="last")
        .rename(columns={"qfq_close": "_previous_qfq_close"})
    )
    snapshot = current.merge(previous, on="code", how="left")
    snapshot["_latest_change_pct"] = (
        snapshot["_latest_qfq_close"] / snapshot["_previous_qfq_close"] - 1.0
    ) * 100.0

    out = candidates.copy()
    out["code"] = out["code"].astype(str).str.zfill(6)
    out = out.merge(snapshot[["code", "_latest_qfq_close", "_latest_change_pct"]], on="code", how="left")
    if "qfq_close" not in out.columns:
        out["qfq_close"] = out["_latest_qfq_close"]
    else:
        current_close = pd.to_numeric(out["qfq_close"], errors="coerce")
        out["qfq_close"] = current_close.where(current_close.notna(), out["_latest_qfq_close"])
    if "change_pct" not in out.columns:
        out["change_pct"] = out["_latest_change_pct"]
    else:
        current_change = pd.to_numeric(out["change_pct"], errors="coerce")
        out["change_pct"] = current_change.where(current_change.notna(), out["_latest_change_pct"])
    return out.drop(columns=["_latest_qfq_close", "_latest_change_pct"])
