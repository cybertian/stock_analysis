from __future__ import annotations

import json
import mimetypes
import math
import os
import re
import sys
import traceback
import html
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

import pandas as pd


APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.realtime_quotes import fetch_tencent_realtime_quotes

STATIC_DIR = APP_DIR / "static"
DATA_DIR = Path(os.environ.get("STOCK_APP_DATA_DIR", ROOT / "data")).resolve()
OUTPUTS_DIR = Path(os.environ.get("STOCK_APP_OUTPUTS_DIR", ROOT / "outputs")).resolve()
STATE_DIR = Path(os.environ.get("STOCK_APP_STATE_DIR", APP_DIR)).resolve()
WATCHLIST_PATH = STATE_DIR / "watchlists.json"
ANCHOR_SETTINGS_PATH = STATE_DIR / "anchor_settings.json"
MARKET_DECISION_DIR = OUTPUTS_DIR / "market_decision"
PROFILE_INDUSTRY_REPORT_DIR = OUTPUTS_DIR / "final_signal_profile_industry_report"
MARKET_HEALTH_REPORT_DIR = OUTPUTS_DIR / "market_health"
ACTIVATION_DIR = OUTPUTS_DIR / "activation"
PULLBACK_BASE_DIR = OUTPUTS_DIR / "pullback_base"
ENHANCED_VCP_DIR = OUTPUTS_DIR / "enhanced_vcp"
COLD_START_RPS_DIR = OUTPUTS_DIR / "cold_start_rps"
GAP_UP_RPS_DIR = OUTPUTS_DIR / "gap_up_rps"
EMA_PULLBACK_DIR = OUTPUTS_DIR / "ema_pullback"
PERSISTENT_SIGNAL_MA_PULLBACK_DIR = OUTPUTS_DIR / "persistent_signal_ma_pullback"
USE_PRECOMPUTED_SCREENS = os.environ.get("STOCK_APP_USE_PRECOMPUTED_SCREENS", "").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
REALTIME_QUOTES_ENABLED = os.environ.get("STOCK_APP_REALTIME_QUOTES", "1").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
REALTIME_QUOTES_FORCE = os.environ.get("STOCK_APP_REALTIME_FORCE", "").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
REALTIME_QUOTES_TTL_SECONDS = max(5, int(os.environ.get("STOCK_APP_REALTIME_TTL_SECONDS", "30")))
REALTIME_QUOTES_BATCH_SIZE = max(1, int(os.environ.get("STOCK_APP_REALTIME_BATCH_SIZE", "80")))
REALTIME_QUOTES_MAX_CODES = max(1, int(os.environ.get("STOCK_APP_REALTIME_MAX_CODES", "600")))
REALTIME_QUOTES_TIMEOUT_SECONDS = max(1.0, float(os.environ.get("STOCK_APP_REALTIME_TIMEOUT_SECONDS", "10")))

CHINA_TZ = timezone(timedelta(hours=8))
MONITOR_LINE_KEYS = ("ema9", "ema21", "avwap")

CHART_TOKENS = {
    "up": "#CC6F47",
    "down": "#71B436",
    "volume_base": "#F3E7A3",
    "volume_up": "#8A8A8A",
    "volume_distribution": "#339900",
    "volume_support": "#96DD28",
    "volume_dry": "#71CC99",
    "volume_pivot5": "#F08080",
    "volume_pivot10": "#FF3333",
}


def _clean_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return [_clean_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _clean_value(item) for key, item in value.items()}
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if pd.isna(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "item"):
        return _clean_value(value.item())
    return value


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [{key: _clean_value(value) for key, value in row.items()} for row in df.to_dict("records")]


def _china_now() -> datetime:
    return datetime.now(CHINA_TZ)


def _is_realtime_quote_window(now: datetime | None = None) -> bool:
    current = now or _china_now()
    if current.weekday() >= 5:
        return False
    minute = current.hour * 60 + current.minute
    return 9 * 60 + 15 <= minute <= 15 * 60 + 5


def _add_rolling_high_drawdown_marker(df: pd.DataFrame, window: int = 200) -> pd.DataFrame:
    result = df.copy()
    result["hhv200_drawdown_pct"] = pd.NA
    if result.empty or not {"qfq_high", "qfq_low"}.issubset(result.columns):
        return result

    highs = pd.to_numeric(result["qfq_high"], errors="coerce")
    lows = pd.to_numeric(result["qfq_low"], errors="coerce")
    valid_highs = highs.dropna()
    if valid_highs.empty:
        return result

    search_start = max(0, len(result) - window)
    recent_highs = highs.iloc[search_start:]
    if recent_highs.dropna().empty:
        return result

    high_idx = recent_highs.idxmax()
    high_value = highs.loc[high_idx]
    if not pd.notna(high_value) or float(high_value) == 0:
        return result

    low_segment = lows.loc[high_idx:]
    low_segment = low_segment.dropna()
    if low_segment.empty:
        return result

    low_value = low_segment.min()
    low_idx = low_segment[low_segment == low_value].index[-1]
    result.loc[low_idx, "hhv200_drawdown_pct"] = float(low_value) / float(high_value) * 100 - 100
    return result


def _add_low44_surge_marker(df: pd.DataFrame, window: int = 44, threshold: float = 95.0, cooldown: int = 8) -> pd.DataFrame:
    result = df.copy()
    result["low44_surge_pct"] = pd.NA
    if result.empty or not {"qfq_low", "qfq_close"}.issubset(result.columns):
        return result

    lows = pd.to_numeric(result["qfq_low"], errors="coerce")
    closes = pd.to_numeric(result["qfq_close"], errors="coerce")
    rolling_low = lows.rolling(window, min_periods=1).min()
    surge_pct = (closes - rolling_low) / rolling_low * 100
    trigger = surge_pct.gt(threshold) & rolling_low.gt(0)
    for index, is_trigger in enumerate(trigger.fillna(False).tolist()):
        if not is_trigger:
            continue
        previous_start = max(0, index - cooldown + 1)
        if trigger.iloc[previous_start:index].fillna(False).any():
            continue
        result.iloc[index, result.columns.get_loc("low44_surge_pct")] = float(surge_pct.iloc[index])
    return result


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _normalize_code(code: str) -> str:
    match = re.search(r"\d{6}", str(code))
    return match.group(0) if match else str(code).strip().zfill(6)


def _normalize_monitor_lines(lines: Any) -> list[str]:
    if not isinstance(lines, list):
        return list(MONITOR_LINE_KEYS)
    allowed = set(MONITOR_LINE_KEYS)
    return [line for line in dict.fromkeys(str(item).strip().lower() for item in lines) if line in allowed]


def _latest_market_decision_report() -> dict[str, str] | None:
    candidates = list(MARKET_DECISION_DIR.glob("????-??-??_report/A股市场与板块决策报告_????-??-??.html"))
    if not candidates:
        return None
    report_path = max(candidates, key=lambda path: (path.parent.name[:10], path.stat().st_mtime))
    return {
        "date": report_path.parent.name[:10],
        "url": "/reports/market-decision",
        "modified_at": datetime.fromtimestamp(report_path.stat().st_mtime).isoformat(timespec="seconds"),
        "path": str(report_path),
    }


def _latest_profile_industry_report() -> dict[str, str] | None:
    candidates = list(PROFILE_INDUSTRY_REPORT_DIR.glob("final_signal_profile_industry_report_????-??-??.html"))
    if not candidates:
        return None
    report_path = max(candidates, key=lambda path: (path.stem[-10:], path.stat().st_mtime))
    return {
        "date": report_path.stem[-10:],
        "url": "/reports/profile-industry",
        "modified_at": datetime.fromtimestamp(report_path.stat().st_mtime).isoformat(timespec="seconds"),
        "path": str(report_path),
    }


def _latest_market_health_report() -> dict[str, str] | None:
    candidates = list(MARKET_HEALTH_REPORT_DIR.glob("????-??-??/report.html"))
    if not candidates:
        return None
    report_path = max(candidates, key=lambda path: (path.parent.name, path.stat().st_mtime))
    return {
        "date": report_path.parent.name,
        "url": "/reports/market-health",
        "modified_at": datetime.fromtimestamp(report_path.stat().st_mtime).isoformat(timespec="seconds"),
        "path": str(report_path),
    }


def _candidate_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_enhanced_vcp_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    match = re.match(r"(\d{4}-\d{2})_enhanced_vcp_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(f"{match.group(1)}-01", "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _activation_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_activation_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_activation_candidates_path() -> Path | None:
    candidates = list(ACTIVATION_DIR.glob("*_activation_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_activation_file_label)


def _pullback_base_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_pullback_base_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_pullback_base_candidates_path() -> Path | None:
    candidates = list(PULLBACK_BASE_DIR.glob("*_pullback_base_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_pullback_base_file_label)


def _screen_metadata_for_candidates(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    metadata_path = path.with_name(path.name.replace("_candidates.csv", "_metadata.json"))
    if not metadata_path.exists():
        return {
            "status": "legacy",
            "screen_version": 1,
            "as_of_date": path.name[:10],
            "active_sources": [],
            "disabled_sources": [],
        }
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "metadata_error",
            "screen_version": None,
            "as_of_date": path.name[:10],
            "error": str(exc),
        }
    payload["metadata_path"] = str(metadata_path)
    return payload


def _market_health_status(latest_signal_date: date) -> dict[str, Any] | None:
    path = DATA_DIR / "market" / "latest_market_health.parquet"
    if not path.exists():
        return None
    try:
        frame = pd.read_parquet(path)
    except (OSError, ValueError):
        return None
    if frame.empty or "date" not in frame.columns:
        return None
    row = frame.sort_values("date").iloc[-1]
    health_date = pd.Timestamp(row["date"]).date()
    return {
        "date": health_date.isoformat(),
        "health_label": _clean_value(row.get("health_label")),
        "market_state": _clean_value(row.get("market_state")),
        "overall_health_score": _clean_value(row.get("overall_health_score")),
        "stale": health_date < latest_signal_date,
        "stale_calendar_days": max(0, (latest_signal_date - health_date).days),
    }


def _latest_enhanced_vcp_candidates_path() -> Path | None:
    candidates = list(ENHANCED_VCP_DIR.glob("*_enhanced_vcp_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_candidate_file_label)


def _cold_start_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_cold_start_rps_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_cold_start_rps_candidates_path() -> Path | None:
    candidates = list(COLD_START_RPS_DIR.glob("*_cold_start_rps_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_cold_start_file_label)


def _gap_up_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_gap_up_rps_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_gap_up_rps_candidates_path() -> Path | None:
    candidates = list(GAP_UP_RPS_DIR.glob("*_gap_up_rps_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_gap_up_file_label)


def _ema_pullback_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_ema_pullback_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_ema_pullback_candidates_path() -> Path | None:
    candidates = list(EMA_PULLBACK_DIR.glob("*_ema_pullback_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_ema_pullback_file_label)


def _persistent_ma_pullback_file_label(path: Path) -> tuple[date, float]:
    match = re.match(r"(\d{4}-\d{2}-\d{2})_persistent_signal_ma_pullback_candidates\.csv$", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date(), path.stat().st_mtime
    return date.min, path.stat().st_mtime


def _latest_persistent_ma_pullback_candidates_path() -> Path | None:
    candidates = list(PERSISTENT_SIGNAL_MA_PULLBACK_DIR.glob("*_persistent_signal_ma_pullback_candidates.csv"))
    if not candidates:
        return None
    return max(candidates, key=_persistent_ma_pullback_file_label)


def _report_html_with_return_links(path: Path, report_key: str) -> str:
    text = path.read_text(encoding="utf-8")
    if report_key not in {"market-decision", "profile-industry", "market-health"}:
        return text
    return_query = f"returnView=sector-analysis&returnReport={report_key}"

    def replace_link(match: re.Match[str]) -> str:
        href = match.group(1).replace("&amp;", "&")
        if "returnView=" in href or "returnReport=" in href:
            return match.group(0)
        separator = "&" if "?" in href else "?"
        return f'href="{html.escape(href + separator + return_query, quote=True)}"'

    if report_key != "market-health":
        text = re.sub(r'href="(/chart\.html\?[^"]*)"', replace_link, text)

    def replace_image(match: re.Match[str]) -> str:
        quote_char = match.group(1)
        src = match.group(2)
        parsed = urlparse(src)
        if parsed.scheme or parsed.netloc or src.startswith(("/", "#")) or src.startswith("data:"):
            return match.group(0)
        if "/" in src or "\\" in src:
            return match.group(0)
        asset_url = f"/reports/{report_key}/assets/{quote(src)}"
        return f"src={quote_char}{html.escape(asset_url, quote=True)}{quote_char}"

    return re.sub(r"src=([\"'])([^\"']+)\1", replace_image, text)


def _report_asset_path(report_key: str, asset_name: str) -> Path | None:
    if "/" in asset_name or "\\" in asset_name or Path(asset_name).name != asset_name:
        return None
    if report_key == "market-decision":
        report = _latest_market_decision_report()
    elif report_key == "profile-industry":
        report = _latest_profile_industry_report()
    elif report_key == "market-health":
        report = _latest_market_health_report()
    else:
        report = None
    if not report:
        return None
    asset_path = Path(report["path"]).parent / asset_name
    return asset_path if asset_path.is_file() else None


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


PINYIN_RANGES = [
    ("a", 45217, 45252),
    ("b", 45253, 45760),
    ("c", 45761, 46317),
    ("d", 46318, 46825),
    ("e", 46826, 47009),
    ("f", 47010, 47296),
    ("g", 47297, 47613),
    ("h", 47614, 48118),
    ("j", 48119, 49061),
    ("k", 49062, 49323),
    ("l", 49324, 49895),
    ("m", 49896, 50370),
    ("n", 50371, 50613),
    ("o", 50614, 50621),
    ("p", 50622, 50905),
    ("q", 50906, 51386),
    ("r", 51387, 51445),
    ("s", 51446, 52217),
    ("t", 52218, 52697),
    ("w", 52698, 52979),
    ("x", 52980, 53688),
    ("y", 53689, 54480),
    ("z", 54481, 55289),
]


def _pinyin_initial(char: str) -> str:
    if not char:
        return ""
    if char.isascii():
        return char.lower() if char.isalnum() else ""
    try:
        data = char.encode("gbk")
    except UnicodeEncodeError:
        return ""
    if len(data) < 2:
        return ""
    code = data[0] * 256 + data[1]
    for initial, start, end in PINYIN_RANGES:
        if start <= code <= end:
            return initial
    return ""


def _pinyin_initials(text: Any) -> str:
    return "".join(_pinyin_initial(char) for char in str(text))


def _volume_patterns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["mavol50"] = out["volume"].rolling(50, min_periods=50).mean()
    out["volume_pattern"] = "base"
    out["volume_color"] = CHART_TOKENS["volume_base"]

    previous_close = out["qfq_close"].shift(1)
    price_range = out["qfq_high"] - out["qfq_low"]
    close_location = ((out["qfq_close"] - out["qfq_low"]) / price_range.where(price_range.ne(0))).fillna(0.5)
    down_day = out["qfq_close"] < previous_close
    up_day = out["qfq_close"] > previous_close
    above_mavol = out["volume"] > out["mavol50"]
    down_volume = out["volume"].where(down_day, 0)
    prior_down_5 = down_volume.rolling(5, min_periods=1).max().shift(1)
    prior_down_10 = down_volume.rolling(10, min_periods=1).max().shift(1)

    conditions = [
        (up_day, "up", CHART_TOKENS["volume_up"]),
        (down_day & close_location.lt(0.4) & above_mavol, "distribution", CHART_TOKENS["volume_distribution"]),
        (down_day & close_location.ge(0.4) & above_mavol, "support", CHART_TOKENS["volume_support"]),
        (out["volume"] < out["mavol50"] * 0.6, "dry", CHART_TOKENS["volume_dry"]),
        (up_day & close_location.ge(0.5) & (out["volume"] > prior_down_5), "PIVOT5", CHART_TOKENS["volume_pivot5"]),
        (up_day & close_location.ge(0.5) & (out["volume"] > prior_down_10), "PIVOT10", CHART_TOKENS["volume_pivot10"]),
    ]
    for mask, pattern, color in conditions:
        out.loc[mask.fillna(False), "volume_pattern"] = pattern
        out.loc[mask.fillna(False), "volume_color"] = color
    return out


def _aggregate_weekly_bars(df: pd.DataFrame) -> pd.DataFrame:
    daily = df.copy()
    daily["date"] = pd.to_datetime(daily["date"])
    daily = daily.sort_values("date").reset_index(drop=True)
    daily["_week"] = daily["date"].dt.to_period("W-FRI")
    daily["_avwap_amount"] = daily["amount"] * daily["qfq_close"] / daily["raw_close"]

    agg = {
        "code": "last",
        "market": "last",
        "date": "last",
        "raw_open": "first",
        "raw_high": "max",
        "raw_low": "min",
        "raw_close": "last",
        "amount": "sum",
        "volume": "sum",
        "qfq_open": "first",
        "qfq_high": "max",
        "qfq_low": "min",
        "qfq_close": "last",
        "_avwap_amount": "sum",
    }
    for col, rule in {
        "turnover_rate": "sum",
        "adj_event_count": "last",
        "qfq_event_hash": "last",
        "gbbq_mtime": "last",
        "source": "last",
        "updated_at": "last",
    }.items():
        if col in daily.columns:
            agg[col] = rule

    weekly = daily.groupby("_week", sort=True, observed=True).agg(agg).reset_index(drop=True)
    weekly["date"] = pd.to_datetime(weekly["date"]).dt.date
    return weekly


class DataStore:
    def __init__(self) -> None:
        self._latest_signals: pd.DataFrame | None = None
        self._latest_mtime: float | None = None
        self._latest_lock = Lock()
        self._stock_universe: pd.DataFrame | None = None
        self._factor_cache: pd.DataFrame | None = None
        self._factor_mtime: float | None = None
        self._factor_lock = Lock()
        self._sparkline_factor_cache: pd.DataFrame | None = None
        self._sparkline_factor_mtime: float | None = None
        self._sparkline_factor_lock = Lock()
        self._mini_ohlc_factor_cache: pd.DataFrame | None = None
        self._mini_ohlc_factor_mtime: float | None = None
        self._mini_ohlc_factor_lock = Lock()
        self._share_capital_cache: pd.DataFrame | None = None
        self._share_capital_mtime: tuple[float | None, float | None] | None = None
        self._profile_cache: pd.DataFrame | None = None
        self._activation_cache: pd.DataFrame | None = None
        self._activation_mtime: float | None = None
        self._pullback_base_cache: pd.DataFrame | None = None
        self._pullback_base_mtime: float | None = None
        self._vcp_cache: pd.DataFrame | None = None
        self._vcp_mtime: float | None = None
        self._cold_start_cache: pd.DataFrame | None = None
        self._cold_start_mtime: float | None = None
        self._gap_up_cache: pd.DataFrame | None = None
        self._gap_up_mtime: float | None = None
        self._ma_pullback_cache: pd.DataFrame | None = None
        self._ma_pullback_mtime: tuple[float, float, float] | None = None
        self._persistent_ma_pullback_cache: pd.DataFrame | None = None
        self._persistent_ma_pullback_mtime: tuple[float, float, float] | None = None
        self._realtime_quotes_cache: pd.DataFrame | None = None
        self._realtime_quotes_cache_at: float | None = None
        self._realtime_quotes_key: tuple[str, ...] | None = None
        self._realtime_quotes_fetched_at: datetime | None = None
        self._realtime_quotes_errors: list[str] = []
        self._realtime_quotes_skip_reason: str | None = None

    def latest_signals(self) -> pd.DataFrame:
        path = DATA_DIR / "analysis" / "latest_signals.parquet"
        mtime = path.stat().st_mtime
        if self._latest_signals is None or self._latest_mtime != mtime:
            with self._latest_lock:
                if self._latest_signals is None or self._latest_mtime != mtime:
                    df = pd.read_parquet(path)
                    df["code"] = df["code"].astype(str).str.zfill(6)
                    df["date"] = pd.to_datetime(df["date"]).dt.date
                    factor_path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
                    factors = pd.read_parquet(factor_path, columns=["code", "date", "qfq_close"])
                    factors["code"] = factors["code"].astype(str).str.zfill(6)
                    factors["date"] = pd.to_datetime(factors["date"]).dt.date
                    latest_date = df["date"].max()
                    prior_dates = factors.loc[factors["date"] < latest_date, "date"].drop_duplicates()
                    prev_date = prior_dates.max() if not prior_dates.empty else None
                    if prev_date is None:
                        df["prev_qfq_close"] = None
                    else:
                        prev_close = (
                            factors.loc[factors["date"] == prev_date, ["code", "qfq_close"]]
                            .drop_duplicates("code", keep="last")
                            .rename(columns={"qfq_close": "prev_qfq_close"})
                        )
                        df = df.merge(prev_close, on="code", how="left")
                    df["change_pct"] = (df["qfq_close"] / df["prev_qfq_close"] - 1) * 100
                    self._latest_signals = df
                    self._latest_mtime = mtime
        return self._latest_signals.copy()

    def stock_universe(self) -> pd.DataFrame:
        if self._stock_universe is None:
            path = DATA_DIR / "metadata" / "stock_universe.parquet"
            df = pd.read_parquet(path)
            df["code"] = df["code"].astype(str).str.zfill(6)
            self._stock_universe = df
        return self._stock_universe.copy()

    def factors(self) -> pd.DataFrame:
        path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
        mtime = path.stat().st_mtime
        if self._factor_cache is None or self._factor_mtime != mtime:
            with self._factor_lock:
                if self._factor_cache is None or self._factor_mtime != mtime:
                    cols = ["code", "date", "rps_30", "rps_50", "rps_120", "rps_250", "turnover_rate"]
                    try:
                        df = pd.read_parquet(path, columns=cols)
                    except Exception as exc:
                        if "turnover_rate" not in str(exc):
                            raise
                        df = pd.read_parquet(path, columns=[col for col in cols if col != "turnover_rate"])
                    df["code"] = df["code"].astype(str).str.zfill(6)
                    df["date"] = pd.to_datetime(df["date"]).dt.date
                    self._factor_cache = df
                    self._factor_mtime = mtime
        return self._factor_cache

    def _sparkline_factors(self) -> pd.DataFrame:
        path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
        if not path.exists():
            return pd.DataFrame(columns=["code", "date", "qfq_close"])
        mtime = path.stat().st_mtime
        if self._sparkline_factor_cache is None or self._sparkline_factor_mtime != mtime:
            with self._sparkline_factor_lock:
                if self._sparkline_factor_cache is None or self._sparkline_factor_mtime != mtime:
                    try:
                        factors = pd.read_parquet(path, columns=["code", "date", "qfq_close"])
                    except Exception:
                        return pd.DataFrame(columns=["code", "date", "qfq_close"])
                    factors["code"] = factors["code"].astype(str).str.zfill(6)
                    factors["date"] = pd.to_datetime(factors["date"], errors="coerce").dt.date
                    self._sparkline_factor_cache = factors
                    self._sparkline_factor_mtime = mtime
        return self._sparkline_factor_cache

    def _mini_ohlc_factors(self) -> pd.DataFrame:
        path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
        columns = ["code", "date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume", "amount"]
        fallback_columns = [column for column in columns if column != "amount"]
        if not path.exists():
            return pd.DataFrame(columns=fallback_columns)
        mtime = path.stat().st_mtime
        if self._mini_ohlc_factor_cache is None or self._mini_ohlc_factor_mtime != mtime:
            with self._mini_ohlc_factor_lock:
                if self._mini_ohlc_factor_cache is None or self._mini_ohlc_factor_mtime != mtime:
                    try:
                        factors = pd.read_parquet(path, columns=columns)
                    except Exception:
                        try:
                            factors = pd.read_parquet(path, columns=fallback_columns)
                        except Exception:
                            return pd.DataFrame(columns=fallback_columns)
                    factors["code"] = factors["code"].astype(str).str.zfill(6)
                    factors["date"] = pd.to_datetime(factors["date"], errors="coerce").dt.date
                    self._mini_ohlc_factor_cache = factors
                    self._mini_ohlc_factor_mtime = mtime
        return self._mini_ohlc_factor_cache

    def sparkline_prices(self, codes: Any, limit: int = 60) -> dict[str, list[float]]:
        """Return compact, chronological qfq close series for stock-list sparklines."""
        normalized_codes = {_normalize_code(code) for code in codes if str(code).strip()}
        if not normalized_codes or limit < 2:
            return {}

        factors = self._sparkline_factors()
        required = {"code", "date", "qfq_close"}
        if factors.empty or not required.issubset(factors.columns):
            return {}

        prices = factors.loc[
            factors["code"].isin(normalized_codes),
            ["code", "date", "qfq_close"],
        ].copy()
        prices["qfq_close"] = pd.to_numeric(prices["qfq_close"], errors="coerce")
        prices = prices.dropna(subset=["date", "qfq_close"])
        prices = prices.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")
        prices = prices.groupby("code", sort=False, group_keys=False).tail(limit)

        result: dict[str, list[float]] = {}
        for code, group in prices.groupby("code", sort=False):
            values = [round(float(value), 4) for value in group["qfq_close"]]
            if len(values) >= 2:
                result[str(code)] = values
        return result

    def mini_ohlc_bars(self, codes: Any, limit: int = 60) -> dict[str, list[dict[str, Any]]]:
        """Return compact true OHLCV bars for stock-card mini charts.

        The color fields are computed through the same _volume_patterns helper used by
        the full chart endpoint, so card-mode volume coloring stays consistent with the
        individual stock K-line page.
        """
        normalized_codes = {_normalize_code(code) for code in codes if str(code).strip()}
        if not normalized_codes or limit < 2:
            return {}

        factors = self._mini_ohlc_factors()
        required = {"code", "date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume"}
        if factors.empty or not required.issubset(factors.columns):
            return {}

        keep = ["code", "date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume"]
        if "amount" in factors.columns:
            keep.append("amount")
        bars = factors.loc[factors["code"].isin(normalized_codes), keep].copy()
        bars["date"] = pd.to_datetime(bars["date"], errors="coerce").dt.date
        for column in ["qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume"]:
            bars[column] = pd.to_numeric(bars[column], errors="coerce")
        bars = bars.dropna(subset=["date", "qfq_open", "qfq_high", "qfq_low", "qfq_close"])
        bars = bars.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")
        if bars.empty:
            return {}

        pieces = []
        for _, group in bars.groupby("code", sort=False):
            calc = _volume_patterns(group.reset_index(drop=True))
            pieces.append(calc.tail(limit))
        if not pieces:
            return {}

        out = pd.concat(pieces, ignore_index=True)
        columns = ["date", "qfq_open", "qfq_high", "qfq_low", "qfq_close", "volume", "mavol50", "volume_pattern", "volume_color"]
        result: dict[str, list[dict[str, Any]]] = {}
        for code, group in out.groupby("code", sort=False):
            rows = _records(group[[column for column in columns if column in group.columns]])
            if len(rows) >= 2:
                result[str(code)] = rows
        return result

    def share_capital(self) -> pd.DataFrame:
        path = DATA_DIR / "metadata" / "latest_share_capital.parquet"
        events_path = DATA_DIR / "metadata" / "gbbq_events.parquet"
        if not path.exists() and not events_path.exists():
            return pd.DataFrame(columns=["code", "report_date", "total_shares", "float_shares"])

        mtime = (
            path.stat().st_mtime if path.exists() else None,
            events_path.stat().st_mtime if events_path.exists() else None,
        )
        if self._share_capital_cache is None or self._share_capital_mtime != mtime:
            frames = []
            if path.exists():
                df = pd.read_parquet(path)
                keep = [col for col in ["code", "report_date", "total_shares", "float_shares"] if col in df.columns]
                df = df[keep].copy()
                df["code"] = df["code"].astype(str).str.zfill(6)
                df["report_date"] = pd.to_datetime(df.get("report_date"), errors="coerce")
                df["total_shares"] = pd.to_numeric(df.get("total_shares"), errors="coerce")
                df["float_shares"] = pd.to_numeric(df.get("float_shares"), errors="coerce")
                df["share_capital_source"] = "gpcw"
                frames.append(df)

            if events_path.exists():
                events = pd.read_parquet(events_path)
                required = {"code", "date", "category", "songzhuangu", "peigu"}
                if required.issubset(events.columns):
                    cap_events = events[list(required)].copy()
                    cap_events["category"] = pd.to_numeric(cap_events["category"], errors="coerce")
                    cap_events = cap_events[cap_events["category"].eq(9)].copy()
                    if not cap_events.empty:
                        event_capital = pd.DataFrame(
                            {
                                "code": cap_events["code"].astype(str).str.zfill(6),
                                "report_date": pd.to_datetime(cap_events["date"], errors="coerce"),
                                "total_shares": pd.to_numeric(cap_events["peigu"], errors="coerce") * 10000.0,
                                "float_shares": pd.to_numeric(cap_events["songzhuangu"], errors="coerce") * 10000.0,
                            }
                        )
                        event_capital = event_capital[
                            event_capital["report_date"].notna()
                            & (event_capital["total_shares"] > 0)
                            & (event_capital["float_shares"] > 0)
                        ].copy()
                        event_capital["share_capital_source"] = "gbbq_category9"
                        frames.append(event_capital)

            if frames:
                df = pd.concat(frames, ignore_index=True)
                df = df[(df["total_shares"] > 0) & (df["float_shares"] > 0)].copy()
                if not df.empty:
                    df["_source_priority"] = df["share_capital_source"].map({"gpcw": 0, "gbbq_category9": 1}).fillna(0)
                    df = (
                        df.sort_values(["code", "report_date", "_source_priority"])
                        .drop_duplicates("code", keep="last")
                        .drop(columns=["_source_priority"])
                        .reset_index(drop=True)
                    )
                    df["capital_hands"] = df["float_shares"] / 100.0
            else:
                df = pd.DataFrame(columns=["code", "report_date", "total_shares", "float_shares"])
            self._share_capital_cache = df
            self._share_capital_mtime = mtime
        return self._share_capital_cache.copy()

    def index_universe(self) -> pd.DataFrame:
        path = DATA_DIR / "market" / "index_universe.parquet"
        if not path.exists():
            return pd.DataFrame(columns=["code", "market", "name", "segment", "role"])
        df = pd.read_parquet(path)
        df["code"] = df["code"].astype(str).str.zfill(6)
        return df

    def index_daily_path(self, code: str) -> Path:
        return DATA_DIR / "market" / "index_daily" / f"{_normalize_code(code)}.parquet"

    def index_strength(self) -> dict[str, Any]:
        universe = self.index_universe()
        rows: list[dict[str, Any]] = []
        for _, item in universe.iterrows():
            code = _normalize_code(item.get("code", ""))
            path = self.index_daily_path(code)
            if not path.exists():
                continue
            df = pd.read_parquet(path)
            if df.empty or "close" not in df.columns:
                continue
            df["date"] = pd.to_datetime(df["date"]).dt.date
            df["close"] = pd.to_numeric(df["close"], errors="coerce")
            df = df[df["close"].notna()].sort_values("date").reset_index(drop=True)
            if df.empty:
                continue
            last = df.iloc[-1]
            prev = df.iloc[-2] if len(df) >= 2 else None
            base20 = df.iloc[-21] if len(df) >= 21 else None
            close = float(last["close"])
            prev_close = float(prev["close"]) if prev is not None and pd.notna(prev["close"]) else None
            base20_close = float(base20["close"]) if base20 is not None and pd.notna(base20["close"]) else None
            rows.append(
                {
                    "date": last["date"].isoformat(),
                    "code": code,
                    "name": _clean_value(item.get("name")) or _clean_value(last.get("index_name")) or code,
                    "market": _clean_value(item.get("market")) or _clean_value(last.get("market")),
                    "segment": _clean_value(item.get("segment")) or _clean_value(last.get("segment")),
                    "role": _clean_value(item.get("role")) or _clean_value(last.get("role")),
                    "close": close,
                    "day_change_pct": (close / prev_close - 1) * 100 if prev_close else None,
                    "ret20_pct": (close / base20_close - 1) * 100 if base20_close else None,
                    "base20_date": base20["date"].isoformat() if base20 is not None else None,
                    "source": _clean_value(last.get("source")),
                }
            )

        rows = sorted(
            rows,
            key=lambda row: (
                row["ret20_pct"] is None,
                -(row["ret20_pct"] or 0),
                row["code"],
            ),
        )
        latest_date = max((row["date"] for row in rows), default=None)
        return {"latest_date": latest_date, "count": len(rows), "rows": rows}

    def profiles(self) -> pd.DataFrame:
        if self._profile_cache is None:
            paths = [
                DATA_DIR / "company_analysis" / "final_signal_external_profiles.parquet",
                DATA_DIR / "company_analysis" / "external_profiles_cache.parquet",
            ]
            frames = []
            for path in paths:
                if path.exists():
                    frame = pd.read_parquet(path)
                    if "code" in frame.columns:
                        frame["code"] = frame["code"].astype(str).str.zfill(6)
                        frames.append(frame)
            if frames:
                df = pd.concat(frames, ignore_index=True)
                df = df.drop_duplicates("code", keep="first")
            else:
                df = pd.DataFrame()
            self._profile_cache = df
        return self._profile_cache.copy()

    def _fill_latest_price_fields(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or "code" not in df.columns:
            return df
        latest = self.latest_signals()
        keep = [column for column in ["code", "qfq_close", "change_pct"] if column in latest.columns]
        snapshot = latest[keep].drop_duplicates("code", keep="last")
        rename = {column: f"_latest_{column}" for column in keep if column != "code"}
        out = df.merge(snapshot.rename(columns=rename), on="code", how="left")
        for column in ["qfq_close", "change_pct"]:
            latest_column = f"_latest_{column}"
            if latest_column not in out.columns:
                continue
            latest_values = pd.to_numeric(out[latest_column], errors="coerce")
            if column not in out.columns:
                out[column] = latest_values
            else:
                values = pd.to_numeric(out[column], errors="coerce")
                out[column] = values.where(values.notna(), latest_values)
        return out.drop(columns=[column for column in out.columns if column.startswith("_latest_")])

    def _attach_latest_adr_fields(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or "code" not in df.columns:
            return df
        adr_columns = ["adr5", "adr10", "adr20"]
        latest = self.latest_signals()
        keep = [column for column in ["code", *adr_columns] if column in latest.columns]
        out = df.drop(columns=adr_columns, errors="ignore").copy()
        if len(keep) > 1:
            snapshot = latest[keep].drop_duplicates("code", keep="last")
            out = out.merge(snapshot, on="code", how="left")
        for column in adr_columns:
            if column not in out.columns:
                out[column] = None
        return out

    def latest_activation_candidates(self, include_watch: bool = False) -> pd.DataFrame:
        path = _latest_activation_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._activation_cache is None or self._activation_mtime != mtime:
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            for column in ["date", "as_of_date", "event_date", "setup_event_date", "latest_gap_up_date"]:
                if column in df.columns:
                    df[column] = pd.to_datetime(df[column], errors="coerce").dt.date
            df = df.drop_duplicates("code", keep="first").reset_index(drop=True)
            if "final_signal" not in df.columns and "current_final_signal" in df.columns:
                df["final_signal"] = df["current_final_signal"]
            df = self._fill_latest_price_fields(df)
            self._activation_cache = df
            self._activation_mtime = mtime
        out = self._activation_cache.copy()
        if not include_watch and "tier" in out.columns:
            out = out[out["tier"].astype(str).str.lower().ne("watch")].copy()
        return out

    def latest_pullback_base_candidates(self) -> pd.DataFrame:
        path = _latest_pullback_base_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._pullback_base_cache is None or self._pullback_base_mtime != mtime:
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            for column in ["date", "as_of_date", "event_date", "setup_event_date", "pullback_low_date", "latest_signal_date", "signal_date"]:
                if column in df.columns:
                    df[column] = pd.to_datetime(df[column], errors="coerce").dt.date
            df = df.drop_duplicates("code", keep="first").reset_index(drop=True)
            df = self._fill_latest_price_fields(df)
            self._pullback_base_cache = df
            self._pullback_base_mtime = mtime
        return self._pullback_base_cache.copy()

    def latest_enhanced_vcp_candidates(self) -> pd.DataFrame:
        path = _latest_enhanced_vcp_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._vcp_cache is None or self._vcp_mtime != mtime:
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            df = df.drop_duplicates("code", keep="first").reset_index(drop=True)
            df["_vcp_rank"] = range(len(df))
            self._vcp_cache = df
            self._vcp_mtime = mtime
        return self._vcp_cache.copy()

    def latest_cold_start_rps_candidates(self) -> pd.DataFrame:
        path = _latest_cold_start_rps_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._cold_start_cache is None or self._cold_start_mtime != mtime:
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            if "date" in df.columns:
                df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
            df = df.drop_duplicates("code", keep="first").reset_index(drop=True)
            if "final_signal" not in df.columns and "current_final_signal" in df.columns:
                df["final_signal"] = df["current_final_signal"]
            if "change_pct" not in df.columns:
                latest = self.latest_signals()
                change = latest[["code", "change_pct"]].drop_duplicates("code", keep="last")
                df = df.merge(change, on="code", how="left")
            self._cold_start_cache = df
            self._cold_start_mtime = mtime
        return self._cold_start_cache.copy()

    def latest_gap_up_rps_candidates(self) -> pd.DataFrame:
        path = _latest_gap_up_rps_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._gap_up_cache is None or self._gap_up_mtime != mtime:
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            for column in ["date", "recent_start", "recent_end", "latest_gap_up_date"]:
                if column in df.columns:
                    df[column] = pd.to_datetime(df[column], errors="coerce").dt.date
            df = df.drop_duplicates("code", keep="first").reset_index(drop=True)
            if "change_pct" not in df.columns:
                latest = self.latest_signals()
                change = latest[["code", "change_pct"]].drop_duplicates("code", keep="last")
                df = df.merge(change, on="code", how="left")
            self._gap_up_cache = df
            self._gap_up_mtime = mtime
        return self._gap_up_cache.copy()

    def latest_ema_pullback_candidates(self) -> pd.DataFrame:
        path = _latest_ema_pullback_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if self._ma_pullback_cache is None or self._ma_pullback_mtime != (mtime, 0.0, 0.0):
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            for column in ["date", "latest_signal_date"]:
                if column in df.columns:
                    df[column] = pd.to_datetime(df[column], errors="coerce").dt.date
            if "change_pct" not in df.columns:
                latest = self.latest_signals()
                change = latest[["code", "change_pct"]].drop_duplicates("code", keep="last")
                df = df.merge(change, on="code", how="left")
            self._ma_pullback_cache = df
            self._ma_pullback_mtime = (mtime, 0.0, 0.0)
        return self._ma_pullback_cache.copy()

    def latest_persistent_ma_pullback_candidates(self) -> pd.DataFrame:
        path = _latest_persistent_ma_pullback_candidates_path()
        if path is None:
            return pd.DataFrame(columns=["code"])
        mtime = path.stat().st_mtime
        if (
            self._persistent_ma_pullback_cache is None
            or self._persistent_ma_pullback_mtime != (mtime, 0.0, 0.0)
        ):
            df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
            if "code" not in df.columns:
                df = pd.DataFrame(columns=["code"])
            df["code"] = df["code"].astype(str).str.zfill(6)
            for column in ["date", "pullback_low_date"]:
                if column in df.columns:
                    df[column] = pd.to_datetime(df[column], errors="coerce").dt.date
            if "change_pct" not in df.columns:
                latest = self.latest_signals()
                change = latest[["code", "change_pct"]].drop_duplicates("code", keep="last")
                df = df.merge(change, on="code", how="left")
            self._persistent_ma_pullback_cache = df
            self._persistent_ma_pullback_mtime = (mtime, 0.0, 0.0)
        return self._persistent_ma_pullback_cache.copy()

    def recent_final_rps_ma_pullbacks(
        self,
        recent_days: int = 20,
        recent_rps_threshold: float = 98.0,
        ma_distance_pct: float = 3.0,
        any_rps_threshold: float = 90.0,
    ) -> pd.DataFrame:
        if USE_PRECOMPUTED_SCREENS:
            return self.latest_ema_pullback_candidates()

        factor_path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
        signal_path = DATA_DIR / "analysis" / "stock_daily_signals.parquet"
        daily_qfq_dir = DATA_DIR / "daily_qfq"
        daily_mtime = max(
            (path.stat().st_mtime for path in daily_qfq_dir.glob("*.parquet")),
            default=0.0,
        )
        mtime = (factor_path.stat().st_mtime, signal_path.stat().st_mtime, daily_mtime)
        if self._ma_pullback_cache is not None and self._ma_pullback_mtime == mtime:
            return self._ma_pullback_cache.copy()

        from scripts.screen_final_signal_ema_pullback import build_candidates

        _, _, candidates = build_candidates(
            data_dir=DATA_DIR,
            recent_days=recent_days,
            recent_rps_threshold=recent_rps_threshold,
            ema_distance_pct=ma_distance_pct,
            any_rps_threshold=any_rps_threshold,
        )
        self._ma_pullback_cache = candidates
        self._ma_pullback_mtime = mtime
        return candidates.copy()

    def persistent_signal_ma_pullbacks(
        self,
        recent_pullback_days: int = 5,
        ma_distance_pct: float = 3.0,
        latest_support_floor_pct: float = 3.0,
    ) -> pd.DataFrame:
        if USE_PRECOMPUTED_SCREENS:
            return self.latest_persistent_ma_pullback_candidates()

        factor_path = DATA_DIR / "analysis" / "stock_daily_factors.parquet"
        signal_path = DATA_DIR / "analysis" / "stock_daily_signals.parquet"
        daily_qfq_dir = DATA_DIR / "daily_qfq"
        daily_mtime = max(
            (path.stat().st_mtime for path in daily_qfq_dir.glob("*.parquet")),
            default=0.0,
        )
        mtime = (factor_path.stat().st_mtime, signal_path.stat().st_mtime, daily_mtime)
        if (
            self._persistent_ma_pullback_cache is not None
            and self._persistent_ma_pullback_mtime == mtime
        ):
            return self._persistent_ma_pullback_cache.copy()

        from scripts.screen_persistent_signal_ma_pullback import build_candidates

        _, _, candidates = build_candidates(
            data_dir=DATA_DIR,
            recent_pullback_days=recent_pullback_days,
            ma_distance_pct=ma_distance_pct,
            latest_support_floor_pct=latest_support_floor_pct,
        )
        self._persistent_ma_pullback_cache = candidates
        self._persistent_ma_pullback_mtime = mtime
        return candidates.copy()

    def realtime_universe(self) -> tuple[str, ...]:
        codes: set[str] = set()
        latest = self.latest_signals()
        if "final_signal" in latest.columns:
            codes.update(latest.loc[latest["final_signal"].fillna(False), "code"].astype(str).map(_normalize_code))

        for frame in [
            self.latest_activation_candidates(include_watch=True),
            self.latest_pullback_base_candidates(),
        ]:
            if not frame.empty and "code" in frame.columns:
                codes.update(frame["code"].astype(str).map(_normalize_code))

        for watchlist in self.watchlists():
            if watchlist.get("system"):
                continue
            codes.update(_normalize_code(code) for code in watchlist.get("codes", []))

        return tuple(sorted(codes))[:REALTIME_QUOTES_MAX_CODES]

    def _realtime_allowed(self) -> tuple[bool, str | None]:
        if not REALTIME_QUOTES_ENABLED:
            return False, "disabled"
        if REALTIME_QUOTES_FORCE:
            return True, None
        latest = self.latest_signals()
        latest_date = latest["date"].max() if not latest.empty and "date" in latest.columns else None
        today = _china_now().date()
        if latest_date is not None and latest_date >= today:
            return False, "parquet_is_current"
        if not _is_realtime_quote_window():
            return False, "outside_quote_window"
        return True, None

    def realtime_quotes(self) -> pd.DataFrame:
        active, reason = self._realtime_allowed()
        self._realtime_quotes_skip_reason = reason
        if not active:
            return pd.DataFrame(columns=["code"])

        codes = self.realtime_universe()
        if not codes:
            return pd.DataFrame(columns=["code"])

        now_value = monotonic()
        if (
            self._realtime_quotes_cache is not None
            and self._realtime_quotes_key == codes
            and self._realtime_quotes_cache_at is not None
            and now_value - self._realtime_quotes_cache_at < REALTIME_QUOTES_TTL_SECONDS
        ):
            return self._realtime_quotes_cache.copy()

        latest = self.latest_signals()
        markets = (
            latest[["code", "market"]]
            .dropna(subset=["code"])
            .assign(code=lambda frame: frame["code"].astype(str).map(_normalize_code))
            .drop_duplicates("code", keep="last")
            .set_index("code")["market"]
            .to_dict()
            if {"code", "market"}.issubset(latest.columns)
            else {}
        )
        result = fetch_tencent_realtime_quotes(
            codes,
            markets,
            batch_size=REALTIME_QUOTES_BATCH_SIZE,
            timeout=REALTIME_QUOTES_TIMEOUT_SECONDS,
        )
        quotes = result.quotes.copy()
        if not quotes.empty:
            quotes = quotes[quotes["code"].isin(codes)].copy()
            snapshot = pd.to_datetime(quotes.get("realtime_snapshot_at"), errors="coerce")
            quotes["realtime_snapshot"] = snapshot.dt.strftime("%Y-%m-%d %H:%M:%S")
            quotes["realtime_active"] = True
            quotes["realtime_fetched_at"] = _china_now().strftime("%Y-%m-%d %H:%M:%S")
        self._realtime_quotes_cache = quotes
        self._realtime_quotes_cache_at = now_value
        self._realtime_quotes_key = codes
        self._realtime_quotes_fetched_at = _china_now()
        self._realtime_quotes_errors = result.errors
        return quotes.copy()

    def realtime_status(self, quote_count: int | None = None) -> dict[str, Any]:
        active, reason = self._realtime_allowed()
        cached_count = 0 if not active or self._realtime_quotes_cache is None else int(len(self._realtime_quotes_cache))
        return {
            "enabled": REALTIME_QUOTES_ENABLED,
            "active": active,
            "reason": reason,
            "ttl_seconds": REALTIME_QUOTES_TTL_SECONDS,
            "batch_size": REALTIME_QUOTES_BATCH_SIZE,
            "max_codes": REALTIME_QUOTES_MAX_CODES,
            "universe_count": len(self.realtime_universe()) if active else 0,
            "quote_count": int(quote_count if quote_count is not None else cached_count),
            "fetched_at": self._realtime_quotes_fetched_at.strftime("%Y-%m-%d %H:%M:%S")
            if self._realtime_quotes_fetched_at
            else None,
            "errors": self._realtime_quotes_errors[-3:],
        }

    def _merge_realtime_quotes(self, df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
        if df.empty or "code" not in df.columns:
            return df, self.realtime_status(0)
        quotes = self.realtime_quotes()
        if quotes.empty or "code" not in quotes.columns:
            return df, self.realtime_status(0)
        keep = [
            "code",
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
            "realtime_snapshot",
            "realtime_fetched_at",
            "realtime_source",
            "realtime_active",
        ]
        keep = [column for column in keep if column in quotes.columns]
        out = df.merge(quotes[keep].drop_duplicates("code", keep="last"), on="code", how="left")
        realtime_price = pd.to_numeric(out.get("realtime_price"), errors="coerce")
        out["realtime_available"] = realtime_price.notna()
        if "qfq_close" in out.columns:
            out["effective_price"] = realtime_price.where(out["realtime_available"], pd.to_numeric(out["qfq_close"], errors="coerce"))
        if "change_pct" in out.columns:
            realtime_change = pd.to_numeric(out.get("realtime_change_pct"), errors="coerce")
            out["effective_change_pct"] = realtime_change.where(
                out["realtime_available"],
                pd.to_numeric(out["change_pct"], errors="coerce"),
            )
        return out, self.realtime_status(int(len(quotes)))

    def realtime_quote_for_code(self, code: str) -> pd.Series | None:
        code = _normalize_code(code)
        if code not in set(self.realtime_universe()):
            return None
        quotes = self.realtime_quotes()
        if quotes.empty or "code" not in quotes.columns:
            return None
        match = quotes[quotes["code"] == code]
        return match.iloc[0] if not match.empty else None

    def _append_realtime_daily_bar(self, code: str, daily_df: pd.DataFrame) -> pd.DataFrame:
        if daily_df.empty:
            return daily_df
        quote = self.realtime_quote_for_code(code)
        if quote is None:
            return daily_df
        snapshot_at = pd.to_datetime(quote.get("realtime_snapshot_at"), errors="coerce")
        if pd.isna(snapshot_at):
            return daily_df
        snapshot_date = snapshot_at.date()
        last_date = pd.to_datetime(daily_df["date"]).dt.date.max()
        if snapshot_date <= last_date:
            return daily_df

        price = _clean_value(quote.get("realtime_price"))
        if price is None:
            return daily_df
        raw_open = _clean_value(quote.get("realtime_open")) or price
        raw_high = _clean_value(quote.get("realtime_high")) or max(raw_open, price)
        raw_low = _clean_value(quote.get("realtime_low")) or min(raw_open, price)
        raw_close = float(price)
        raw_high = max(float(raw_high), float(raw_open), raw_close)
        raw_low = min(float(raw_low), float(raw_open), raw_close)

        last = daily_df.iloc[-1]
        last_raw_close = pd.to_numeric(pd.Series([last.get("raw_close")]), errors="coerce").iloc[0]
        last_qfq_close = pd.to_numeric(pd.Series([last.get("qfq_close")]), errors="coerce").iloc[0]
        ratio = float(last_qfq_close) / float(last_raw_close) if pd.notna(last_raw_close) and last_raw_close else 1.0
        volume_lots = _clean_value(quote.get("realtime_volume"))
        realtime_row = {column: last.get(column, None) for column in daily_df.columns}
        realtime_row.update(
            {
                "code": code,
                "market": quote.get("market") or last.get("market"),
                "date": snapshot_date,
                "raw_open": float(raw_open),
                "raw_high": raw_high,
                "raw_low": raw_low,
                "raw_close": raw_close,
                "amount": _clean_value(quote.get("realtime_amount")),
                "volume": float(volume_lots) if volume_lots is not None else None,
                "qfq_open": float(raw_open) * ratio,
                "qfq_high": raw_high * ratio,
                "qfq_low": raw_low * ratio,
                "qfq_close": raw_close * ratio,
                "turnover_rate": _clean_value(quote.get("realtime_turnover_rate")),
                "source": "tencent_realtime",
                "updated_at": quote.get("realtime_fetched_at"),
                "is_realtime": True,
                "realtime_snapshot": quote.get("realtime_snapshot"),
            }
        )
        return pd.concat([daily_df, pd.DataFrame([realtime_row])], ignore_index=True)

    def profile(self, code: str) -> dict[str, Any]:
        df = self.profiles()
        if df.empty or "code" not in df.columns:
            return {}
        code = _normalize_code(code)
        row = df[df["code"] == code]
        if row.empty:
            return {}
        data = row.iloc[0].to_dict()
        keys = [
            "code",
            "name",
            "external_industry",
            "eastmoney_industry_hierarchy",
            "concepts",
            "other_tags",
            "main_business",
            "product_types",
            "product_names",
            "market_impression",
            "core_competence",
            "industry_background",
            "business_scope",
            "classification_source",
            "business_source",
            "fetched_at",
        ]
        return {key: _clean_value(data.get(key)) for key in keys if key in data and _clean_value(data.get(key)) not in (None, "")}

    def search(self, query: str) -> list[dict[str, Any]]:
        query = query.strip().lower()
        df = self.latest_signals()
        df["_name_initials"] = df["name"].map(_pinyin_initials)
        if query:
            ascii_query = re.sub(r"[^a-z0-9]", "", query)
            code = df["code"].astype(str)
            name = df["name"].astype(str).str.lower()
            initials = df["_name_initials"].astype(str)
            mask = code.str.contains(query, na=False) | name.str.contains(query, na=False)
            if ascii_query:
                mask = mask | initials.str.contains(ascii_query, na=False)
            df = df[mask]
            if not df.empty:
                rank = pd.Series(5, index=df.index)
                code_prefix = df["code"].astype(str).str.startswith(query, na=False)
                rank.loc[code_prefix] = 0
                if ascii_query:
                    initials_prefix = df["_name_initials"].astype(str).str.startswith(ascii_query, na=False)
                    initials_contains = df["_name_initials"].astype(str).str.contains(ascii_query, na=False)
                    rank.loc[initials_prefix & rank.gt(1)] = 1
                    rank.loc[initials_contains & rank.gt(3)] = 3
                name_contains = df["name"].astype(str).str.lower().str.contains(query, na=False)
                code_contains = df["code"].astype(str).str.contains(query, na=False)
                rank.loc[name_contains & rank.gt(2)] = 2
                rank.loc[code_contains & rank.gt(4)] = 4
                df = df.assign(_rank=rank).sort_values(["_rank", "signal_score"], ascending=[True, False], na_position="last")
        cols = ["code", "name", "market", "qfq_close", "change_pct", "rps_30", "rps_50", "final_signal", "signal_source"]
        return _records(df[cols].head(30))

    def signals(self, params: dict[str, list[str]]) -> dict[str, Any]:
        df = self.latest_signals()
        latest_date = df["date"].max()
        watchlist = params.get("watchlist", ["final"])[0]
        query = params.get("q", [""])[0].strip().lower()
        sort = params.get("sort", ["signal_score"])[0]
        direction = params.get("direction", ["desc"])[0]
        try:
            sparkline_limit = int(params.get("sparkline_limit", ["60"])[0])
        except (TypeError, ValueError):
            sparkline_limit = 60
        if sparkline_limit not in {30, 60, 120, 250}:
            sparkline_limit = 60
        include_sparkline = params.get("include_sparkline", ["0"])[0].lower() in {"1", "true", "yes", "on"}
        include_watch = params.get("include_watch", ["0"])[0].lower() in {"1", "true", "yes", "on"}
        requested_tier = params.get("tier", [""])[0].strip().lower()
        requested_source = params.get("source", [""])[0].strip().lower()
        screen_metadata: dict[str, Any] | None = None
        custom_monitor_enabled: set[str] = set()

        if watchlist == "final":
            df = df[df["final_signal"] == True]
        elif watchlist == "activation":
            df = self.latest_activation_candidates(include_watch=include_watch)
            screen_metadata = _screen_metadata_for_candidates(_latest_activation_candidates_path())
        elif watchlist == "pullback-base":
            df = self.latest_pullback_base_candidates()
            screen_metadata = _screen_metadata_for_candidates(_latest_pullback_base_candidates_path())
            if not requested_tier:
                requested_tier = "primary"
        elif watchlist == "vcp":
            candidates = self.latest_enhanced_vcp_candidates()
            screen_metadata = _screen_metadata_for_candidates(_latest_enhanced_vcp_candidates_path())
            if candidates.empty:
                df = df.iloc[0:0].copy()
            else:
                candidate_cols = ["code", "_vcp_rank"]
                if "combined_source" in candidates.columns:
                    candidate_cols.append("combined_source")
                df = df.merge(candidates[candidate_cols], on="code", how="inner")
        elif watchlist == "cold-start":
            df = self.latest_cold_start_rps_candidates()
        elif watchlist == "gap-up":
            df = self.latest_gap_up_rps_candidates()
        elif watchlist == "ma-pullback":
            df = self.recent_final_rps_ma_pullbacks()
        elif watchlist == "persistent-ma-pullback":
            df = self.persistent_signal_ma_pullbacks()
        elif watchlist.startswith("custom:"):
            watch = self.get_watchlist(watchlist.split(":", 1)[1])
            codes = set(watch.get("codes", []))
            custom_monitor_enabled = {_normalize_code(code) for code in watch.get("monitor_enabled_codes", [])}
            custom_monitor_line_settings = {
                _normalize_code(code): _normalize_monitor_lines(lines)
                for code, lines in watch.get("monitor_line_settings", {}).items()
            }
            df = df[df["code"].isin(codes)]
        elif watchlist == "all":
            pass

        if watchlist == "all":
            include_sparkline = False

        if requested_tier and requested_tier != "all" and "setup_tier" in df.columns:
            df = df[df["setup_tier"].astype(str).str.lower().eq(requested_tier)].copy()
        if requested_source and requested_source != "all":
            tag_column = "activation_tags" if "activation_tags" in df.columns else "setup_tags" if "setup_tags" in df.columns else None
            if tag_column:
                df = df[df[tag_column].astype(str).str.split("|").map(lambda values: requested_source in values)].copy()

        profiles = self.profiles()
        if not profiles.empty and "code" in profiles.columns:
            profile_cols = ["code"]
            if "external_industry" in profiles.columns:
                profile_cols.append("external_industry")
            if "eastmoney_industry_hierarchy" in profiles.columns:
                profile_cols.append("eastmoney_industry_hierarchy")
            if len(profile_cols) > 1:
                industries = profiles[profile_cols].copy()
                if "external_industry" not in industries.columns:
                    industries["external_industry"] = None
                if "eastmoney_industry_hierarchy" not in industries.columns:
                    industries["eastmoney_industry_hierarchy"] = None
                hierarchy_leaf = (
                    industries["eastmoney_industry_hierarchy"]
                    .astype("string")
                    .str.split(">")
                    .str[-1]
                    .str.strip()
                )
                industries["industry"] = industries["external_industry"].where(
                    industries["external_industry"].notna()
                    & industries["external_industry"].astype(str).str.strip().ne(""),
                    hierarchy_leaf,
                )
                df = df.merge(industries[["code", "industry"]], on="code", how="left")
        if "industry" not in df.columns:
            df["industry"] = None
        if watchlist.startswith("custom:"):
            df = df.copy()
            df["monitor_enabled"] = df["code"].astype(str).map(lambda code: _normalize_code(code) in custom_monitor_enabled)
            df["monitor_lines"] = df["code"].astype(str).map(
                lambda code: (
                    custom_monitor_line_settings.get(_normalize_code(code), list(MONITOR_LINE_KEYS))
                    if _normalize_code(code) in custom_monitor_enabled
                    else []
                )
            )

        if query:
            df = df[df["code"].str.contains(query, na=False) | df["name"].astype(str).str.lower().str.contains(query, na=False)]

        df = self._attach_latest_adr_fields(df)
        df, realtime = self._merge_realtime_quotes(df)

        allowed_sort = {
            "code",
            "industry",
            "qfq_close",
            "effective_price",
            "change_pct",
            "effective_change_pct",
            "amount",
            "volume",
            "turnover_rate",
            "adr5",
            "adr10",
            "adr20",
            "realtime_price",
            "realtime_change_pct",
            "realtime_amount",
            "realtime_volume",
            "rps_20",
            "rps_30",
            "rps_50",
            "rps_120",
            "rps_250",
            "signal_score",
            "event_date",
            "setup_event_date",
            "setup_age_days",
            "setup_tier",
            "setup_status",
            "setup_score",
            "tier",
            "activation_rank",
            "activation_score",
            "activation_tags",
            "setup_rank",
            "setup_tags",
            "nearby_ema",
            "ema_deviation_pct",
            "nearby_ma",
            "ma_deviation_pct",
            "pullback_low_date",
            "signal_days_250",
            "signal_days_120",
            "signal_days_60",
            "current_rps20_or30_max",
            "current_final_signal",
            "cooldown_final_signal_days",
            "latest_offset_final_signal_days",
            "half_year_final_signal_days",
            "recent_half_year_new_high",
            "recent_one_year_new_high",
            "recent_half_year_new_high_days",
            "recent_one_year_new_high_days",
            "latest_gap_up_date",
            "latest_gap_up_pct",
            "latest_gap_close_position_pct",
            "latest_gap_close_ge_open",
            "recent_rps_hit_days",
            "recent_gap_up_days",
            "max_gap_up_pct_recent",
            "max_rps20_plus_rps30_recent",
            "extension_from_ema21_pct",
            "latest_gap_volume_ratio20",
            "volume_ratio20",
            "target_ma_slope20_pct",
            "latest_close_position_pct",
            "current_short_rps_max",
        }
        if watchlist == "activation" and sort == "signal_score":
            sort = "activation_rank"
        if watchlist == "pullback-base" and sort == "signal_score":
            sort = "setup_rank"
        if sort == "change_pct" and "effective_change_pct" in df.columns:
            sort = "effective_change_pct"
        if sort == "qfq_close" and "effective_price" in df.columns:
            sort = "effective_price"
        if watchlist == "cold-start" and sort == "signal_score":
            sort = "current_rps20_or30_max"
        if watchlist == "gap-up" and sort == "signal_score":
            sort = "latest_gap_up_date"
        if watchlist == "activation" and sort == "activation_rank" and "activation_rank" in df.columns:
            df = df.sort_values("activation_rank", ascending=True, na_position="last")
        elif watchlist == "pullback-base" and sort == "setup_rank" and "setup_rank" in df.columns:
            df = df.sort_values("setup_rank", ascending=True, na_position="last")
        elif watchlist == "gap-up" and sort == "latest_gap_up_date" and "latest_gap_up_date" in df.columns:
            sort_cols = [
                column
                for column in ["latest_gap_up_date", "max_gap_up_pct_recent", "current_rps20_or30_max"]
                if column in df.columns
            ]
            df = df.sort_values(
                sort_cols,
                ascending=[direction == "asc"] + [False] * (len(sort_cols) - 1),
                na_position="last",
            )
        elif sort in allowed_sort and sort in df.columns:
            df = df.sort_values(sort, ascending=(direction == "asc"), na_position="last")
        elif watchlist == "vcp" and "_vcp_rank" in df.columns:
            df = df.sort_values("_vcp_rank", ascending=True, na_position="last")
        elif watchlist == "ma-pullback" and "rps_30" in df.columns:
            df = df.sort_values("rps_30", ascending=False, na_position="last")
        elif watchlist == "persistent-ma-pullback" and "pullback_low_date" in df.columns:
            df = df.sort_values(
                ["pullback_low_date", "rps_30", "signal_days_120"],
                ascending=[False, False, False],
                na_position="last",
            )
        elif watchlist == "cold-start" and "current_rps20_or30_max" in df.columns:
            df = df.sort_values("current_rps20_or30_max", ascending=False, na_position="last")
        elif watchlist == "gap-up" and "latest_gap_up_date" in df.columns:
            sort_cols = [
                column
                for column in ["latest_gap_up_date", "max_gap_up_pct_recent", "current_rps20_or30_max"]
                if column in df.columns
            ]
            df = df.sort_values(
                sort_cols,
                ascending=[False] * len(sort_cols),
                na_position="last",
            )
        result_df = df.copy()
        if watchlist != "all" or include_sparkline:
            sparkline_by_code = self.sparkline_prices(result_df["code"], limit=sparkline_limit)
            result_df["sparkline_60"] = result_df["code"].map(
                lambda code: sparkline_by_code.get(_normalize_code(code), [])
            )
        if include_sparkline:
            mini_ohlc_by_code = self.mini_ohlc_bars(result_df["code"], limit=sparkline_limit)
            result_df["mini_ohlc"] = result_df["code"].map(
                lambda code: mini_ohlc_by_code.get(_normalize_code(code), [])
            )

        cols = [
            "code",
            "name",
            "sparkline_60",
            "mini_ohlc",
            "industry",
            "market",
            "date",
            "as_of_date",
            "setup_event_date",
            "event_date",
            "setup_age_days",
            "setup_tier",
            "setup_status",
            "setup_score",
            "tier",
            "activation_rank",
            "activation_tags",
            "activation_reason",
            "activation_score",
            "setup_rank",
            "setup_tags",
            "setup_reason",
            "setup_details",
            "qfq_close",
            "change_pct",
            "effective_price",
            "effective_change_pct",
            "realtime_available",
            "realtime_price",
            "realtime_change_pct",
            "realtime_change",
            "realtime_volume",
            "realtime_amount",
            "realtime_turnover_rate",
            "realtime_snapshot",
            "realtime_fetched_at",
            "realtime_source",
            "nearby_ema",
            "nearby_ema_value",
            "ema_deviation_pct",
            "extension_from_ema21_pct",
            "extension_flag",
            "latest_gap_volume_ratio20",
            "current_gap_hold_midpoint",
            "gap_rps_same_day",
            "close_to_250d_high_pct",
            "high20_pullback_pct",
            "recent_new_high_dates",
            "recent_half_year_new_high",
            "recent_one_year_new_high",
            "recent_half_year_new_high_days",
            "recent_one_year_new_high_days",
            "half_year_final_signal_days",
            "latest_offset_final_signal_days",
            "cooldown_final_signal_days",
            "latest_gap_up_date",
            "latest_gap_up_pct",
            "latest_gap_open",
            "latest_gap_high",
            "latest_gap_low",
            "latest_gap_close",
            "latest_gap_close_position_pct",
            "latest_gap_close_ge_open",
            "recent_rps_hit_days",
            "recent_rps_hit_dates",
            "recent_gap_up_days",
            "recent_gap_up_dates",
            "max_gap_up_pct_recent",
            "max_rps20_plus_rps30_recent",
            "nearby_ma",
            "ma_value_on_pullback",
            "ma_deviation_pct",
            "pullback_low_date",
            "pullback_low",
            "signal_days_250",
            "signal_days_120",
            "signal_days_60",
            "matched_signal_window",
            "ma9_vs_target_pct",
            "ma21_vs_target_pct",
            "latest_support_deviation_pct",
            "latest_support_ceiling_pct",
            "target_ma_slope20_pct",
            "latest_close_position_pct",
            "volume_ratio20",
            "bounce_confirmed",
            "close_above_ma200",
            "bullish_ma_stack",
            "current_short_rps_max",
            "latest_signal_date",
            "signal_date",
            "recent_final_signal_days",
            "recent_rps20_gt98",
            "recent_rps30_gt98",
            "recent_rps20_or_30_gt98",
            "max_rps20_20d",
            "max_rps30_20d",
            "amount",
            "volume",
            "turnover_rate",
            "adr5",
            "adr10",
            "adr20",
            "rps_20",
            "rps_30",
            "rps_50",
            "rps_120",
            "rps_250",
            "current_rps20_or30_max",
            "primary_rps_threshold",
            "current_final_signal",
            "final_signal",
            "signal_source",
            "signal_score",
            "qsxg_final",
            "mrgc_watch_final",
            "monitor_enabled",
            "monitor_lines",
        ]
        return {
            "latest_date": latest_date.isoformat(),
            "count": int(len(df)),
            "realtime": realtime,
            "screen": screen_metadata,
            "rows": _records(result_df[[col for col in cols if col in result_df.columns]]),
        }

    def anchor_settings(self) -> dict[str, list[str]]:
        if not ANCHOR_SETTINGS_PATH.exists():
            return {}
        data = json.loads(ANCHOR_SETTINGS_PATH.read_text(encoding="utf-8"))
        return {
            _normalize_code(code): sorted(dict.fromkeys(str(item)[:10] for item in anchors if str(item).strip()))[:3]
            for code, anchors in data.items()
            if isinstance(anchors, list)
        }

    def save_anchor_settings(self, rows: dict[str, list[str]]) -> None:
        cleaned = {
            _normalize_code(code): sorted(dict.fromkeys(anchor[:10] for anchor in anchors if anchor))[:3]
            for code, anchors in rows.items()
            if anchors
        }
        ANCHOR_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        ANCHOR_SETTINGS_PATH.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")

    def saved_anchors(self, code: str) -> list[str]:
        return self.anchor_settings().get(_normalize_code(code), [])

    def _valid_trading_dates(self, code: str) -> set[str]:
        path = DATA_DIR / "daily_qfq" / f"{_normalize_code(code)}.parquet"
        if not path.exists():
            raise ValueError(f"missing daily data for {_normalize_code(code)}")
        df = pd.read_parquet(path, columns=["date"])
        return set(pd.to_datetime(df["date"]).dt.date.astype(str))

    def update_anchor(self, code: str, anchor: str, action: str) -> dict[str, Any]:
        code = _normalize_code(code)
        anchor = str(anchor).strip()[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", anchor):
            raise ValueError("anchor date must use YYYY-MM-DD")
        if anchor not in self._valid_trading_dates(code):
            raise ValueError(f"{anchor} is not a trading date for {code}")

        settings = self.anchor_settings()
        anchors = settings.get(code, [])
        exists = anchor in anchors
        if action == "toggle":
            action = "remove" if exists else "add"
        if action == "remove":
            anchors = [item for item in anchors if item != anchor]
        elif action == "add":
            if not exists and len(anchors) >= 3:
                raise ValueError("each stock can have at most 3 anchor days")
            anchors = sorted(dict.fromkeys(anchors + [anchor]))[:3]
        else:
            raise ValueError("action must be add, remove, or toggle")

        if anchors:
            settings[code] = anchors
        else:
            settings.pop(code, None)
        self.save_anchor_settings(settings)
        return {"code": code, "anchors": anchors}

    def index_chart(self, code: str, anchors: list[str] | None = None, limit: int = 260, frequency: str = "daily") -> dict[str, Any]:
        code = _normalize_code(code)
        frequency = str(frequency or "daily").lower()
        if frequency not in {"daily", "weekly"}:
            raise ValueError("frequency must be daily or weekly")
        path = self.index_daily_path(code)
        if not path.exists():
            raise ValueError(f"missing index daily data for {code}")

        raw = pd.read_parquet(path)
        raw["date"] = pd.to_datetime(raw["date"]).dt.date
        raw = raw.sort_values("date").reset_index(drop=True)
        daily_df = pd.DataFrame(
            {
                "code": raw["index_code"].astype(str).str.zfill(6) if "index_code" in raw.columns else code,
                "market": raw.get("market"),
                "date": raw["date"],
                "raw_open": pd.to_numeric(raw["open"], errors="coerce"),
                "raw_high": pd.to_numeric(raw["high"], errors="coerce"),
                "raw_low": pd.to_numeric(raw["low"], errors="coerce"),
                "raw_close": pd.to_numeric(raw["close"], errors="coerce"),
                "qfq_open": pd.to_numeric(raw["open"], errors="coerce"),
                "qfq_high": pd.to_numeric(raw["high"], errors="coerce"),
                "qfq_low": pd.to_numeric(raw["low"], errors="coerce"),
                "qfq_close": pd.to_numeric(raw["close"], errors="coerce"),
                "amount": pd.to_numeric(raw.get("amount"), errors="coerce"),
                "volume": pd.to_numeric(raw.get("volume"), errors="coerce"),
                "source": raw.get("source"),
            }
        )
        daily_df["turnover_rate"] = pd.NA
        daily_df = daily_df[daily_df["qfq_close"].notna()].reset_index(drop=True)
        if daily_df.empty:
            raise ValueError(f"empty index daily data for {code}")

        valid_dates = set(daily_df["date"].astype(str))
        cleaned_anchors = []
        for anchor in (anchors or [])[:3]:
            anchor = anchor.strip()
            if not anchor:
                continue
            if anchor not in valid_dates:
                available = daily_df.loc[daily_df["date"].astype(str).between(anchor[:10], "9999-12-31"), "date"].head(3).astype(str).tolist()
                before = daily_df.loc[daily_df["date"].astype(str) < anchor[:10], "date"].tail(3).astype(str).tolist()
                raise ValueError(f"anchor {anchor} is not an index trading date. nearby dates: {before + available}")
            cleaned_anchors.append(anchor)
        cleaned_anchors = sorted(dict.fromkeys(cleaned_anchors))

        df = _aggregate_weekly_bars(daily_df) if frequency == "weekly" else daily_df.copy()
        start_idx = 0 if limit <= 0 else max(0, len(df) - limit)

        calc = df.copy()
        calc["ma9"] = calc["qfq_close"].rolling(9, min_periods=1).mean()
        calc["ma21"] = calc["qfq_close"].rolling(21, min_periods=1).mean()
        calc["ma50"] = calc["qfq_close"].rolling(50, min_periods=1).mean()
        calc["ma200"] = calc["qfq_close"].rolling(200, min_periods=1).mean()
        calc["ema9"] = calc["qfq_close"].ewm(span=9, adjust=False).mean()
        calc["ema21"] = calc["qfq_close"].ewm(span=21, adjust=False).mean()
        calc["ema50"] = calc["qfq_close"].ewm(span=50, adjust=False).mean()
        dif = _ema(calc["qfq_close"], 12) - _ema(calc["qfq_close"], 26)
        dea = _ema(dif, 9)
        calc["macd_dif"] = dif
        calc["macd_dea"] = dea
        calc["macd_hist"] = 2 * (dif - dea)
        calc = _volume_patterns(calc)
        calc = _add_rolling_high_drawdown_marker(calc)
        calc = calc.iloc[start_idx:].copy()

        last = daily_df.iloc[-1]
        prev = daily_df.iloc[-2] if len(daily_df) >= 2 else None
        base20 = daily_df.iloc[-21] if len(daily_df) >= 21 else None
        prev_close = float(prev["qfq_close"]) if prev is not None and pd.notna(prev["qfq_close"]) else None
        base20_close = float(base20["qfq_close"]) if base20 is not None and pd.notna(base20["qfq_close"]) else None
        universe = self.index_universe()
        meta = universe[universe["code"] == code].tail(1)
        meta_row = meta.iloc[0].to_dict() if not meta.empty else {}
        close = float(last["qfq_close"])
        columns = [
            "date",
            "raw_close",
            "qfq_open",
            "qfq_high",
            "qfq_low",
            "qfq_close",
            "amount",
            "volume",
            "turnover_rate",
            "ma9",
            "ma21",
            "ma50",
            "ma200",
            "ema9",
            "ema21",
            "ema50",
            "mavol50",
            "volume_pattern",
            "volume_color",
            "macd_dif",
            "macd_dea",
            "macd_hist",
            "hhv200_drawdown_pct",
        ]
        return {
            "stock": {
                "code": code,
                "name": _clean_value(meta_row.get("name")) or _clean_value(raw.iloc[-1].get("index_name")) or code,
                "market": _clean_value(meta_row.get("market")) or _clean_value(last.get("market")),
                "date": _clean_value(last.get("date")),
                "qfq_close": close,
                "change_pct": (close / prev_close - 1) * 100 if prev_close else None,
                "ret20_pct": (close / base20_close - 1) * 100 if base20_close else None,
                "base20_date": _clean_value(base20.get("date")) if base20 is not None else None,
                "signal_source": "指数",
                "signal_score": None,
                "asset_type": "index",
                "source": _clean_value(last.get("source")),
                "segment": _clean_value(meta_row.get("segment")),
                "role": _clean_value(meta_row.get("role")),
            },
            "frequency": frequency,
            "anchors": cleaned_anchors,
            "rows": _records(calc[[col for col in columns if col in calc.columns]]),
        }

    def chart(
        self,
        code: str,
        anchors: list[str] | None = None,
        limit: int = 260,
        frequency: str = "daily",
        asset: str = "stock",
    ) -> dict[str, Any]:
        code = _normalize_code(code)
        frequency = str(frequency or "daily").lower()
        if frequency not in {"daily", "weekly"}:
            raise ValueError("frequency must be daily or weekly")
        if str(asset or "").lower() == "index":
            return self.index_chart(code, anchors=anchors, limit=limit, frequency=frequency)
        path = DATA_DIR / "daily_qfq" / f"{code}.parquet"
        if not path.exists():
            index_path = self.index_daily_path(code)
            if index_path.exists():
                return self.index_chart(code, anchors=anchors, limit=limit, frequency=frequency)
            raise ValueError(f"未找到股票日线数据: {code}")

        daily_df = pd.read_parquet(path)
        daily_df["date"] = pd.to_datetime(daily_df["date"]).dt.date
        daily_df = daily_df.sort_values("date").reset_index(drop=True)
        if frequency == "daily":
            daily_df = self._append_realtime_daily_bar(code, daily_df)
        valid_dates = set(daily_df["date"].astype(str))
        cleaned_anchors = []
        if anchors is None:
            anchors = self.saved_anchors(code)
        for anchor in anchors[:3]:
            anchor = anchor.strip()
            if not anchor:
                continue
            if anchor not in valid_dates:
                available = daily_df.loc[daily_df["date"].astype(str).between(anchor[:10], "9999-12-31"), "date"].head(3).astype(str).tolist()
                before = daily_df.loc[daily_df["date"].astype(str) < anchor[:10], "date"].tail(3).astype(str).tolist()
                raise ValueError(f"锚点 {anchor} 不是交易日。附近可用日期: {before + available}")
            cleaned_anchors.append(anchor)
        cleaned_anchors = sorted(dict.fromkeys(cleaned_anchors))

        df = _aggregate_weekly_bars(daily_df) if frequency == "weekly" else daily_df.copy()
        start_idx = 0 if limit <= 0 else max(0, len(df) - limit)

        calc = df.copy()
        calc["ma9"] = calc["qfq_close"].rolling(9, min_periods=1).mean()
        calc["ma21"] = calc["qfq_close"].rolling(21, min_periods=1).mean()
        calc["ma50"] = calc["qfq_close"].rolling(50, min_periods=1).mean()
        calc["ma200"] = calc["qfq_close"].rolling(200, min_periods=1).mean()
        calc["ema9"] = calc["qfq_close"].ewm(span=9, adjust=False).mean()
        calc["ema21"] = calc["qfq_close"].ewm(span=21, adjust=False).mean()
        calc["ema50"] = calc["qfq_close"].ewm(span=50, adjust=False).mean()
        dif = _ema(calc["qfq_close"], 12) - _ema(calc["qfq_close"], 26)
        dea = _ema(dif, 9)
        calc["macd_dif"] = dif
        calc["macd_dea"] = dea
        calc["macd_hist"] = 2 * (dif - dea)
        calc = _volume_patterns(calc)
        calc = _add_rolling_high_drawdown_marker(calc)
        if frequency == "daily":
            calc = _add_low44_surge_marker(calc)

        for idx, anchor in enumerate(cleaned_anchors, start=1):
            anchor_date = pd.to_datetime(anchor).date()
            mask = calc["date"] >= anchor_date
            avwap_amount = (
                calc.loc[mask, "_avwap_amount"]
                if "_avwap_amount" in calc.columns
                else calc.loc[mask, "amount"] * calc.loc[mask, "qfq_close"] / calc.loc[mask, "raw_close"]
            )
            numerator = avwap_amount.cumsum()
            denominator = (calc.loc[mask, "volume"] * 100).cumsum()
            calc.loc[mask, f"avwap_{idx}"] = numerator / denominator

        if frequency == "daily":
            factors = self.factors()
            factor = factors[factors["code"] == code]
            calc = calc.merge(factor.drop(columns=["code"]), on="date", how="left", suffixes=("", "_factor"))
            if "turnover_rate_factor" in calc.columns:
                if "turnover_rate" in calc.columns:
                    calc["turnover_rate"] = calc["turnover_rate"].where(calc["turnover_rate"].notna(), calc["turnover_rate_factor"])
                else:
                    calc["turnover_rate"] = calc["turnover_rate_factor"]
                calc = calc.drop(columns=["turnover_rate_factor"])
        calc = calc.iloc[start_idx:].copy()

        latest = self.latest_signals()
        meta = latest[latest["code"] == code]
        meta_row = meta.iloc[0].to_dict() if not meta.empty else {"code": code}
        quote = self.realtime_quote_for_code(code)
        if quote is not None:
            for key in [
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
                "realtime_snapshot",
                "realtime_fetched_at",
                "realtime_source",
                "realtime_active",
            ]:
                if key in quote:
                    meta_row[key] = quote.get(key)
            meta_row["realtime_available"] = pd.notna(quote.get("realtime_price"))
            meta_row["effective_price"] = quote.get("realtime_price")
            meta_row["effective_change_pct"] = quote.get("realtime_change_pct")
        else:
            meta_row["realtime_available"] = False
            meta_row["effective_price"] = meta_row.get("qfq_close")
            meta_row["effective_change_pct"] = meta_row.get("change_pct")
        latest_raw_close = pd.to_numeric(daily_df["raw_close"], errors="coerce").dropna()
        raw_close_for_cap = float(latest_raw_close.iloc[-1]) if not latest_raw_close.empty else None
        capital = self.share_capital()
        capital_row = capital[capital["code"] == code].tail(1)
        if raw_close_for_cap is not None and not capital_row.empty:
            total_shares = capital_row.iloc[0].get("total_shares")
            float_shares = capital_row.iloc[0].get("float_shares")
            meta_row["total_market_cap"] = (
                raw_close_for_cap * float(total_shares)
                if pd.notna(total_shares) and float(total_shares) > 0
                else None
            )
            meta_row["float_market_cap"] = (
                raw_close_for_cap * float(float_shares)
                if pd.notna(float_shares) and float(float_shares) > 0
                else None
            )
            meta_row["share_capital_report_date"] = capital_row.iloc[0].get("report_date")
        else:
            meta_row["total_market_cap"] = None
            meta_row["float_market_cap"] = None
            meta_row["share_capital_report_date"] = None
        columns = [
            "date",
            "raw_close",
            "qfq_open",
            "qfq_high",
            "qfq_low",
            "qfq_close",
            "amount",
            "volume",
            "turnover_rate",
            "ma9",
            "ma21",
            "ma50",
            "ma200",
            "ema9",
            "ema21",
            "ema50",
            "mavol50",
            "volume_pattern",
            "volume_color",
            "macd_dif",
            "macd_dea",
            "macd_hist",
            "hhv200_drawdown_pct",
            "low44_surge_pct",
            "is_realtime",
            "realtime_snapshot",
        ] + [f"avwap_{i}" for i in range(1, len(cleaned_anchors) + 1)]
        if frequency == "daily":
            columns.extend(["rps_30", "rps_50", "rps_120", "rps_250"])
        return {
            "stock": {
                key: _clean_value(meta_row.get(key))
                for key in [
                    "code",
                    "name",
                    "market",
                    "date",
                    "qfq_close",
                    "change_pct",
                    "effective_price",
                    "effective_change_pct",
                    "realtime_available",
                    "realtime_price",
                    "realtime_change_pct",
                    "realtime_change",
                    "realtime_volume",
                    "realtime_amount",
                    "realtime_turnover_rate",
                    "realtime_snapshot",
                    "realtime_fetched_at",
                    "realtime_source",
                    "signal_source",
                    "signal_score",
                    "total_market_cap",
                    "float_market_cap",
                    "share_capital_report_date",
                ]
            },
            "frequency": frequency,
            "anchors": cleaned_anchors,
            "rows": _records(calc[[col for col in columns if col in calc.columns]]),
        }

    def run_screener(self, body: dict[str, Any]) -> dict[str, Any]:
        df = self.latest_signals()
        for col in ["rps_30", "rps_50", "rps_120", "rps_250"]:
            value = body.get(col)
            if value not in (None, ""):
                df = df[df[col] >= float(value)]
        if body.get("final_signal"):
            df = df[df["final_signal"] == True]
        source = body.get("signal_source")
        if source and source != "any":
            df = df[df["signal_source"].astype(str).str.contains(source, na=False)]
        if body.get("above_ma50") or body.get("above_ma200"):
            codes = []
            for code in df["code"].tolist():
                p = DATA_DIR / "daily_qfq" / f"{code}.parquet"
                if not p.exists():
                    continue
                hist = pd.read_parquet(p, columns=["qfq_close"]).tail(220)
                close = hist["qfq_close"].iloc[-1]
                ok = True
                if body.get("above_ma50"):
                    ok = ok and close >= hist["qfq_close"].tail(50).mean()
                if body.get("above_ma200"):
                    ok = ok and close >= hist["qfq_close"].tail(200).mean()
                if ok:
                    codes.append(code)
            df = df[df["code"].isin(codes)]
        df = df.sort_values(["rps_30", "signal_score"], ascending=False, na_position="last")
        cols = ["code", "name", "qfq_close", "change_pct", "rps_30", "rps_50", "rps_120", "rps_250", "signal_source", "signal_score", "final_signal"]
        return {"count": int(len(df)), "rows": _records(df[cols].head(500))}

    def watchlists(self) -> list[dict[str, Any]]:
        if not WATCHLIST_PATH.exists():
            self.save_watchlists(
                [
                    {"id": "final", "name": "最终信号", "system": True, "codes": []},
                    {"id": "manual", "name": "手工观察", "system": False, "codes": []},
                ]
            )
        return self._normalize_watchlists(json.loads(WATCHLIST_PATH.read_text(encoding="utf-8")))

    def save_watchlists(self, rows: list[dict[str, Any]]) -> None:
        WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        WATCHLIST_PATH.write_text(json.dumps(self._normalize_watchlists(rows), ensure_ascii=False, indent=2), encoding="utf-8")

    def _normalize_watchlists(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized_rows: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            codes = sorted(dict.fromkeys(_normalize_code(code) for code in item.get("codes", [])))
            code_set = set(codes)
            monitor_enabled = sorted(
                code
                for code in dict.fromkeys(_normalize_code(code) for code in item.get("monitor_enabled_codes", []))
                if code in code_set
            )
            raw_line_settings = item.get("monitor_line_settings", {})
            monitor_line_settings = {}
            if isinstance(raw_line_settings, dict):
                monitor_line_settings = {
                    _normalize_code(code): lines
                    for code, lines in (
                        (_normalize_code(code), _normalize_monitor_lines(lines))
                        for code, lines in raw_line_settings.items()
                    )
                    if code in code_set and lines
                }
            item["codes"] = codes
            if not item.get("system") or "monitor_enabled_codes" in item:
                item["monitor_enabled_codes"] = monitor_enabled
            if not item.get("system") or "monitor_line_settings" in item:
                item["monitor_line_settings"] = monitor_line_settings
            normalized_rows.append(item)
        return normalized_rows

    def get_watchlist(self, watchlist_id: str) -> dict[str, Any]:
        for row in self.watchlists():
            if row["id"] == watchlist_id:
                return row
        return {"id": watchlist_id, "name": watchlist_id, "codes": [], "monitor_enabled_codes": [], "monitor_line_settings": {}}

    def set_watchlist_monitor_enabled(
        self,
        watchlist_id: str,
        code: str,
        enabled: bool,
        lines: Any | None = None,
    ) -> dict[str, Any]:
        code = _normalize_code(code)
        rows = self.watchlists()
        for row in rows:
            if row["id"] != watchlist_id:
                continue
            if row.get("system"):
                raise ValueError("system watchlist cannot be modified")
            codes = {_normalize_code(item) for item in row.get("codes", [])}
            if code not in codes:
                raise ValueError("stock is not in watchlist")
            enabled_codes = {_normalize_code(item) for item in row.get("monitor_enabled_codes", [])}
            line_settings = dict(row.get("monitor_line_settings", {}))
            normalized_lines = _normalize_monitor_lines(lines) if lines is not None else list(MONITOR_LINE_KEYS)
            if enabled and not normalized_lines:
                enabled = False
            if enabled:
                enabled_codes.add(code)
                line_settings[code] = normalized_lines
            else:
                enabled_codes.discard(code)
                line_settings.pop(code, None)
            row["monitor_enabled_codes"] = sorted(enabled_codes & codes)
            row["monitor_line_settings"] = {
                item_code: _normalize_monitor_lines(item_lines)
                for item_code, item_lines in line_settings.items()
                if item_code in codes and _normalize_monitor_lines(item_lines)
            }
            self.save_watchlists(rows)
            return {"rows": self.watchlists(), "code": code, "monitor_enabled": enabled, "monitor_lines": normalized_lines if enabled else []}
        raise ValueError("watchlist not found")


STORE = DataStore()


class AppServer(ThreadingHTTPServer):
    allow_reuse_address = True


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        if sys.stderr is None:
            return
        try:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))
        except (AttributeError, OSError, ValueError):
            return

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, payload: Any, status: int = 200) -> None:
        data = _json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, message: str, status: int = 400) -> None:
        self.send_json({"error": message}, status)

    def send_html_file(self, path: Path) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_report_html_file(self, path: Path, report_key: str) -> None:
        data = _report_html_with_return_links(path, report_key).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_report_asset_file(self, path: Path) -> None:
        data = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            params = parse_qs(parsed.query)
            if path == "/api/meta/status":
                latest = STORE.latest_signals()
                latest_date = latest["date"].max()
                self.send_json(
                    {
                        "latest_date": latest_date.isoformat(),
                        "stock_count": int(len(latest)),
                        "final_signal_count": int(latest["final_signal"].sum()),
                        "realtime": STORE.realtime_status(),
                        "market_health": _market_health_status(latest_date),
                    }
                )
                return
            if path == "/api/stocks/search":
                self.send_json({"rows": STORE.search(params.get("q", [""])[0])})
                return
            if path.startswith("/api/profile/"):
                code = unquote(path.rsplit("/", 1)[-1])
                self.send_json({"profile": STORE.profile(code)})
                return
            if path == "/api/signals/latest":
                self.send_json(STORE.signals(params))
                return
            if path == "/api/index-strength":
                self.send_json(STORE.index_strength())
                return
            if path == "/api/watchlists":
                self.send_json({"rows": STORE.watchlists()})
                return
            if path == "/api/reports/market-decision":
                report = _latest_market_decision_report()
                self.send_json({"report": {key: value for key, value in report.items() if key != "path"} if report else None})
                return
            if path == "/api/reports/profile-industry":
                report = _latest_profile_industry_report()
                self.send_json({"report": {key: value for key, value in report.items() if key != "path"} if report else None})
                return
            if path == "/api/reports/market-health":
                report = _latest_market_health_report()
                self.send_json({"report": {key: value for key, value in report.items() if key != "path"} if report else None})
                return
            if path == "/reports/market-decision":
                report = _latest_market_decision_report()
                if not report:
                    self.send_error(HTTPStatus.NOT_FOUND, "Market decision report not found")
                    return
                self.send_report_html_file(Path(report["path"]), "market-decision")
                return
            if path.startswith("/reports/market-decision/assets/"):
                asset_name = unquote(path.rsplit("/", 1)[-1])
                asset_path = _report_asset_path("market-decision", asset_name)
                if not asset_path:
                    self.send_error(HTTPStatus.NOT_FOUND, "Market decision report asset not found")
                    return
                self.send_report_asset_file(asset_path)
                return
            if path == "/reports/profile-industry":
                report = _latest_profile_industry_report()
                if not report:
                    self.send_error(HTTPStatus.NOT_FOUND, "Final signal profile industry report not found")
                    return
                self.send_report_html_file(Path(report["path"]), "profile-industry")
                return
            if path.startswith("/reports/profile-industry/assets/"):
                asset_name = unquote(path.rsplit("/", 1)[-1])
                asset_path = _report_asset_path("profile-industry", asset_name)
                if not asset_path:
                    self.send_error(HTTPStatus.NOT_FOUND, "Final signal profile industry report asset not found")
                    return
                self.send_report_asset_file(asset_path)
                return
            if path == "/reports/market-health":
                report = _latest_market_health_report()
                if not report:
                    self.send_error(HTTPStatus.NOT_FOUND, "Market health report not found")
                    return
                self.send_report_html_file(Path(report["path"]), "market-health")
                return
            if path.startswith("/reports/market-health/assets/"):
                asset_name = unquote(path.rsplit("/", 1)[-1])
                asset_path = _report_asset_path("market-health", asset_name)
                if not asset_path:
                    self.send_error(HTTPStatus.NOT_FOUND, "Market health report asset not found")
                    return
                self.send_report_asset_file(asset_path)
                return
            if path.startswith("/api/anchors/"):
                code = unquote(path.rsplit("/", 1)[-1])
                self.send_json({"code": _normalize_code(code), "anchors": STORE.saved_anchors(code)})
                return
            if path.startswith("/api/chart/"):
                code = unquote(path.rsplit("/", 1)[-1])
                anchors = [item for raw in params.get("anchors", []) for item in raw.split(",")] if "anchors" in params else None
                limit = int(params.get("limit", ["260"])[0])
                frequency = params.get("freq", params.get("frequency", ["daily"]))[0]
                asset = params.get("asset", params.get("type", ["stock"]))[0]
                self.send_json(STORE.chart(code, anchors, limit=limit, frequency=frequency, asset=asset))
                return
            if path == "/":
                self.path = "/index.html"
            return super().do_GET()
        except Exception as exc:
            traceback.print_exc()
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        try:
            parsed = urlparse(self.path)
            body = self.read_body()
            if parsed.path == "/api/screener/run":
                self.send_json(STORE.run_screener(body))
                return
            if parsed.path.startswith("/api/anchors/"):
                code = unquote(parsed.path.rsplit("/", 1)[-1])
                self.send_json(STORE.update_anchor(code, body.get("date", ""), body.get("action", "toggle")))
                return
            if parsed.path == "/api/watchlists":
                rows = STORE.watchlists()
                name = str(body.get("name", "")).strip() or "未命名股票池"
                new_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", body.get("id", name)).strip("-").lower() or f"watchlist-{len(rows)+1}"
                rows.append({"id": new_id, "name": name, "system": False, "codes": [], "monitor_enabled_codes": [], "monitor_line_settings": {}})
                STORE.save_watchlists(rows)
                self.send_json({"rows": rows})
                return
            if parsed.path.startswith("/api/watchlists/") and parsed.path.endswith("/monitor"):
                parts = parsed.path.split("/")
                if len(parts) < 7 or parts[4] != "stocks":
                    self.send_error_json("invalid watchlist monitor path", HTTPStatus.BAD_REQUEST)
                    return
                watchlist_id = unquote(parts[3])
                code = unquote(parts[5])
                enabled = bool(body.get("enabled"))
                lines = body.get("lines") if "lines" in body else None
                self.send_json(STORE.set_watchlist_monitor_enabled(watchlist_id, code, enabled, lines))
                return
            if parsed.path.startswith("/api/watchlists/") and parsed.path.endswith("/stocks"):
                watchlist_id = parsed.path.split("/")[3]
                rows = STORE.watchlists()
                codes = [_normalize_code(code) for code in body.get("codes", [])]
                valid = set(STORE.latest_signals()["code"])
                invalid = [code for code in codes if code not in valid]
                for row in rows:
                    if row["id"] == watchlist_id and not row.get("system"):
                        row["codes"] = sorted(set(row.get("codes", [])) | {code for code in codes if code in valid})
                STORE.save_watchlists(rows)
                self.send_json({"rows": rows, "invalid": invalid})
                return
            self.send_error_json("Unknown endpoint", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            traceback.print_exc()
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:
        try:
            parsed = urlparse(self.path)
            body = self.read_body()
            if parsed.path.startswith("/api/watchlists/"):
                watchlist_id = parsed.path.rsplit("/", 1)[-1]
                rows = STORE.watchlists()
                for row in rows:
                    if row["id"] == watchlist_id and not row.get("system"):
                        row["name"] = str(body.get("name", row["name"])).strip() or row["name"]
                        if "codes" in body:
                            valid = set(STORE.latest_signals()["code"])
                            row["codes"] = sorted({_normalize_code(code) for code in body["codes"] if _normalize_code(code) in valid})
                        if "monitor_enabled_codes" in body:
                            row["monitor_enabled_codes"] = [_normalize_code(code) for code in body["monitor_enabled_codes"]]
                        if "monitor_line_settings" in body and isinstance(body["monitor_line_settings"], dict):
                            row["monitor_line_settings"] = {
                                _normalize_code(code): _normalize_monitor_lines(lines)
                                for code, lines in body["monitor_line_settings"].items()
                            }
                STORE.save_watchlists(rows)
                self.send_json({"rows": rows})
                return
            self.send_error_json("Unknown endpoint", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:
        try:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/watchlists/") and "/stocks/" in parsed.path:
                parts = parsed.path.split("/")
                if len(parts) < 6:
                    self.send_error_json("invalid watchlist stock path", HTTPStatus.BAD_REQUEST)
                    return
                watchlist_id = unquote(parts[3])
                code = _normalize_code(unquote(parts[5]))
                rows = STORE.watchlists()
                removed = False
                found = False
                for row in rows:
                    if row["id"] == watchlist_id:
                        found = True
                        if row.get("system"):
                            self.send_error_json("system watchlist cannot be modified", HTTPStatus.BAD_REQUEST)
                            return
                        before = set(row.get("codes", []))
                        after = sorted(item for item in before if _normalize_code(item) != code)
                        removed = len(after) != len(before)
                        row["codes"] = after
                        row["monitor_enabled_codes"] = sorted(
                            item for item in row.get("monitor_enabled_codes", []) if _normalize_code(item) != code
                        )
                        line_settings = dict(row.get("monitor_line_settings", {}))
                        line_settings.pop(code, None)
                        row["monitor_line_settings"] = line_settings
                        break
                if not found:
                    self.send_error_json("watchlist not found", HTTPStatus.NOT_FOUND)
                    return
                STORE.save_watchlists(rows)
                self.send_json({"rows": rows, "removed": removed, "code": code})
                return
            if parsed.path.startswith("/api/watchlists/"):
                watchlist_id = parsed.path.rsplit("/", 1)[-1]
                rows = [row for row in STORE.watchlists() if row["id"] != watchlist_id or row.get("system")]
                STORE.save_watchlists(rows)
                self.send_json({"rows": rows})
                return
            self.send_error_json("Unknown endpoint", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    host = os.environ.get("STOCK_APP_HOST", "127.0.0.1")
    server = AppServer((host, port), Handler)
    if sys.stdout is not None:
        try:
            print(f"Stock analysis app running at http://{host}:{port}")
        except (AttributeError, OSError, ValueError):
            pass
    server.serve_forever()


if __name__ == "__main__":
    main()
