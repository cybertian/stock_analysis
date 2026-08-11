from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .tdx_paths import tdx_day_dir
from .tnf_reader import stock_names_frame


SH_A_PREFIXES = ("600", "601", "603", "605", "688", "689")
SZ_A_PREFIXES = ("000", "001", "002", "003", "300", "301", "302")


@dataclass(frozen=True)
class StockFile:
    code: str
    market: str
    day_file: Path


def is_a_share_code(market: str, code: str) -> bool:
    if len(code) != 6 or not code.isdigit():
        return False
    if market == "sh":
        return code.startswith(SH_A_PREFIXES)
    if market == "sz":
        return code.startswith(SZ_A_PREFIXES)
    return False


def scan_stock_files(tdxdir: Path | str) -> list[StockFile]:
    stocks: list[StockFile] = []
    for market in ("sh", "sz"):
        day_dir = tdx_day_dir(tdxdir, market)
        if not day_dir.exists():
            continue
        for path in day_dir.glob(f"{market}[0-9][0-9][0-9][0-9][0-9][0-9].day"):
            code = path.stem[-6:]
            if is_a_share_code(market, code):
                stocks.append(StockFile(code=code, market=market, day_file=path))
    return sorted(stocks, key=lambda item: (item.market, item.code))


def universe_frame(tdxdir: Path | str) -> pd.DataFrame:
    rows = [
        {"code": item.code, "market": item.market, "day_file": str(item.day_file)}
        for item in scan_stock_files(tdxdir)
    ]
    universe = pd.DataFrame(rows, columns=["code", "market", "day_file"])
    names = stock_names_frame(tdxdir)
    if names.empty:
        universe["name"] = pd.NA
        universe["name_source"] = pd.NA
        return universe[["code", "market", "name", "day_file", "name_source"]]
    universe = universe.merge(names, on=["code", "market"], how="left")
    return universe[["code", "market", "name", "day_file", "name_source"]]
