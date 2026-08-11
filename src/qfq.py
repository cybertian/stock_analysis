from __future__ import annotations

import hashlib

import pandas as pd


RAW_PRICE_COLUMNS = ["raw_open", "raw_high", "raw_low", "raw_close"]
QFQ_PRICE_COLUMNS = ["qfq_open", "qfq_high", "qfq_low", "qfq_close"]


def event_signature(events: pd.DataFrame) -> str:
    if events.empty:
        return "no-events"
    cols = ["date", "fenhong", "peigujia", "songzhuangu", "peigu"]
    normalized = events.sort_values(cols).copy()
    normalized["date"] = pd.to_datetime(normalized["date"]).dt.strftime("%Y-%m-%d")
    for col in cols[1:]:
        normalized[col] = pd.to_numeric(normalized[col], errors="coerce").fillna(0.0).round(8)
    payload = normalized[cols].to_csv(index=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def apply_qfq(raw_daily: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    result = raw_daily.copy()
    for raw_col, qfq_col in zip(RAW_PRICE_COLUMNS, QFQ_PRICE_COLUMNS, strict=True):
        result[qfq_col] = result[raw_col].astype(float)

    used_events = 0
    if not events.empty:
        for event in events.sort_values("date").itertuples(index=False):
            ex_date = getattr(event, "date")
            fenhong = float(getattr(event, "fenhong", 0.0) or 0.0)
            peigujia = float(getattr(event, "peigujia", 0.0) or 0.0)
            songzhuangu = float(getattr(event, "songzhuangu", 0.0) or 0.0)
            peigu = float(getattr(event, "peigu", 0.0) or 0.0)
            denominator = 10.0 + peigu + songzhuangu
            if denominator <= 0:
                continue

            mask = result["date"] < ex_date
            if not mask.any():
                continue

            for col in QFQ_PRICE_COLUMNS:
                result.loc[mask, col] = (
                    result.loc[mask, col].astype(float) * 10.0 - fenhong + peigu * peigujia
                ) / denominator
            used_events += 1

    result[QFQ_PRICE_COLUMNS] = result[QFQ_PRICE_COLUMNS].round(2)
    result["adj_event_count"] = used_events
    return result
