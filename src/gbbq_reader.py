from __future__ import annotations

from pathlib import Path

import pandas as pd
from pytdx.reader.gbbq_reader import GbbqReader


CATEGORY_XDXR = 1


def _column_or_default(df: pd.DataFrame, name: str, default: float = 0.0) -> pd.Series:
    if name in df.columns:
        return pd.to_numeric(df[name], errors="coerce").fillna(default)
    return pd.Series([default] * len(df), index=df.index)


def read_gbbq(path: Path | str) -> pd.DataFrame:
    path = Path(path)
    raw = GbbqReader().get_df(str(path))
    if raw is None or raw.empty:
        return pd.DataFrame(
            columns=[
                "code",
                "date",
                "category",
                "fenhong",
                "peigujia",
                "songzhuangu",
                "peigu",
            ]
        )

    df = raw.copy()
    code_col = "code" if "code" in df.columns else "stock_code"
    date_col = "date" if "date" in df.columns else "datetime"
    category_col = "category" if "category" in df.columns else "type"

    out = pd.DataFrame()
    out["code"] = df[code_col].astype(str).str.extract(r"(\d{6})", expand=False)
    out["date"] = pd.to_datetime(df[date_col].astype(str), format="%Y%m%d", errors="coerce").dt.normalize()
    out["category"] = pd.to_numeric(df[category_col], errors="coerce").fillna(0).astype(int)
    out["fenhong"] = _column_or_default(df, "hongli_panqianliutong")
    out["peigujia"] = _column_or_default(df, "peigujia_qianzongguben")
    out["songzhuangu"] = _column_or_default(df, "songgu_qianzongguben")
    out["peigu"] = _column_or_default(df, "peigu_houzongguben")

    out = out.dropna(subset=["code", "date"])
    out = out[out["code"].str.len() == 6]
    return out.sort_values(["code", "date", "category"]).reset_index(drop=True)


def xdxr_events_for_code(gbbq: pd.DataFrame, code: str) -> pd.DataFrame:
    if gbbq.empty:
        return gbbq.copy()
    events = gbbq[(gbbq["code"] == code) & (gbbq["category"] == CATEGORY_XDXR)].copy()
    return events.sort_values("date").reset_index(drop=True)
