from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import sleep
from typing import Iterable
from urllib.request import Request, urlopen

import pandas as pd


TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q={symbols}"


@dataclass(frozen=True)
class RealtimeFetchResult:
    quotes: pd.DataFrame
    errors: list[str]


def normalize_code(code: object) -> str:
    return str(code).strip().zfill(6)[-6:]


def tencent_symbol(code: object, market: object | None = None) -> str | None:
    normalized = normalize_code(code)
    market_text = str(market or "").strip().lower()
    if market_text in {"sh", "sz"}:
        return f"{market_text}{normalized}"
    if normalized.startswith("6"):
        return f"sh{normalized}"
    if normalized.startswith(("0", "2", "3")):
        return f"sz{normalized}"
    return None


def _float_or_none(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _datetime_or_none(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _amount_from_parts(parts: list[str]) -> float | None:
    trade_blob = parts[35] if len(parts) > 35 else ""
    trade_fields = trade_blob.split("/") if trade_blob else []
    exact_amount = _float_or_none(trade_fields[2] if len(trade_fields) > 2 else None)
    if exact_amount is not None:
        return exact_amount
    amount_10k = _float_or_none(parts[37] if len(parts) > 37 else None)
    return amount_10k * 10000.0 if amount_10k is not None else None


def _volume_lots_from_parts(parts: list[str], price: float | None, amount: float | None) -> float | None:
    raw_volume = _float_or_none(parts[36] if len(parts) > 36 else parts[6])
    if raw_volume is None:
        return None
    if raw_volume <= 0 or price is None or price <= 0 or amount is None or amount <= 0:
        return raw_volume
    implied_shares_per_unit = amount / (price * raw_volume)
    if implied_shares_per_unit < 10:
        return raw_volume / 100.0
    return raw_volume


def parse_tencent_quote_payload(payload: str) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for raw_line in payload.replace("\r", "\n").splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        symbol = line.split("=", 1)[0].replace("v_", "").strip()
        data = line.split("=", 1)[1].strip().strip('";')
        parts = data.split("~")
        if len(parts) < 33:
            continue
        code = normalize_code(parts[2])
        price = _float_or_none(parts[3])
        prev_close = _float_or_none(parts[4])
        change_pct = _float_or_none(parts[32])
        if change_pct is None and price is not None and prev_close:
            change_pct = (price / prev_close - 1.0) * 100.0
        amount = _amount_from_parts(parts)
        rows.append(
            {
                "code": code,
                "market": symbol[:2],
                "symbol": symbol,
                "name": parts[1] or None,
                "realtime_price": price,
                "realtime_prev_close": prev_close,
                "realtime_open": _float_or_none(parts[5]),
                "realtime_high": _float_or_none(parts[33] if len(parts) > 33 else None),
                "realtime_low": _float_or_none(parts[34] if len(parts) > 34 else None),
                "realtime_change": _float_or_none(parts[31] if len(parts) > 31 else None),
                "realtime_change_pct": change_pct,
                "realtime_volume": _volume_lots_from_parts(parts, price, amount),
                "realtime_amount": amount,
                "realtime_turnover_rate": _float_or_none(parts[38] if len(parts) > 38 else None),
                "realtime_snapshot_at": _datetime_or_none(parts[30] if len(parts) > 30 else None),
                "realtime_source": "tencent",
            }
        )
    if not rows:
        return pd.DataFrame(
            columns=[
                "code",
                "market",
                "symbol",
                "name",
                "realtime_price",
                "realtime_prev_close",
                "realtime_open",
                "realtime_high",
                "realtime_low",
                "realtime_change",
                "realtime_change_pct",
                "realtime_volume",
                "realtime_amount",
                "realtime_turnover_rate",
                "realtime_snapshot_at",
                "realtime_source",
            ]
        )
    return pd.DataFrame(rows).drop_duplicates("code", keep="last").reset_index(drop=True)


def fetch_tencent_realtime_quotes(
    codes: Iterable[object],
    markets: dict[str, object] | None = None,
    *,
    batch_size: int = 80,
    timeout: float = 10.0,
    pause_seconds: float = 0.15,
) -> RealtimeFetchResult:
    symbol_by_code: dict[str, str] = {}
    for raw_code in codes:
        code = normalize_code(raw_code)
        symbol = tencent_symbol(code, markets.get(code) if markets else None)
        if symbol:
            symbol_by_code[code] = symbol

    symbols = list(dict.fromkeys(symbol_by_code.values()))
    frames: list[pd.DataFrame] = []
    errors: list[str] = []
    for start in range(0, len(symbols), batch_size):
        batch = symbols[start : start + batch_size]
        if not batch:
            continue
        url = TENCENT_QUOTE_URL.format(symbols=",".join(batch))
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=timeout) as response:
                payload = response.read().decode("gbk", "ignore")
            parsed = parse_tencent_quote_payload(payload)
            if not parsed.empty:
                frames.append(parsed)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{batch[0]}..{batch[-1]}: {exc}")
        if pause_seconds > 0 and start + batch_size < len(symbols):
            sleep(pause_seconds)

    if frames:
        quotes = pd.concat(frames, ignore_index=True).drop_duplicates("code", keep="last").reset_index(drop=True)
    else:
        quotes = parse_tencent_quote_payload("")
    return RealtimeFetchResult(quotes=quotes, errors=errors)
