from __future__ import annotations

import struct
from pathlib import Path

import pandas as pd


DAY_RECORD = struct.Struct("<IIIIIfII")
PRICE_SCALE = 100.0
VOLUME_SCALE = 100.0


def _record_to_row(record: tuple[int, int, int, int, int, float, int, int]) -> dict[str, object] | None:
    raw_date, raw_open, raw_high, raw_low, raw_close, amount, raw_volume, _reserved = record
    date = pd.to_datetime(str(raw_date), format="%Y%m%d", errors="coerce")
    if pd.isna(date):
        return None
    return {
        "date": date.normalize(),
        "raw_open": raw_open / PRICE_SCALE,
        "raw_high": raw_high / PRICE_SCALE,
        "raw_low": raw_low / PRICE_SCALE,
        "raw_close": raw_close / PRICE_SCALE,
        "amount": float(amount),
        "volume": raw_volume / VOLUME_SCALE,
    }


def _rows_to_frame(rows: list[dict[str, object]], start_date: str = "2010-01-01") -> pd.DataFrame:
    df = pd.DataFrame(
        rows,
        columns=[
            "date",
            "raw_open",
            "raw_high",
            "raw_low",
            "raw_close",
            "amount",
            "volume",
        ],
    )
    if df.empty:
        return df

    start_ts = pd.to_datetime(start_date)
    df = df[df["date"] >= start_ts].drop_duplicates("date").sort_values("date")
    return df.reset_index(drop=True)


def read_day_file(path: Path | str, start_date: str = "2010-01-01") -> pd.DataFrame:
    path = Path(path)
    rows = []
    data = path.read_bytes()
    usable = len(data) - (len(data) % DAY_RECORD.size)

    for offset in range(0, usable, DAY_RECORD.size):
        row = _record_to_row(DAY_RECORD.unpack_from(data, offset))
        if row is not None:
            rows.append(row)
    return _rows_to_frame(rows, start_date=start_date)


def latest_day_file_date(path: Path | str) -> pd.Timestamp | None:
    path = Path(path)
    data = path.read_bytes()
    usable = len(data) - (len(data) % DAY_RECORD.size)
    for offset in range(usable - DAY_RECORD.size, -1, -DAY_RECORD.size):
        raw_date = DAY_RECORD.unpack_from(data, offset)[0]
        date = pd.to_datetime(str(raw_date), format="%Y%m%d", errors="coerce")
        if not pd.isna(date):
            return date.normalize()
    return None


def _raw_record_date(data: bytes, index: int) -> int:
    return DAY_RECORD.unpack_from(data, index * DAY_RECORD.size)[0]


def read_day_file_from(
    path: Path | str,
    from_date: pd.Timestamp | str,
    *,
    inclusive: bool = True,
) -> pd.DataFrame:
    path = Path(path)
    from_ts = pd.to_datetime(from_date)
    from_int = int(from_ts.strftime("%Y%m%d"))
    data = path.read_bytes()
    usable = len(data) - (len(data) % DAY_RECORD.size)
    count = usable // DAY_RECORD.size
    if count <= 0:
        return _rows_to_frame([])

    left, right = 0, count
    while left < right:
        mid = (left + right) // 2
        record_date = _raw_record_date(data, mid)
        if record_date < from_int or (not inclusive and record_date == from_int):
            left = mid + 1
        else:
            right = mid

    rows = []
    for index in range(left, count):
        row = _record_to_row(DAY_RECORD.unpack_from(data, index * DAY_RECORD.size))
        if row is not None and (
            row["date"] >= from_ts if inclusive else row["date"] > from_ts
        ):
            rows.append(row)
    return _rows_to_frame(rows, start_date="1900-01-01")


def read_day_file_after(path: Path | str, after_date: pd.Timestamp | str) -> pd.DataFrame:
    return read_day_file_from(path, after_date, inclusive=False)
