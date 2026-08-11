from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from .day_reader import read_day_file
from .tdx_paths import (
    DEFAULT_START_DATE,
    DEFAULT_TDX_DIR,
    MARKET_DIR,
    ensure_data_dirs,
    market_index_parquet_path,
    tdx_day_dir,
)
from .tencent_validate import fetch_tencent_qfq


INDEX_UNIVERSE_PATH = MARKET_DIR / "index_universe.parquet"
INDEX_REFRESH_SUMMARY_PATH = MARKET_DIR / "index_refresh_summary.parquet"


@dataclass(frozen=True)
class MarketIndexSpec:
    code: str
    market: str
    name: str
    segment: str
    role: str
    tencent_market: str | None = None
    tencent_code: str | None = None
    remote_start: str = DEFAULT_START_DATE
    distribution_core: bool = False
    allow_tencent_fallback: bool = True

    @property
    def local_filename(self) -> str:
        return f"{self.market}{self.code}.day"

    @property
    def remote_market(self) -> str:
        return self.tencent_market or self.market

    @property
    def remote_code(self) -> str:
        return self.tencent_code or self.code


MARKET_INDEX_SPECS = [
    MarketIndexSpec(
        "000300", "sh", "沪深300", "broad", "大盘权重", distribution_core=True
    ),
    MarketIndexSpec("000905", "sh", "中证500", "broad", "中盘"),
    MarketIndexSpec("000001", "sh", "上证指数", "broad", "上海全市场"),
    MarketIndexSpec(
        "399106", "sz", "深证综指", "broad", "深圳全市场", distribution_core=True
    ),
    MarketIndexSpec(
        "399006",
        "sz",
        "创业板指",
        "growth",
        "成长风格",
        remote_start="2010-06-01",
        distribution_core=True,
    ),
    MarketIndexSpec(
        "000688", "sh", "科创50", "star", "科创大盘", remote_start="2019-12-31"
    ),
    MarketIndexSpec(
        "000698", "sh", "科创100", "star", "科创中小盘", remote_start="2022-03-23"
    ),
    MarketIndexSpec(
        "000699", "sh", "科创200", "star", "科创小盘", remote_start="2024-08-20"
    ),
    MarketIndexSpec(
        "000852",
        "sh",
        "中证1000",
        "small_micro",
        "小盘",
        distribution_core=True,
    ),
    MarketIndexSpec(
        "880823",
        "sh",
        "通达信微盘股",
        "small_micro",
        "微盘尾部",
        allow_tencent_fallback=False,
    ),
    MarketIndexSpec(
        "899050",
        "bj",
        "北证50",
        "small_micro",
        "北交所超小盘",
        remote_start="2022-04-29",
    ),
]


def index_universe_frame(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
) -> pd.DataFrame:
    rows = []
    for spec in MARKET_INDEX_SPECS:
        row = asdict(spec)
        row["day_file"] = str(
            tdx_day_dir(tdxdir, spec.market) / spec.local_filename
        )
        row["local_exists"] = Path(row["day_file"]).exists()
        rows.append(row)
    return pd.DataFrame(rows)


def _standardize_local(spec: MarketIndexSpec, path: Path, start_date: str) -> pd.DataFrame:
    daily = read_day_file(path, start_date=start_date).rename(
        columns={
            "raw_open": "open",
            "raw_high": "high",
            "raw_low": "low",
            "raw_close": "close",
        }
    )
    daily["source"] = "tdx_local"
    daily["source_detail"] = str(path)
    return daily


def _standardize_tencent(
    spec: MarketIndexSpec,
    start_date: str,
    end_date: str,
) -> pd.DataFrame:
    remote_start = max(pd.Timestamp(start_date), pd.Timestamp(spec.remote_start))
    remote = fetch_tencent_qfq(
        spec.remote_market,
        spec.remote_code,
        remote_start.date().isoformat(),
        end_date,
        count=800,
    )
    if remote.empty:
        return remote
    daily = remote.rename(
        columns={
            "tencent_open": "open",
            "tencent_high": "high",
            "tencent_low": "low",
            "tencent_close": "close",
            "tencent_volume": "volume",
        }
    )
    # Tencent index volume is reported in shares while local .day volume is in hands.
    daily["volume"] = daily["volume"] / 100.0
    daily["amount"] = pd.NA
    daily["source"] = "tencent_fallback"
    daily["source_detail"] = f"{spec.remote_market}{spec.remote_code}"
    return daily[
        [
            "date",
            "open",
            "high",
            "low",
            "close",
            "amount",
            "volume",
            "source",
            "source_detail",
        ]
    ]


def _attach_identity(spec: MarketIndexSpec, daily: pd.DataFrame) -> pd.DataFrame:
    out = daily.copy()
    out.insert(0, "index_code", spec.code)
    out.insert(1, "market", spec.market)
    out.insert(2, "index_name", spec.name)
    out.insert(3, "segment", spec.segment)
    out.insert(4, "role", spec.role)
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    out["updated_at"] = datetime.now().isoformat(timespec="seconds")
    numeric = ["open", "high", "low", "close", "amount", "volume"]
    for column in numeric:
        out[column] = pd.to_numeric(out[column], errors="coerce")
    return out.sort_values("date").drop_duplicates("date", keep="last").reset_index(
        drop=True
    )


def refresh_market_indexes(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    *,
    start_date: str = DEFAULT_START_DATE,
    end_date: str | None = None,
    allow_tencent_fallback: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    ensure_data_dirs()
    universe = index_universe_frame(tdxdir)
    universe.to_parquet(INDEX_UNIVERSE_PATH, index=False)
    end_date = end_date or pd.Timestamp.now(tz="Asia/Shanghai").date().isoformat()

    summary_rows = []
    for spec in MARKET_INDEX_SPECS:
        day_path = tdx_day_dir(tdxdir, spec.market) / spec.local_filename
        output_path = market_index_parquet_path(spec.code)
        action = "missing"
        error = None
        daily = pd.DataFrame()

        try:
            if day_path.exists():
                daily = _standardize_local(spec, day_path, start_date)
                action = "local_full"
            elif allow_tencent_fallback and spec.allow_tencent_fallback:
                daily = _standardize_tencent(spec, start_date, end_date)
                action = "tencent_full" if not daily.empty else "missing"
        except Exception as exc:  # noqa: BLE001
            error = str(exc)

        if daily.empty and output_path.exists():
            try:
                daily = pd.read_parquet(output_path)
                action = "stale_existing"
            except Exception as exc:  # noqa: BLE001
                error = error or str(exc)

        if not daily.empty:
            if "index_code" not in daily.columns:
                daily = _attach_identity(spec, daily)
            daily.to_parquet(output_path, index=False)

        summary_rows.append(
            {
                "index_code": spec.code,
                "index_name": spec.name,
                "segment": spec.segment,
                "action": action,
                "status": "ok" if not daily.empty else "missing",
                "source": (
                    daily["source"].iloc[-1]
                    if not daily.empty and "source" in daily.columns
                    else None
                ),
                "rows": len(daily),
                "first_date": (
                    pd.to_datetime(daily["date"]).min() if not daily.empty else pd.NaT
                ),
                "last_date": (
                    pd.to_datetime(daily["date"]).max() if not daily.empty else pd.NaT
                ),
                "error": error,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        )

    summary = pd.DataFrame(summary_rows)
    summary.to_parquet(INDEX_REFRESH_SUMMARY_PATH, index=False)
    return universe, summary


def load_market_index_daily() -> pd.DataFrame:
    frames = []
    for spec in MARKET_INDEX_SPECS:
        path = market_index_parquet_path(spec.code)
        if not path.exists():
            continue
        try:
            daily = pd.read_parquet(path)
        except Exception:  # noqa: BLE001
            continue
        if not daily.empty:
            frames.append(daily)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"])
    return out.sort_values(["index_code", "date"]).reset_index(drop=True)
