from __future__ import annotations

from pathlib import Path


DEFAULT_TDX_DIR = Path("C:/new_tdx")
DEFAULT_START_DATE = "2010-01-01"

DATA_DIR = Path("data")
DAILY_QFQ_DIR = DATA_DIR / "daily_qfq"
METADATA_DIR = DATA_DIR / "metadata"
VALIDATION_DIR = DATA_DIR / "validation"
GROUPS_DIR = DATA_DIR / "groups"
GROUP_DAILY_DIR = GROUPS_DIR / "daily"
ANALYSIS_DIR = DATA_DIR / "analysis"
COMPANY_ANALYSIS_DIR = DATA_DIR / "company_analysis"
MARKET_DIR = DATA_DIR / "market"
MARKET_INDEX_DAILY_DIR = MARKET_DIR / "index_daily"


def tdx_day_dir(tdxdir: Path | str, market: str) -> Path:
    market = market.lower()
    if market not in {"bj", "sh", "sz"}:
        raise ValueError(f"Unsupported market: {market}")
    return Path(tdxdir) / "vipdoc" / market / "lday"


def gbbq_path(tdxdir: Path | str) -> Path:
    return Path(tdxdir) / "T0002" / "hq_cache" / "gbbq"


def tnf_path(tdxdir: Path | str, market: str) -> Path:
    market = market.lower()
    if market not in {"bj", "sh", "sz"}:
        raise ValueError(f"Unsupported market: {market}")
    return Path(tdxdir) / "T0002" / "hq_cache" / f"{market}m.tnf"


def ensure_data_dirs() -> None:
    DAILY_QFQ_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    VALIDATION_DIR.mkdir(parents=True, exist_ok=True)
    GROUP_DAILY_DIR.mkdir(parents=True, exist_ok=True)
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    COMPANY_ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    MARKET_INDEX_DAILY_DIR.mkdir(parents=True, exist_ok=True)


def stock_parquet_path(code: str) -> Path:
    return DAILY_QFQ_DIR / f"{code}.parquet"


def group_parquet_path(code: str) -> Path:
    return GROUP_DAILY_DIR / f"{code}.parquet"


def market_index_parquet_path(code: str) -> Path:
    return MARKET_INDEX_DAILY_DIR / f"{code}.parquet"
