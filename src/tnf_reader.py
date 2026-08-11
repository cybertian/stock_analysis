from __future__ import annotations

from pathlib import Path

import pandas as pd

from .tdx_paths import tnf_path


TNF_RECORD_SIZE = 314
CODE_OFFSET = 50
CODE_SIZE = 6
NAME_OFFSET = 73
NAME_SIZE = 40


def read_tnf_file(path: Path | str, market: str) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=["code", "market", "name", "name_source"])

    data = path.read_bytes()
    rows = []
    for start in range(0, len(data) - TNF_RECORD_SIZE + 1, TNF_RECORD_SIZE):
        raw_code = data[start + CODE_OFFSET : start + CODE_OFFSET + CODE_SIZE]
        if not raw_code.isdigit():
            continue
        raw_name = data[start + NAME_OFFSET : start + NAME_OFFSET + NAME_SIZE]
        name = raw_name.split(b"\x00", 1)[0].decode("gbk", "ignore").strip()
        if not name:
            continue
        rows.append(
            {
                "code": raw_code.decode("ascii"),
                "market": market,
                "name": name,
                "name_source": str(path),
            }
        )

    return pd.DataFrame(rows, columns=["code", "market", "name", "name_source"]).drop_duplicates(
        ["code", "market"], keep="last"
    )


def stock_names_frame(tdxdir: Path | str) -> pd.DataFrame:
    frames = [read_tnf_file(tnf_path(tdxdir, market), market) for market in ("sh", "sz")]
    if not frames:
        return pd.DataFrame(columns=["code", "market", "name", "name_source"])
    return pd.concat(frames, ignore_index=True).drop_duplicates(["code", "market"], keep="last")
