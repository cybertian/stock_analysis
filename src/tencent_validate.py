from __future__ import annotations

import json
import random
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd

from .tdx_paths import VALIDATION_DIR, ensure_data_dirs, stock_parquet_path


TENCENT_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
PRICE_MAP = {
    "open": "qfq_open",
    "close": "qfq_close",
    "high": "qfq_high",
    "low": "qfq_low",
}


def _fetch_tencent_qfq_once(market: str, code: str, start: str, end: str, count: int = 800) -> pd.DataFrame:
    secid = f"{market}{code}"
    params = urlencode({"param": f"{secid},day,{start},{end},{count},qfq"})
    req = Request(f"{TENCENT_URL}?{params}", headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))

    data = payload["data"][secid]
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected Tencent payload for {secid}: {type(data).__name__}")
    rows = data.get("qfqday") or data.get("day") or []
    parsed = [
        {
            "date": pd.to_datetime(row[0]).normalize(),
            "tencent_open": float(row[1]),
            "tencent_close": float(row[2]),
            "tencent_high": float(row[3]),
            "tencent_low": float(row[4]),
            "tencent_volume": float(row[5]),
        }
        for row in rows
    ]
    return pd.DataFrame(parsed)


def fetch_tencent_qfq(market: str, code: str, start: str, end: str, count: int = 800) -> pd.DataFrame:
    start_ts = pd.to_datetime(start)
    end_ts = pd.to_datetime(end)
    frames = []
    window_start = start_ts
    while window_start <= end_ts:
        window_end = min(window_start + pd.Timedelta(days=700), end_ts)
        frames.append(
            _fetch_tencent_qfq_once(
                market,
                code,
                window_start.strftime("%Y-%m-%d"),
                window_end.strftime("%Y-%m-%d"),
                count=count,
            )
        )
        window_start = window_end + pd.Timedelta(days=1)
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).drop_duplicates("date").sort_values("date").reset_index(drop=True)


def compare_stock_to_tencent(
    code: str,
    market: str,
    sample_size: int = 20,
    tolerance: float = 0.01,
) -> pd.DataFrame:
    local_path = stock_parquet_path(code)
    local = pd.read_parquet(local_path)
    if local.empty:
        raise ValueError(f"No local rows for {code}")

    start = local["date"].min().strftime("%Y-%m-%d")
    end = local["date"].max().strftime("%Y-%m-%d")
    remote = fetch_tencent_qfq(market, code, start, end, count=800)
    merged = local.merge(remote, on="date", how="inner")
    if merged.empty:
        raise ValueError(f"No overlapping Tencent rows for {code}")

    if len(merged) > sample_size:
        random.seed(20260530)
        sample_idx = sorted(random.sample(list(merged.index), sample_size))
        merged = merged.loc[sample_idx]

    rows = []
    for record in merged.itertuples(index=False):
        row = {"code": code, "market": market, "date": record.date}
        max_abs_diff = 0.0
        for local_name, remote_name in [
            ("qfq_open", "tencent_open"),
            ("qfq_high", "tencent_high"),
            ("qfq_low", "tencent_low"),
            ("qfq_close", "tencent_close"),
        ]:
            local_value = round(float(getattr(record, local_name)), 2)
            remote_value = round(float(getattr(record, remote_name)), 2)
            diff = abs(local_value - remote_value)
            row[f"{local_name}_diff"] = round(diff, 4)
            max_abs_diff = max(max_abs_diff, diff)
        row["max_abs_diff"] = round(max_abs_diff, 4)
        row["passed"] = max_abs_diff <= tolerance + 1e-9
        rows.append(row)
    return pd.DataFrame(rows)


def validate_many(
    universe: pd.DataFrame,
    sample_size: int = 50,
    per_stock_dates: int = 20,
    random_state: int | None = None,
) -> pd.DataFrame:
    ensure_data_dirs()
    candidates = universe[universe["code"].map(lambda code: stock_parquet_path(code).exists())].copy()
    if len(candidates) > sample_size:
        candidates = candidates.sample(n=sample_size, random_state=random_state)

    outputs = []
    for row in candidates.itertuples(index=False):
        try:
            outputs.append(compare_stock_to_tencent(row.code, row.market, sample_size=per_stock_dates))
        except Exception as exc:  # noqa: BLE001
            outputs.append(
                pd.DataFrame(
                    [
                        {
                            "code": row.code,
                            "market": row.market,
                            "date": pd.NaT,
                            "max_abs_diff": None,
                            "passed": False,
                            "error": str(exc),
                        }
                    ]
                )
            )

    result = pd.concat(outputs, ignore_index=True) if outputs else pd.DataFrame()
    result.to_parquet(VALIDATION_DIR / "tencent_validation.parquet", index=False)
    return result
