from __future__ import annotations

import json
import math
import os
import sys
import traceback
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from time import sleep
from typing import Any
from urllib.request import Request, urlopen

import pandas as pd

from src.portfolio_monitor import load_dotenv, save_json
from src.realtime_quotes import fetch_tencent_realtime_quotes, normalize_code


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_STATE_DIR = PROJECT_ROOT / "stock_analysis_app"
WATCHLIST_PATH = APP_STATE_DIR / "watchlists.json"
ANCHOR_SETTINGS_PATH = APP_STATE_DIR / "anchor_settings.json"
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_STATE_PATH = DATA_DIR / "watchlist" / "pullback_alert_state.json"
DEFAULT_WATCHLIST_ID = "watchlist-2"
MONITOR_LINE_KEYS = ("ema9", "ema21", "avwap")
CHINA_TZ = timezone(timedelta(hours=8))
TRADING_WINDOWS = (
    (time(9, 30), time(11, 30)),
    (time(13, 0), time(15, 0)),
)


@dataclass(frozen=True)
class WatchLine:
    code: str
    name: str
    line_id: str
    label: str
    value: float


@dataclass(frozen=True)
class WatchEvent:
    event_id: str
    event_type: str
    code: str
    name: str
    label: str
    price: float
    line_value: float
    distance_pct: float
    message: str

    @property
    def state_key(self) -> str:
        return f"{self.code}:{self.event_type}:{self.label}"


def now_china() -> datetime:
    return datetime.now(CHINA_TZ)


def is_trading_day(moment: datetime | None = None) -> bool:
    current = moment or now_china()
    return current.weekday() < 5


def is_trading_window(moment: datetime | None = None) -> bool:
    current = moment or now_china()
    if not is_trading_day(current):
        return False
    current_time = current.time()
    return any(start <= current_time <= end for start, end in TRADING_WINDOWS)


def seconds_until_next_trading_window(moment: datetime | None = None) -> int:
    current = moment or now_china()
    local = current.astimezone(CHINA_TZ)
    if is_trading_window(local):
        return 0
    for day_offset in range(0, 8):
        candidate_date = local.date() + timedelta(days=day_offset)
        if candidate_date.weekday() >= 5:
            continue
        for start, _ in TRADING_WINDOWS:
            candidate = datetime.combine(candidate_date, start, tzinfo=CHINA_TZ)
            if candidate > local:
                return max(1, int((candidate - local).total_seconds()))
    return 3600


def _number(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(result) or math.isinf(result):
        return default
    return result


def _date_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return pd.Timestamp(value).date().isoformat()
    except (TypeError, ValueError):
        return None


def load_watchlist_codes(watchlist_id: str = DEFAULT_WATCHLIST_ID, path: Path = WATCHLIST_PATH) -> list[str]:
    if watchlist_id.startswith("custom:"):
        watchlist_id = watchlist_id.split(":", 1)[1]
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if watchlist_id == "all-custom":
        codes: list[str] = []
        for row in rows:
            if not row.get("system"):
                codes.extend(row.get("monitor_enabled_codes", []))
        return sorted(dict.fromkeys(normalize_code(code) for code in codes))
    for row in rows:
        if row.get("id") == watchlist_id:
            codes = {normalize_code(code) for code in row.get("codes", [])}
            enabled = [normalize_code(code) for code in row.get("monitor_enabled_codes", [])]
            return sorted(dict.fromkeys(code for code in enabled if code in codes))
    return []


def _normalize_monitor_lines(lines: Any) -> list[str]:
    if not isinstance(lines, list):
        return list(MONITOR_LINE_KEYS)
    allowed = set(MONITOR_LINE_KEYS)
    return [line for line in dict.fromkeys(str(item).strip().lower() for item in lines) if line in allowed]


def load_watchlist_line_settings(
    watchlist_id: str = DEFAULT_WATCHLIST_ID,
    path: Path = WATCHLIST_PATH,
) -> dict[str, list[str]]:
    if watchlist_id.startswith("custom:"):
        watchlist_id = watchlist_id.split(":", 1)[1]
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    combined: dict[str, list[str]] = {}
    for row in rows:
        if row.get("system"):
            continue
        if watchlist_id not in {"all-custom", row.get("id")}:
            continue
        codes = {normalize_code(code) for code in row.get("codes", [])}
        enabled = [normalize_code(code) for code in row.get("monitor_enabled_codes", []) if normalize_code(code) in codes]
        raw_settings = row.get("monitor_line_settings", {})
        settings = raw_settings if isinstance(raw_settings, dict) else {}
        for code in enabled:
            combined[code] = _normalize_monitor_lines(settings.get(code, list(MONITOR_LINE_KEYS)))
    return combined


def is_line_selected(line: WatchLine, selected: list[str]) -> bool:
    selected_set = set(selected)
    if line.line_id in {"ema9", "ema21"}:
        return line.line_id in selected_set
    if line.line_id.startswith("avwap_"):
        return "avwap" in selected_set
    return True


def load_anchor_settings(path: Path = ANCHOR_SETTINGS_PATH) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    settings: dict[str, list[str]] = {}
    for code, anchors in data.items():
        if not isinstance(anchors, list):
            continue
        cleaned = [_date for item in anchors if (_date := _date_text(item))]
        if cleaned:
            settings[normalize_code(code)] = sorted(dict.fromkeys(cleaned))[:3]
    return settings


def load_alert_state(path: Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "lines": {}, "sent": {}, "last_evaluated_at": None, "sent_count": 0}
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("version", 1)
    state.setdefault("lines", {})
    state.setdefault("sent", {})
    state.setdefault("sent_count", 0)
    return state


def get_bark_endpoint(dotenv_path: Path = PROJECT_ROOT / ".env") -> str | None:
    value = os.environ.get("BARK_DEVICE_KEY") or os.environ.get("BARK_URL")
    if not value:
        env = load_dotenv(dotenv_path)
        value = env.get("BARK_DEVICE_KEY") or env.get("BARK_URL")
    if not value:
        return None
    value = value.strip().strip('"').strip("'")
    if value.startswith("http://") or value.startswith("https://"):
        return value.rstrip("/")
    return f"https://api.day.app/{value.strip('/')}"


def send_bark(endpoint: str, title: str, body: str, *, group: str = "stock-agent", timeout: float = 10.0) -> dict[str, Any]:
    payload = json.dumps({"title": title, "body": body, "group": group}, ensure_ascii=False).encode("utf-8")
    request = Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "stock-agent-watchlist-monitor"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        response_body = response.read().decode("utf-8", "replace")
    return json.loads(response_body) if response_body else {}


def _load_price_history(code: str, data_dir: Path = DATA_DIR) -> pd.DataFrame:
    path = data_dir / "daily_qfq" / f"{normalize_code(code)}.parquet"
    if not path.exists():
        return pd.DataFrame()
    frame = pd.read_parquet(path).copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.date
    frame = frame.sort_values("date").reset_index(drop=True)
    return frame


def _quote_snapshot_date(quote: pd.Series) -> Any | None:
    snapshot = pd.to_datetime(quote.get("realtime_snapshot_at"), errors="coerce")
    if pd.isna(snapshot):
        return None
    return snapshot.date()


def append_realtime_daily_bar(history: pd.DataFrame, quote: pd.Series | None, code: str) -> pd.DataFrame:
    if history.empty or quote is None:
        return history
    snapshot_date = _quote_snapshot_date(quote)
    if snapshot_date is None:
        return history
    last_date = pd.to_datetime(history["date"]).dt.date.max()
    if snapshot_date < last_date:
        return history

    price = _number(quote.get("realtime_price"))
    if price is None or price <= 0:
        return history

    last = history.iloc[-1]
    last_raw_close = _number(last.get("raw_close"))
    last_qfq_close = _number(last.get("qfq_close"))
    ratio = last_qfq_close / last_raw_close if last_raw_close and last_qfq_close else 1.0
    raw_open = _number(quote.get("realtime_open"), price) or price
    raw_high = max(_number(quote.get("realtime_high"), price) or price, raw_open, price)
    raw_low = min(_number(quote.get("realtime_low"), price) or price, raw_open, price)
    realtime_row = {column: last.get(column, None) for column in history.columns}
    realtime_row.update(
        {
            "code": normalize_code(code),
            "market": quote.get("market") or last.get("market"),
            "date": snapshot_date,
            "raw_open": raw_open,
            "raw_high": raw_high,
            "raw_low": raw_low,
            "raw_close": price,
            "amount": _number(quote.get("realtime_amount")),
            "volume": _number(quote.get("realtime_volume")),
            "qfq_open": raw_open * ratio,
            "qfq_high": raw_high * ratio,
            "qfq_low": raw_low * ratio,
            "qfq_close": price * ratio,
            "turnover_rate": _number(quote.get("realtime_turnover_rate")),
            "source": "tencent_realtime",
            "is_realtime": True,
        }
    )
    if snapshot_date == last_date:
        out = history.copy()
        out.iloc[-1, :] = pd.Series(realtime_row)[out.columns].to_numpy()
        return out
    return pd.concat([history, pd.DataFrame([realtime_row])], ignore_index=True)


def calculate_lines(history: pd.DataFrame, anchors: list[str], code: str, name: str) -> list[WatchLine]:
    if history.empty:
        return []
    calc = history.copy()
    calc["qfq_close"] = pd.to_numeric(calc["qfq_close"], errors="coerce")
    calc["ema9"] = calc["qfq_close"].ewm(span=9, adjust=False).mean()
    calc["ema21"] = calc["qfq_close"].ewm(span=21, adjust=False).mean()
    latest = calc.iloc[-1]
    lines: list[WatchLine] = []
    for key, label in (("ema9", "EMA9"), ("ema21", "EMA21")):
        value = _number(latest.get(key))
        if value and value > 0:
            lines.append(WatchLine(code=code, name=name, line_id=key, label=label, value=value))

    valid_dates = set(pd.to_datetime(calc["date"]).dt.date.astype(str))
    for idx, anchor in enumerate(anchors[:3], start=1):
        if anchor not in valid_dates:
            continue
        anchor_date = pd.Timestamp(anchor).date()
        mask = pd.to_datetime(calc["date"]).dt.date >= anchor_date
        if not mask.any():
            continue
        raw_close = pd.to_numeric(calc.loc[mask, "raw_close"], errors="coerce") if "raw_close" in calc.columns else calc.loc[mask, "qfq_close"]
        qfq_close = pd.to_numeric(calc.loc[mask, "qfq_close"], errors="coerce")
        amount = pd.to_numeric(calc.loc[mask, "amount"], errors="coerce")
        volume = pd.to_numeric(calc.loc[mask, "volume"], errors="coerce")
        adjustment = qfq_close / raw_close.where(raw_close.ne(0))
        numerator = (amount * adjustment).cumsum()
        denominator = (volume * 100.0).cumsum()
        avwap = numerator / denominator.where(denominator.ne(0))
        value = _number(avwap.dropna().iloc[-1] if not avwap.dropna().empty else None)
        if value and value > 0:
            lines.append(WatchLine(code=code, name=name, line_id=f"avwap_{idx}", label=f"AVWAP{idx} {anchor}", value=value))
    return lines


def _side(price: float, line_value: float) -> str:
    return "above" if price >= line_value else "below"


def evaluate_line_events(
    line: WatchLine,
    price: float,
    line_state: dict[str, Any],
    *,
    near_pct: float,
) -> tuple[list[WatchEvent], dict[str, Any]]:
    distance_pct = (price / line.value - 1.0) * 100.0
    side = _side(price, line.value)
    previous_side = line_state.get("last_side")
    breached = bool(line_state.get("breached"))
    events: list[WatchEvent] = []

    if 0 <= distance_pct <= near_pct:
        events.append(
            WatchEvent(
                event_id=f"near_{line.code}_{line.line_id}",
                event_type="near",
                code=line.code,
                name=line.name,
                label=line.label,
                price=price,
                line_value=line.value,
                distance_pct=distance_pct,
                message=f"{line.name} {line.code} 回撤接近 {line.label}: 当前 {price:.2f}，线位 {line.value:.2f}，上方 {distance_pct:.2f}%。",
            )
        )

    if previous_side in {"above", "on"} and side == "below":
        events.append(
            WatchEvent(
                event_id=f"break_down_{line.code}_{line.line_id}",
                event_type="break_down",
                code=line.code,
                name=line.name,
                label=line.label,
                price=price,
                line_value=line.value,
                distance_pct=distance_pct,
                message=f"{line.name} {line.code} 跌破 {line.label}: 当前 {price:.2f}，线位 {line.value:.2f}，下方 {abs(distance_pct):.2f}%。",
            )
        )
        breached = True

    if previous_side == "below" and side == "above":
        events.append(
            WatchEvent(
                event_id=f"reclaim_{line.code}_{line.line_id}",
                event_type="reclaim",
                code=line.code,
                name=line.name,
                label=line.label,
                price=price,
                line_value=line.value,
                distance_pct=distance_pct,
                message=f"{line.name} {line.code} 重新站回 {line.label}: 当前 {price:.2f}，线位 {line.value:.2f}，上方 {distance_pct:.2f}%。",
            )
        )
        breached = False

    if previous_side is None and side == "below":
        breached = True

    updated = dict(line_state)
    updated.update(
        {
            "last_side": side,
            "breached": breached,
            "last_price": round(price, 4),
            "last_line_value": round(line.value, 4),
            "last_distance_pct": round(distance_pct, 4),
        }
    )
    return events, updated


def due_events(events: list[WatchEvent], state: dict[str, Any], moment: datetime, *, cooldown_minutes: int) -> list[WatchEvent]:
    sent = state.setdefault("sent", {})
    due: list[WatchEvent] = []
    current_date = moment.date().isoformat()
    cooldown_seconds = max(0, cooldown_minutes) * 60
    for event in events:
        key = event.state_key
        last_sent = sent.get(key)
        if event.event_type == "near":
            if last_sent and str(last_sent).startswith(current_date):
                continue
        elif last_sent:
            try:
                last_dt = datetime.fromisoformat(str(last_sent))
                if (moment - last_dt).total_seconds() < cooldown_seconds:
                    continue
            except ValueError:
                pass
        due.append(event)
    return due


def mark_events_sent(events: list[WatchEvent], state: dict[str, Any], moment: datetime) -> None:
    sent = state.setdefault("sent", {})
    for event in events:
        sent[event.state_key] = moment.isoformat(timespec="seconds")
    state["sent_count"] = int(state.get("sent_count", 0)) + len(events)


def format_events_message(events: list[WatchEvent], timestamp: str) -> str:
    lines = [f"【观察股回撤提醒】", f"时间: {timestamp}"]
    for event in events:
        label = {"near": "接近", "break_down": "跌破", "reclaim": "站回"}.get(event.event_type, event.event_type)
        lines.append(f"- [{label}] {event.message}")
    return "\n".join(lines)


def monitor_once(
    *,
    watchlist_id: str = DEFAULT_WATCHLIST_ID,
    watchlist_path: Path = WATCHLIST_PATH,
    anchor_path: Path = ANCHOR_SETTINGS_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
    data_dir: Path = DATA_DIR,
    send: bool = False,
    force: bool = False,
    near_pct: float = 1.5,
    cooldown_minutes: int = 15,
    moment: datetime | None = None,
) -> dict[str, Any]:
    current = moment or now_china()
    if not force and not is_trading_window(current):
        return {
            "timestamp": current.isoformat(timespec="seconds"),
            "skipped": True,
            "reason": "outside_trading_window",
            "next_window_seconds": seconds_until_next_trading_window(current),
        }

    codes = load_watchlist_codes(watchlist_id, watchlist_path)
    line_settings = load_watchlist_line_settings(watchlist_id, watchlist_path)
    anchors = load_anchor_settings(anchor_path)
    state = load_alert_state(state_path)
    result: dict[str, Any] = {
        "timestamp": current.isoformat(timespec="seconds"),
        "watchlist_id": watchlist_id,
        "codes": codes,
        "events": [],
        "notification_events": [],
        "quote_errors": [],
    }
    if not codes:
        state["last_evaluated_at"] = current.isoformat(timespec="seconds")
        save_json(state_path, state)
        return result

    quote_result = fetch_tencent_realtime_quotes(codes)
    result["quote_errors"] = quote_result.errors
    quotes = quote_result.quotes
    quote_by_code = {str(row["code"]).zfill(6): row for _, row in quotes.iterrows()} if not quotes.empty else {}
    all_events: list[WatchEvent] = []
    line_states = state.setdefault("lines", {})

    for code in codes:
        history = _load_price_history(code, data_dir)
        if history.empty:
            continue
        quote = quote_by_code.get(code)
        quote_series = pd.Series(quote) if quote is not None else None
        name = str(quote.get("name") if quote is not None and quote.get("name") else code)
        price = _number(quote.get("realtime_price") if quote is not None else None)
        if price is None:
            continue
        history = append_realtime_daily_bar(history, quote_series, code)
        selected_lines = line_settings.get(code, list(MONITOR_LINE_KEYS))
        for line in calculate_lines(history, anchors.get(code, []), code, name):
            if not is_line_selected(line, selected_lines):
                continue
            key = f"{code}:{line.line_id}"
            events, updated = evaluate_line_events(line, price, line_states.get(key, {}), near_pct=near_pct)
            line_states[key] = updated
            all_events.extend(events)

    due = due_events(all_events, state, current, cooldown_minutes=cooldown_minutes)
    state["last_evaluated_at"] = current.isoformat(timespec="seconds")
    result["events"] = [event.__dict__ for event in all_events]

    if send and due:
        endpoint = get_bark_endpoint()
        if not endpoint:
            result["send_error"] = "BARK_DEVICE_KEY or BARK_URL not configured"
        else:
            message = format_events_message(due, current.isoformat(timespec="seconds"))
            try:
                result["send_response"] = send_bark(endpoint, "观察股回撤提醒", message)
                mark_events_sent(due, state, current)
                result["notification_events"] = [event.__dict__ for event in due]
            except Exception as exc:  # noqa: BLE001
                result["send_error"] = str(exc)
    elif send:
        result["send_skipped"] = "no_due_events"

    save_json(state_path, state)
    return result


def run_monitor_loop(
    *,
    watchlist_id: str = DEFAULT_WATCHLIST_ID,
    interval_seconds: int = 60,
    send: bool = True,
    force: bool = False,
    near_pct: float = 1.5,
    cooldown_minutes: int = 15,
) -> None:
    while True:
        current = now_china()
        try:
            if force or is_trading_window(current):
                result = monitor_once(
                    watchlist_id=watchlist_id,
                    send=send,
                    force=True,
                    near_pct=near_pct,
                    cooldown_minutes=cooldown_minutes,
                    moment=current,
                )
                if result.get("notification_events"):
                    print(format_events_message([WatchEvent(**event) for event in result["notification_events"]], result["timestamp"]), flush=True)
                if result.get("send_error"):
                    print(f"{current.isoformat(timespec='seconds')} send_error: {result['send_error']}", file=sys.stderr, flush=True)
            else:
                wait_seconds = min(seconds_until_next_trading_window(current), 300)
                print(f"{current.isoformat(timespec='seconds')} outside trading window; sleep {wait_seconds}s", flush=True)
                sleep(wait_seconds)
                continue
        except Exception:  # noqa: BLE001
            print(f"{current.isoformat(timespec='seconds')} monitor loop error:", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
        sleep(max(5, int(interval_seconds)))
