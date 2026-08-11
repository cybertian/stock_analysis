from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from pytdx.reader import HistoryFinancialReader

from .tdx_paths import DEFAULT_TDX_DIR, METADATA_DIR, ensure_data_dirs


TOTAL_SHARES_COL = "col238"
FLOAT_SHARES_COL = "col239"


def cw_dir(tdxdir: Path | str = DEFAULT_TDX_DIR) -> Path:
    return Path(tdxdir) / "vipdoc" / "cw"


def available_gpcw_files(tdxdir: Path | str = DEFAULT_TDX_DIR) -> list[Path]:
    folder = cw_dir(tdxdir)
    files = list(folder.glob("gpcw*.zip")) + list(folder.glob("gpcw*.dat"))
    return sorted(files, key=lambda path: path.name, reverse=True)


def read_gpcw_file(path: Path | str) -> pd.DataFrame:
    path = Path(path)
    raw = HistoryFinancialReader().get_df(str(path))
    if raw is None or raw.empty:
        return pd.DataFrame()
    df = raw.reset_index()
    if "code" not in df.columns:
        df = df.rename(columns={df.columns[0]: "code"})
    df["code"] = df["code"].astype(str).str.zfill(6)
    return df


def latest_valid_gpcw_file(tdxdir: Path | str = DEFAULT_TDX_DIR, min_rows: int = 1000) -> Path:
    last_error: Exception | None = None
    for path in available_gpcw_files(tdxdir):
        if path.stat().st_size < 1000:
            continue
        try:
            df = read_gpcw_file(path)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
        if len(df) >= min_rows and {TOTAL_SHARES_COL, FLOAT_SHARES_COL}.issubset(df.columns):
            return path
    if last_error is not None:
        raise RuntimeError(f"No valid gpcw file found, last error: {last_error}") from last_error
    raise FileNotFoundError(f"No valid gpcw file found under {cw_dir(tdxdir)}")


def latest_share_capital(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    ensure_data_dirs()
    path = latest_valid_gpcw_file(tdxdir)
    df = read_gpcw_file(path)
    out = pd.DataFrame(
        {
            "code": df["code"].astype(str).str.zfill(6),
            "report_date": pd.to_datetime(df["report_date"].astype(int).astype(str), format="%Y%m%d", errors="coerce"),
            "total_shares": pd.to_numeric(df[TOTAL_SHARES_COL], errors="coerce"),
            "float_shares": pd.to_numeric(df[FLOAT_SHARES_COL], errors="coerce"),
        }
    )
    out = out[(out["total_shares"] > 0) & (out["float_shares"] > 0)].copy()
    out["capital_hands"] = out["float_shares"] / 100.0
    out["source_file"] = str(path)
    out["source_mtime"] = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    out["updated_at"] = datetime.now().isoformat(timespec="seconds")
    out = out.sort_values(["code", "report_date"]).drop_duplicates("code", keep="last").reset_index(drop=True)
    out.to_parquet(METADATA_DIR / "latest_share_capital.parquet", index=False)
    return out

