from __future__ import annotations

import json
import math
import os
import sys
import uuid
import traceback
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from time import sleep
from typing import Any
from urllib.request import Request, urlopen

import pandas as pd

from src.realtime_quotes import fetch_tencent_realtime_quotes, normalize_code

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python <3.9 fallback
    ZoneInfo = None  # type: ignore[assignment]


CHINA_TZ = ZoneInfo("Asia/Shanghai") if ZoneInfo else timezone(timedelta(hours=8))
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_PATH = PROJECT_ROOT / "data" / "portfolio" / "portfolio_state.json"
DEFAULT_ALERT_STATE_PATH = PROJECT_ROOT / "data" / "portfolio" / "portfolio_alert_state.json"
EPSILON = 1e-9

TRADING_WINDOWS = (
    (time(9, 30), time(11, 30)),
    (time(13, 0), time(15, 0)),
)

DEFAULT_RISK_RULES: dict[str, Any] = {
    "quote_max_age_seconds": 120,
    "account_profit_watch_pct": 2.5,
    "account_profit_reduce_pct": 3.5,
    "account_profit_must_reduce_pct": 4.0,
    "account_high_pullback_watch_pct": 1.2,
    "account_high_pullback_reduce_pct": 2.0,
    "account_loss_watch_pct": -1.2,
    "account_loss_reduce_pct": -2.0,
    "account_loss_stop_pct": -3.0,
    "full_position_watch_pct": 90.0,
    "full_position_critical_pct": 97.0,
    "position_cost_loss_watch_pct": -4.0,
    "position_cost_loss_decide_pct": -5.0,
    "position_cost_loss_sell_pct": -7.0,
    "position_cost_profit_milestones_pct": [10.0, 15.0, 20.0, 30.0],
    "position_stop_risk_watch_pct": 1.5,
    "position_stop_risk_critical_pct": 2.0,
    "position_day_loss_contribution_watch_pct": 0.7,
    "position_day_loss_contribution_critical_pct": 1.0,
    "position_weight_watch_pct": 30.0,
    "position_weight_critical_pct": 35.0,
    "position_short_return_watch_pct": 20.0,
    "position_short_return_critical_pct": 30.0,
    "position_short_return_days": 6,
    "position_rapid_rise_5m_pct": 3.0,
    "position_rapid_rise_10m_pct": 5.0,
    "position_rapid_rise_amount_ratio": 1.5,
    "position_intraday_high_pullback_pct": 3.0,
    "high_volatility_adr20_pct": 6.0,
    "high_volatility_weight_watch_pct": 20.0,
    "high_volatility_weight_critical_pct": 25.0,
    "theme_weight_watch_pct": 60.0,
    "theme_weight_critical_pct": 70.0,
    "critical_alert_cooldown_minutes": 15,
}


@dataclass(frozen=True)
class RiskAlert:
    alert_id: str
    severity: str
    title: str
    message: str
    sort_key: tuple[int, str, str]
    group_id: str
    level: int = 1
    is_static: bool = False

    @property
    def dedupe_key(self) -> str:
        return f"{self.alert_id}:{self.severity}"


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


def deep_merge(base: dict[str, Any], overlay: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(base)
    if not overlay:
        return merged
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return json.loads(json.dumps(default, ensure_ascii=False))
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp_path.replace(path)


def load_portfolio_state(path: Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    state = load_json(
        path,
        {
            "version": 1,
            "account": {"cash": 0.0},
            "positions": [],
            "transactions": [],
            "risk_rules": DEFAULT_RISK_RULES,
            "risk_context": {},
        },
    )
    state["risk_rules"] = deep_merge(DEFAULT_RISK_RULES, state.get("risk_rules"))
    state.setdefault("positions", [])
    state.setdefault("transactions", [])
    state.setdefault("risk_context", {})
    state.setdefault("account", {}).setdefault("cash", 0.0)
    return state


def save_portfolio_state(state: dict[str, Any], path: Path = DEFAULT_STATE_PATH) -> None:
    save_json(path, state)


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def get_wecom_webhook(dotenv_path: Path = PROJECT_ROOT / ".env") -> str | None:
    return os.environ.get("WECOM_WEBHOOK") or load_dotenv(dotenv_path).get("WECOM_WEBHOOK")


def send_wecom_text(webhook_url: str, content: str, timeout: float = 10.0) -> dict[str, Any]:
    payload = json.dumps({"msgtype": "text", "text": {"content": content}}, ensure_ascii=False).encode("utf-8")
    request = Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "stock-agent-risk-monitor"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
    return json.loads(body) if body else {}


def _number(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(result):
        return default
    return result


def _int_quantity(value: Any) -> int:
    result = _number(value, 0.0) or 0.0
    return int(round(result))


def active_positions(state: dict[str, Any]) -> list[dict[str, Any]]:
    positions: list[dict[str, Any]] = []
    for raw_position in state.get("positions", []):
        quantity = _int_quantity(raw_position.get("quantity"))
        if quantity <= 0:
            continue
        position = dict(raw_position)
        position["code"] = normalize_code(position.get("code"))
        position["quantity"] = quantity
        positions.append(position)
    return positions


def position_markets(positions: list[dict[str, Any]]) -> dict[str, str]:
    markets: dict[str, str] = {}
    for position in positions:
        market = str(position.get("market") or "").strip().lower()
        if market:
            markets[normalize_code(position.get("code"))] = market
    return markets


def fetch_quotes_for_positions(positions: list[dict[str, Any]]) -> tuple[pd.DataFrame, list[str]]:
    if not positions:
        return pd.DataFrame(columns=["code"]), []
    result = fetch_tencent_realtime_quotes(
        [position["code"] for position in positions],
        position_markets(positions),
    )
    return result.quotes, result.errors


def _read_daily_history(code: str, root: Path = PROJECT_ROOT) -> pd.DataFrame:
    path = root / "data" / "daily_qfq" / f"{normalize_code(code)}.parquet"
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_parquet(path)
    if "date" not in df.columns:
        return pd.DataFrame()
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
    return df


def _fallback_prev_close(code: str, today: date, root: Path = PROJECT_ROOT) -> float | None:
    df = _read_daily_history(code, root)
    if df.empty or "qfq_close" not in df.columns:
        return None
    history = df[df["date"].dt.date < today]
    if history.empty:
        history = df
    close = pd.to_numeric(history.iloc[-1].get("qfq_close"), errors="coerce")
    return None if pd.isna(close) else float(close)


def _current_qfq_price(code: str, current_price: float, today: date, root: Path = PROJECT_ROOT) -> float:
    df = _read_daily_history(code, root)
    if df.empty or not {"raw_close", "qfq_close"}.issubset(df.columns):
        return current_price
    history = df[df["date"].dt.date < today]
    if history.empty:
        history = df
    raw_close = pd.to_numeric(pd.Series([history.iloc[-1].get("raw_close")]), errors="coerce").iloc[0]
    qfq_close = pd.to_numeric(pd.Series([history.iloc[-1].get("qfq_close")]), errors="coerce").iloc[0]
    if pd.isna(raw_close) or pd.isna(qfq_close) or float(raw_close) == 0:
        return current_price
    return current_price * float(qfq_close) / float(raw_close)


def short_return_pct(code: str, current_price: float, today: date, days: int, root: Path = PROJECT_ROOT) -> float | None:
    df = _read_daily_history(code, root)
    if df.empty or "qfq_close" not in df.columns:
        return None
    history = df[df["date"].dt.date < today]
    if len(history) < days:
        return None
    ref_close = pd.to_numeric(pd.Series([history.iloc[-days].get("qfq_close")]), errors="coerce").iloc[0]
    if pd.isna(ref_close) or float(ref_close) == 0:
        return None
    current_qfq = _current_qfq_price(code, current_price, today, root)
    return (current_qfq / float(ref_close) - 1.0) * 100.0


def adr20_pct(code: str, today: date, root: Path = PROJECT_ROOT) -> float | None:
    df = _read_daily_history(code, root)
    if df.empty or not {"qfq_high", "qfq_low"}.issubset(df.columns):
        return None
    history = df[df["date"].dt.date < today].tail(20)
    if history.empty:
        return None
    high = pd.to_numeric(history["qfq_high"], errors="coerce")
    low = pd.to_numeric(history["qfq_low"], errors="coerce")
    ranges = high / low - 1.0
    ranges = ranges.replace([math.inf, -math.inf], pd.NA).dropna()
    if ranges.empty:
        return None
    return float(ranges.mean() * 100.0)


def _quote_by_code(quotes: pd.DataFrame) -> dict[str, dict[str, Any]]:
    if quotes.empty or "code" not in quotes.columns:
        return {}
    rows: dict[str, dict[str, Any]] = {}
    for row in quotes.to_dict("records"):
        rows[normalize_code(row.get("code"))] = row
    return rows


def _as_china_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=CHINA_TZ)
    return parsed.astimezone(CHINA_TZ)


def validate_quote_health(
    positions: list[dict[str, Any]],
    quotes: pd.DataFrame,
    moment: datetime,
    *,
    max_age_seconds: float,
) -> list[str]:
    quote_rows = _quote_by_code(quotes)
    current = moment.astimezone(CHINA_TZ)
    errors: list[str] = []
    for position in positions:
        code = normalize_code(position.get("code"))
        name = position.get("name") or code
        quote = quote_rows.get(code)
        if not quote:
            errors.append(f"{code} {name}: 行情缺失")
            continue
        if not _number(quote.get("realtime_price")) or not _number(quote.get("realtime_prev_close")):
            errors.append(f"{code} {name}: 价格或昨收不完整")
            continue
        snapshot_at = _as_china_datetime(quote.get("realtime_snapshot_at"))
        if snapshot_at is None:
            errors.append(f"{code} {name}: 行情时间戳缺失")
            continue
        age_seconds = (current - snapshot_at).total_seconds()
        if age_seconds > max_age_seconds:
            errors.append(f"{code} {name}: 行情已过期 {age_seconds:.0f} 秒")
        elif age_seconds < -300:
            errors.append(f"{code} {name}: 行情时间戳异常")
    return errors


def _sample_near_cutoff(samples: list[dict[str, Any]], cutoff: datetime, tolerance_seconds: int = 150) -> dict[str, Any] | None:
    candidates: list[tuple[float, dict[str, Any]]] = []
    for sample in samples:
        sample_at = _as_china_datetime(sample.get("at"))
        if sample_at is None:
            continue
        distance = abs((sample_at - cutoff).total_seconds())
        if distance <= tolerance_seconds:
            candidates.append((distance, sample))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def update_intraday_quote_samples(
    context: dict[str, Any],
    rows: list[dict[str, Any]],
    moment: datetime,
    *,
    update_context: bool,
) -> None:
    stored = context.get("quote_samples") if isinstance(context.get("quote_samples"), dict) else {}
    next_stored = json.loads(json.dumps(stored, ensure_ascii=False)) if update_context else stored
    cutoff_keep = moment - timedelta(minutes=20)

    for row in rows:
        code = row["code"]
        existing = list(stored.get(code, []))
        sample_at = _as_china_datetime(row.get("snapshot_at")) or moment
        current_sample = {
            "at": sample_at.isoformat(timespec="seconds"),
            "price": row["price"],
            "amount": row.get("amount"),
        }
        combined = existing + [current_sample]
        combined.sort(key=lambda item: str(item.get("at") or ""))

        deduped: dict[str, dict[str, Any]] = {}
        for sample in combined:
            sample_time = _as_china_datetime(sample.get("at"))
            if sample_time is not None and sample_time >= cutoff_keep:
                deduped[sample_time.isoformat(timespec="seconds")] = sample
        samples = list(deduped.values())

        ref_5m = _sample_near_cutoff(samples, sample_at - timedelta(minutes=5))
        ref_10m = _sample_near_cutoff(samples, sample_at - timedelta(minutes=10))
        price_5m = _number(ref_5m.get("price")) if ref_5m else None
        price_10m = _number(ref_10m.get("price")) if ref_10m else None
        row["return_5m_pct"] = (row["price"] / price_5m - 1.0) * 100.0 if price_5m else None
        row["return_10m_pct"] = (row["price"] / price_10m - 1.0) * 100.0 if price_10m else None

        amount_now = _number(row.get("amount"))
        amount_5m = _number(ref_5m.get("amount")) if ref_5m else None
        amount_10m = _number(ref_10m.get("amount")) if ref_10m else None
        row["amount_speed_ratio"] = None
        if amount_now is not None and amount_5m is not None and amount_10m is not None:
            recent_amount = amount_now - amount_5m
            prior_amount = amount_5m - amount_10m
            if recent_amount >= 0 and prior_amount > 0:
                row["amount_speed_ratio"] = recent_amount / prior_amount

        if update_context:
            next_stored[code] = samples

    if update_context:
        context["quote_samples"] = next_stored


def _fmt_money(value: float) -> str:
    return f"{value:,.2f}"


def _fmt_pct(value: float) -> str:
    return f"{value:+.2f}%"


def _alert_group_id(alert_id: str) -> str:
    fixed_prefixes = (
        "account_profit_",
        "account_high_pullback_",
        "account_loss_",
        "full_position_",
    )
    for prefix in fixed_prefixes:
        if alert_id.startswith(prefix):
            return prefix.rstrip("_")
    if alert_id.startswith("position_cost_profit_"):
        suffix = alert_id[len("position_cost_profit_") :]
        code = suffix.rsplit("_", 1)[-1]
        return f"position_cost_profit_{code}"
    position_prefixes = (
        "position_weight_critical_",
        "position_weight_watch_",
        "position_cost_loss_sell_",
        "position_cost_loss_decide_",
        "position_cost_loss_watch_",
        "position_stop_risk_critical_",
        "position_stop_risk_watch_",
        "position_day_loss_contribution_critical_",
        "position_day_loss_contribution_watch_",
        "position_short_return_critical_",
        "position_short_return_watch_",
        "position_rapid_rise_",
    )
    for prefix in position_prefixes:
        if alert_id.startswith(prefix):
            code = alert_id[len(prefix) :]
            family = prefix.replace("critical_", "").replace("watch_", "").replace("sell_", "").replace("decide_", "").rstrip("_")
            return f"{family}_{code}"
    if alert_id.startswith("theme_weight_critical_"):
        return "theme_weight_" + alert_id[len("theme_weight_critical_") :]
    if alert_id.startswith("theme_weight_watch_"):
        return "theme_weight_" + alert_id[len("theme_weight_watch_") :]
    return alert_id


def _alert_level(alert_id: str) -> int:
    if alert_id.startswith("position_cost_profit_"):
        suffix = alert_id[len("position_cost_profit_") :]
        milestone_text = suffix.rsplit("_", 1)[0].replace("_", ".")
        try:
            return int(round(float(milestone_text) * 100))
        except ValueError:
            return 1
    if any(token in alert_id for token in ("must_reduce", "account_loss_stop", "cost_loss_sell", "_critical")):
        return 3
    if any(token in alert_id for token in ("_reduce", "_decide")):
        return 2
    return 1


def _add_alert(
    alerts: list[RiskAlert],
    severity: str,
    alert_id: str,
    title: str,
    message: str,
    *,
    is_static: bool = False,
) -> None:
    severity_rank = {"critical": 0, "strong": 1, "warning": 2, "info": 3}.get(severity, 9)
    alerts.append(
        RiskAlert(
            alert_id,
            severity,
            title,
            message,
            (severity_rank, alert_id, title),
            _alert_group_id(alert_id),
            _alert_level(alert_id),
            is_static,
        )
    )


def evaluate_portfolio(
    state: dict[str, Any],
    quotes: pd.DataFrame,
    *,
    root: Path = PROJECT_ROOT,
    moment: datetime | None = None,
    update_context: bool = True,
) -> dict[str, Any]:
    rules = deep_merge(DEFAULT_RISK_RULES, state.get("risk_rules"))
    current = moment or now_china()
    today = current.astimezone(CHINA_TZ).date()
    positions = active_positions(state)
    quote_rows = _quote_by_code(quotes)
    account = state.setdefault("account", {})
    cash = _number(account.get("cash"), 0.0) or 0.0

    rows: list[dict[str, Any]] = []
    quote_errors: list[str] = []
    for position in positions:
        code = position["code"]
        quote = quote_rows.get(code, {})
        name = position.get("name") or quote.get("name") or code
        quantity = _int_quantity(position.get("quantity"))
        price = _number(quote.get("realtime_price"), _number(position.get("last_price"), _number(position.get("cost_price"), 0.0)))
        prev_close = _number(quote.get("realtime_prev_close"), _fallback_prev_close(code, today, root))
        high = _number(quote.get("realtime_high"), price)
        change_pct = _number(quote.get("realtime_change_pct"))
        if price is None or price <= 0:
            quote_errors.append(f"{code} {name}: missing realtime price")
            continue
        if prev_close is None or prev_close <= 0:
            prev_close = price
        if change_pct is None and prev_close:
            change_pct = (price / prev_close - 1.0) * 100.0
        cost_price = _number(position.get("cost_price"))
        current_value = quantity * price
        prev_value = quantity * prev_close
        cost_pnl_pct = (price / cost_price - 1.0) * 100.0 if cost_price and cost_price > 0 else None
        short_pct = short_return_pct(code, price, today, int(rules["position_short_return_days"]), root)
        avg_range = adr20_pct(code, today, root)
        rows.append(
            {
                "code": code,
                "name": name,
                "market": position.get("market") or quote.get("market"),
                "quantity": quantity,
                "cost_price": cost_price,
                "price": price,
                "prev_close": prev_close,
                "high": high,
                "change_pct": change_pct,
                "current_value": current_value,
                "prev_value": prev_value,
                "day_pnl": current_value - prev_value,
                "cost_pnl_pct": cost_pnl_pct,
                "short_return_pct": short_pct,
                "adr20_pct": avg_range,
                "theme": position.get("theme") or "",
                "stop_price": _number(position.get("stop_price")),
                "amount": _number(quote.get("realtime_amount")),
                "snapshot_at": str(quote.get("realtime_snapshot_at") or ""),
                "quote_source": quote.get("realtime_source") or "fallback",
            }
        )

    positions_value = sum(row["current_value"] for row in rows)
    previous_positions_value = sum(row["prev_value"] for row in rows)
    current_asset = cash + positions_value
    computed_prev_close_asset = cash + previous_positions_value

    context = state.setdefault("risk_context", {})
    baseline_date = str(today)
    if context.get("baseline_date") != baseline_date or not _number(context.get("prev_close_asset")):
        context["baseline_date"] = baseline_date
        context["prev_close_asset"] = float(account.get("previous_close_asset") or computed_prev_close_asset)
        context["intraday_high_asset"] = max(float(context["prev_close_asset"]), current_asset)
        context["intraday_high_at"] = current.isoformat(timespec="seconds")
        context["quote_samples"] = {}

    prev_close_asset = _number(context.get("prev_close_asset"), computed_prev_close_asset) or computed_prev_close_asset
    intraday_high_asset = _number(context.get("intraday_high_asset"), current_asset) or current_asset
    if current_asset > intraday_high_asset:
        intraday_high_asset = current_asset
        context["intraday_high_asset"] = current_asset
        context["intraday_high_at"] = current.isoformat(timespec="seconds")

    account_return_pct = (current_asset / prev_close_asset - 1.0) * 100.0 if prev_close_asset else 0.0
    intraday_high_return_pct = (intraday_high_asset / prev_close_asset - 1.0) * 100.0 if prev_close_asset else 0.0
    high_pullback_pct = (intraday_high_asset - current_asset) / prev_close_asset * 100.0 if prev_close_asset else 0.0
    exposure_pct = positions_value / current_asset * 100.0 if current_asset else 0.0
    update_intraday_quote_samples(context, rows, current, update_context=update_context)

    alerts: list[RiskAlert] = []
    if account_return_pct >= rules["account_profit_must_reduce_pct"]:
        _add_alert(
            alerts,
            "critical",
            "account_profit_must_reduce",
            "账户盈利保护线触发",
            f"当前资产 {_fmt_money(current_asset)}，较昨收 {_fmt_pct(account_return_pct)}，仓位 {exposure_pct:.1f}%。按规则应检查并减高波动持仓 1/3-1/2。",
        )
    elif account_return_pct >= rules["account_profit_reduce_pct"]:
        _add_alert(
            alerts,
            "strong",
            "account_profit_reduce",
            "账户进入减仓检查区",
            f"当前资产 {_fmt_money(current_asset)}，较昨收 {_fmt_pct(account_return_pct)}。优先检查涨幅最大、波动最大、仓位最重的持仓。",
        )
    elif account_return_pct >= rules["account_profit_watch_pct"]:
        _add_alert(
            alerts,
            "warning",
            "account_profit_watch",
            "账户进入利润保护状态",
            f"当前资产 {_fmt_money(current_asset)}，较昨收 {_fmt_pct(account_return_pct)}。禁止无计划加仓，开始考虑分批兑现。",
        )

    if high_pullback_pct >= rules["account_high_pullback_reduce_pct"]:
        _add_alert(
            alerts,
            "critical",
            "account_high_pullback_reduce",
            "账户盘中利润回吐过快",
            f"盘中最高资产 {_fmt_money(intraday_high_asset)}（较昨收 {_fmt_pct(intraday_high_return_pct)}），"
            f"当前 {_fmt_money(current_asset)}（较昨收 {_fmt_pct(account_return_pct)}），"
            f"从高点回吐约 {high_pullback_pct:.2f} 个百分点。应执行防守。",
        )
    elif high_pullback_pct >= rules["account_high_pullback_watch_pct"]:
        _add_alert(
            alerts,
            "strong",
            "account_high_pullback_watch",
            "账户盘中利润回吐提醒",
            f"盘中最高资产 {_fmt_money(intraday_high_asset)}（较昨收 {_fmt_pct(intraday_high_return_pct)}），"
            f"当前 {_fmt_money(current_asset)}（较昨收 {_fmt_pct(account_return_pct)}），"
            f"从高点回吐约 {high_pullback_pct:.2f} 个百分点。",
        )

    if account_return_pct <= rules["account_loss_stop_pct"]:
        _add_alert(
            alerts,
            "critical",
            "account_loss_stop",
            "账户亏损硬风控触发",
            f"当前资产较昨收 {_fmt_pct(account_return_pct)}。停止新交易，只允许减仓/止损。",
        )
    elif account_return_pct <= rules["account_loss_reduce_pct"]:
        _add_alert(
            alerts,
            "critical",
            "account_loss_reduce",
            "账户亏损降仓线触发",
            f"当前资产较昨收 {_fmt_pct(account_return_pct)}。应降低总仓位，优先处理弱势票。",
        )
    elif account_return_pct <= rules["account_loss_watch_pct"]:
        _add_alert(
            alerts,
            "strong",
            "account_loss_watch",
            "账户亏损警戒",
            f"当前资产较昨收 {_fmt_pct(account_return_pct)}。禁止新开仓，定位最大亏损来源。",
        )

    if exposure_pct >= rules["full_position_critical_pct"]:
        _add_alert(
            alerts,
            "strong",
            "full_position_critical",
            "接近满仓",
            f"当前仓位 {exposure_pct:.1f}%，账户对回撤非常敏感。止盈/止损阈值应从严。",
            is_static=True,
        )
    elif exposure_pct >= rules["full_position_watch_pct"]:
        _add_alert(
            alerts,
            "warning",
            "full_position_watch",
            "高仓位提醒",
            f"当前仓位 {exposure_pct:.1f}%，需要保留现金缓冲。",
            is_static=True,
        )

    for row in rows:
        weight_pct = row["current_value"] / current_asset * 100.0 if current_asset else 0.0
        row["weight_pct"] = weight_pct
        code = row["code"]
        name = row["name"]
        avg_range = row.get("adr20_pct")
        high_volatility = avg_range is not None and avg_range >= rules["high_volatility_adr20_pct"]
        weight_watch = (
            rules["high_volatility_weight_watch_pct"] if high_volatility else rules["position_weight_watch_pct"]
        )
        weight_critical = (
            rules["high_volatility_weight_critical_pct"] if high_volatility else rules["position_weight_critical_pct"]
        )
        if weight_pct >= weight_critical:
            _add_alert(
                alerts,
                "critical" if high_volatility else "strong",
                f"position_weight_critical_{code}",
                f"{name} 单股仓位过高",
                (
                    f"{name} 当前仓位 {weight_pct:.1f}%，ADR20 约 {avg_range:.2f}%，超过高波动持仓上限 {weight_critical:.0f}%。"
                    if high_volatility
                    else f"{name} 当前仓位 {weight_pct:.1f}%，超过 {weight_critical:.0f}%。"
                ),
                is_static=True,
            )
        elif weight_pct >= weight_watch:
            _add_alert(
                alerts,
                "warning",
                f"position_weight_watch_{code}",
                f"{name} 单股集中度提醒",
                (
                    f"{name} 当前仓位 {weight_pct:.1f}%，ADR20 约 {avg_range:.2f}%，超过高波动观察线 {weight_watch:.0f}%。"
                    if high_volatility
                    else f"{name} 当前仓位 {weight_pct:.1f}%，超过 {weight_watch:.0f}%。"
                ),
                is_static=True,
            )

        cost_pnl_pct = row.get("cost_pnl_pct")
        if cost_pnl_pct is not None:
            if cost_pnl_pct <= rules["position_cost_loss_sell_pct"] + EPSILON:
                _add_alert(
                    alerts,
                    "critical",
                    f"position_cost_loss_sell_{code}",
                    f"{name} 成本止损线触发",
                    f"{name} 当前 {row['price']:.2f}，成本 {row['cost_price']:.3f}，较成本 {_fmt_pct(cost_pnl_pct)}。默认应卖出或至少大幅减仓。",
                    is_static=True,
                )
            elif cost_pnl_pct <= rules["position_cost_loss_decide_pct"] + EPSILON:
                _add_alert(
                    alerts,
                    "strong",
                    f"position_cost_loss_decide_{code}",
                    f"{name} 成本亏损需决策",
                    f"{name} 当前 {row['price']:.2f}，成本 {row['cost_price']:.3f}，较成本 {_fmt_pct(cost_pnl_pct)}。必须记录留仓理由或减仓。",
                    is_static=True,
                )
            elif cost_pnl_pct <= rules["position_cost_loss_watch_pct"] + EPSILON:
                _add_alert(
                    alerts,
                    "warning",
                    f"position_cost_loss_watch_{code}",
                    f"{name} 交易假设开始受损",
                    f"{name} 当前 {row['price']:.2f}，成本 {row['cost_price']:.3f}，较成本 {_fmt_pct(cost_pnl_pct)}。",
                    is_static=True,
                )
            profit_milestones = sorted(
                float(item)
                for item in rules.get("position_cost_profit_milestones_pct", [])
                if _number(item) is not None
            )
            crossed_profit_milestones = [
                milestone for milestone in profit_milestones if cost_pnl_pct >= milestone - EPSILON
            ]
            if crossed_profit_milestones:
                milestone = crossed_profit_milestones[-1]
                milestone_id = (
                    str(int(milestone))
                    if float(milestone).is_integer()
                    else str(milestone).replace(".", "_")
                )
                severity = "strong" if milestone >= 20.0 else "warning"
                _add_alert(
                    alerts,
                    severity,
                    f"position_cost_profit_{milestone_id}_{code}",
                    f"{name} 成本盈利超过 {milestone:g}%",
                    (
                        f"{name} 当前 {row['price']:.2f}，成本 {row['cost_price']:.3f}，"
                        f"较成本 {_fmt_pct(cost_pnl_pct)}，已达到 {milestone:g}% 盈利里程碑。"
                        "检查是否上移止盈线或分批保护利润。"
                    ),
                )

        if row.get("cost_price"):
            explicit_stop = row.get("stop_price")
            stop_price = explicit_stop or row["cost_price"] * (1.0 + rules["position_cost_loss_sell_pct"] / 100.0)
            projected_stop_loss = max(0.0, (row["cost_price"] - stop_price) * row["quantity"])
            projected_stop_risk_pct = projected_stop_loss / current_asset * 100.0 if current_asset else 0.0
            row["effective_stop_price"] = stop_price
            row["projected_stop_loss"] = projected_stop_loss
            row["projected_stop_risk_pct"] = projected_stop_risk_pct
            stop_source = "自定义止损价" if explicit_stop else "默认成本下方7%"
            if projected_stop_risk_pct >= rules["position_stop_risk_critical_pct"]:
                _add_alert(
                    alerts,
                    "critical",
                    f"position_stop_risk_critical_{code}",
                    f"{name} 预计止损损失过大",
                    f"按{stop_source} {stop_price:.2f} 计算，预计损失 {projected_stop_loss:,.2f}，占账户 {projected_stop_risk_pct:.2f}%，超过 2%。",
                    is_static=True,
                )
            elif projected_stop_risk_pct >= rules["position_stop_risk_watch_pct"]:
                _add_alert(
                    alerts,
                    "warning",
                    f"position_stop_risk_watch_{code}",
                    f"{name} 预计止损风险偏高",
                    f"按{stop_source} {stop_price:.2f} 计算，预计损失 {projected_stop_loss:,.2f}，占账户 {projected_stop_risk_pct:.2f}%。",
                    is_static=True,
                )

        day_loss_contribution = max(0.0, -row["day_pnl"]) / prev_close_asset * 100.0 if prev_close_asset else 0.0
        row["day_loss_contribution_pct"] = day_loss_contribution
        if day_loss_contribution >= rules["position_day_loss_contribution_critical_pct"]:
            _add_alert(
                alerts,
                "critical",
                f"position_day_loss_contribution_critical_{code}",
                f"{name} 单票伤害过大",
                f"{name} 当日亏损 {row['day_pnl']:,.2f}，约占账户 {day_loss_contribution:.2f}%。优先处理。",
            )
        elif day_loss_contribution >= rules["position_day_loss_contribution_watch_pct"]:
            _add_alert(
                alerts,
                "strong",
                f"position_day_loss_contribution_watch_{code}",
                f"{name} 单票亏损贡献警戒",
                f"{name} 当日亏损 {row['day_pnl']:,.2f}，约占账户 {day_loss_contribution:.2f}%。",
            )

        short_pct = row.get("short_return_pct")
        if short_pct is not None:
            if short_pct >= rules["position_short_return_critical_pct"]:
                _add_alert(
                    alerts,
                    "strong",
                    f"position_short_return_critical_{code}",
                    f"{name} 短期涨幅过热",
                    f"{name} 近 {rules['position_short_return_days']} 个交易日涨幅 {short_pct:.2f}%，应考虑减仓，不再追买。",
                    is_static=True,
                )
            elif short_pct >= rules["position_short_return_watch_pct"]:
                _add_alert(
                    alerts,
                    "warning",
                    f"position_short_return_watch_{code}",
                    f"{name} 短期涨幅过快",
                    f"{name} 近 {rules['position_short_return_days']} 个交易日涨幅 {short_pct:.2f}%，进入过热观察。",
                    is_static=True,
                )

        return_5m = row.get("return_5m_pct")
        return_10m = row.get("return_10m_pct")
        amount_speed_ratio = row.get("amount_speed_ratio")
        rapid_price = (
            (return_5m is not None and return_5m >= rules["position_rapid_rise_5m_pct"])
            or (return_10m is not None and return_10m >= rules["position_rapid_rise_10m_pct"])
        )
        rapid_amount = amount_speed_ratio is not None and amount_speed_ratio >= rules["position_rapid_rise_amount_ratio"]
        if rapid_price and rapid_amount:
            return_5m_text = f"{return_5m:+.2f}%" if return_5m is not None else "数据不足"
            return_10m_text = f"{return_10m:+.2f}%" if return_10m is not None else "数据不足"
            _add_alert(
                alerts,
                "strong",
                f"position_rapid_rise_{code}",
                f"{name} 盘中急拉",
                (
                    f"{name} 5分钟 {return_5m_text} / 10分钟 {return_10m_text}，"
                    f"近5分钟成交额速度为前5分钟的 {amount_speed_ratio:.2f} 倍。检查是否兑现部分利润。"
                ),
            )

        high = row.get("high")
        if high and high > 0:
            pullback_from_high_pct = (row["price"] / high - 1.0) * 100.0
            row["pullback_from_high_pct"] = pullback_from_high_pct
            if pullback_from_high_pct <= -rules["position_intraday_high_pullback_pct"]:
                _add_alert(
                    alerts,
                    "strong",
                    f"position_intraday_high_pullback_{code}",
                    f"{name} 冲高回落",
                    f"{name} 当前 {row['price']:.2f}，日内高点 {high:.2f}，回落 {pullback_from_high_pct:.2f}%。从主动变被动。",
                )

    theme_values: dict[str, float] = {}
    for row in rows:
        theme = str(row.get("theme") or "").strip()
        if theme:
            theme_values[theme] = theme_values.get(theme, 0.0) + row["current_value"]
    for theme, value in theme_values.items():
        theme_weight = value / current_asset * 100.0 if current_asset else 0.0
        if theme_weight >= rules["theme_weight_critical_pct"]:
            _add_alert(
                alerts,
                "strong",
                f"theme_weight_critical_{theme}",
                f"{theme} 主题暴露过高",
                f"{theme} 合计仓位 {theme_weight:.1f}%，相关性风险很高。",
                is_static=True,
            )
        elif theme_weight >= rules["theme_weight_watch_pct"]:
            _add_alert(
                alerts,
                "warning",
                f"theme_weight_watch_{theme}",
                f"{theme} 主题集中提醒",
                f"{theme} 合计仓位 {theme_weight:.1f}%，注意相关性回撤。",
                is_static=True,
            )

    alerts = sorted(alerts, key=lambda item: item.sort_key)
    if update_context:
        account["last_monitor_asset"] = round(current_asset, 2)
        account["last_monitor_positions_value"] = round(positions_value, 2)
        account["last_monitor_at"] = current.isoformat(timespec="seconds")
        for position in state.get("positions", []):
            code = normalize_code(position.get("code"))
            row = next((item for item in rows if item["code"] == code), None)
            if row:
                position["last_price"] = round(row["price"], 3)
                position["last_value"] = round(row["current_value"], 2)
                position["last_checked_at"] = current.isoformat(timespec="seconds")

    return {
        "timestamp": current.isoformat(timespec="seconds"),
        "account": {
            "cash": cash,
            "positions_value": positions_value,
            "current_asset": current_asset,
            "prev_close_asset": prev_close_asset,
            "account_return_pct": account_return_pct,
            "intraday_high_asset": intraday_high_asset,
            "intraday_high_return_pct": intraday_high_return_pct,
            "high_pullback_pct": high_pullback_pct,
            "exposure_pct": exposure_pct,
        },
        "positions": rows,
        "alerts": alerts,
        "quote_errors": quote_errors,
    }


def format_alert_message(result: dict[str, Any], *, max_alerts: int = 8) -> str:
    if result.get("risk_update_blocked"):
        lines = [
            "【组合行情链路异常】",
            f"时间: {result['timestamp']}",
            "行情不完整或已过期，本轮未更新资产、盘中高点及任何风险状态。",
        ]
    else:
        account = result["account"]
        lines = [
            "【组合风险提醒】",
            f"时间: {result['timestamp']}",
            (
                f"资产: {_fmt_money(account['current_asset'])} | "
                f"较昨收: {_fmt_pct(account['account_return_pct'])} | "
                f"仓位: {account['exposure_pct']:.1f}% | "
                f"高点回吐: {account['high_pullback_pct']:.2f}个百分点"
            ),
        ]
    alerts: list[RiskAlert] = result.get("alerts", [])
    if alerts:
        lines.append("")
        for alert in alerts[:max_alerts]:
            prefix = {"critical": "强风控", "strong": "警示", "warning": "观察", "info": "信息"}.get(alert.severity, alert.severity)
            lines.append(f"- [{prefix}] {alert.title}: {alert.message}")
        if len(alerts) > max_alerts:
            lines.append(f"- 其余 {len(alerts) - max_alerts} 条提醒已省略。")
    else:
        lines.append("")
        lines.append("当前未触发风险提醒。")
    errors = result.get("quote_errors") or []
    if errors:
        lines.append("")
        lines.append("行情异常: " + "；".join(errors[:3]))
    return "\n".join(lines)


def load_alert_state(path: Path = DEFAULT_ALERT_STATE_PATH) -> dict[str, Any]:
    state = load_json(path, {"sent": {}, "active": {}})
    state.setdefault("sent", {})
    state.setdefault("active", {})
    return state


def due_alerts(
    alerts: list[RiskAlert],
    alert_state: dict[str, Any],
    rules: dict[str, Any],
    moment: datetime,
    *,
    preserve_unseen: bool = False,
) -> list[RiskAlert]:
    previous_active = alert_state.setdefault("active", {})
    current_by_group = {alert.group_id: alert for alert in alerts}
    next_active: dict[str, dict[str, Any]] = dict(previous_active) if preserve_unseen else {}
    due: list[RiskAlert] = []
    severity_rank = {"critical": 0, "strong": 1, "warning": 2, "info": 3}
    today = moment.astimezone(CHINA_TZ).date().isoformat()

    for group_id, alert in current_by_group.items():
        previous = previous_active.get(group_id)
        escalated = False
        if previous:
            previous_rank = severity_rank.get(str(previous.get("severity")), 9)
            current_rank = severity_rank.get(alert.severity, 9)
            escalated = current_rank < previous_rank or alert.level > int(previous.get("level", 1))

        acknowledged = bool(previous.get("acknowledged")) if previous and not escalated else False
        entry = {
            "alert_id": alert.alert_id,
            "severity": alert.severity,
            "level": alert.level,
            "title": alert.title,
            "message": alert.message,
            "is_static": alert.is_static,
            "entered_at": previous.get("entered_at") if previous else moment.isoformat(timespec="seconds"),
            "last_seen_at": moment.isoformat(timespec="seconds"),
            "last_sent_at": previous.get("last_sent_at") if previous else None,
            "last_daily_sent": previous.get("last_daily_sent") if previous else None,
            "acknowledged": acknowledged,
            "acknowledged_at": previous.get("acknowledged_at") if acknowledged and previous else None,
        }
        next_active[group_id] = entry

        if previous is None or escalated:
            due.append(alert)
            continue

        if alert.is_static and alert.severity != "critical" and entry.get("last_daily_sent") != today:
            due.append(alert)
            continue

        if alert.severity == "critical" and not acknowledged:
            last_sent = _as_china_datetime(entry.get("last_sent_at"))
            cooldown = float(rules.get("critical_alert_cooldown_minutes", 15))
            if last_sent is None or moment - last_sent >= timedelta(minutes=cooldown):
                due.append(alert)

    for group_id, previous in previous_active.items():
        if preserve_unseen or group_id in current_by_group:
            continue
        if group_id.startswith("position_cost_profit_"):
            continue
        previous_title = str(previous.get("title") or group_id)
        recovery_id = "recovery_" + "".join(char if char.isalnum() or char in "_-" else "_" for char in group_id)
        due.append(
            RiskAlert(
                recovery_id,
                "info",
                f"风险解除：{previous_title}",
                "该风险条件已恢复，本项告警状态已关闭。",
                (3, recovery_id, previous_title),
                group_id,
                0,
                False,
            )
        )

    alert_state["active"] = next_active
    alert_state["last_evaluated_at"] = moment.isoformat(timespec="seconds")
    return due


def mark_alerts_sent(alerts: list[RiskAlert], alert_state: dict[str, Any], moment: datetime) -> None:
    sent = alert_state.setdefault("sent", {})
    active = alert_state.setdefault("active", {})
    today = moment.astimezone(CHINA_TZ).date().isoformat()
    for alert in alerts:
        sent[alert.dedupe_key] = moment.isoformat(timespec="seconds")
        entry = active.get(alert.group_id)
        if entry and not alert.alert_id.startswith("recovery_"):
            entry["last_sent_at"] = moment.isoformat(timespec="seconds")
            if alert.is_static:
                entry["last_daily_sent"] = today
    alert_state["sent_count"] = int(alert_state.get("sent_count", 0)) + len(alerts)


def acknowledge_alerts(
    alert_state: dict[str, Any],
    *,
    group_id: str | None = None,
    all_critical: bool = False,
    moment: datetime | None = None,
) -> list[str]:
    current = moment or now_china()
    acknowledged: list[str] = []
    for active_group, entry in alert_state.setdefault("active", {}).items():
        if group_id and active_group != group_id and entry.get("alert_id") != group_id:
            continue
        if all_critical and entry.get("severity") != "critical":
            continue
        if not group_id and not all_critical:
            continue
        entry["acknowledged"] = True
        entry["acknowledged_at"] = current.isoformat(timespec="seconds")
        acknowledged.append(active_group)
    return acknowledged


def _quote_chain_error_result(state: dict[str, Any], current: datetime, errors: list[str]) -> dict[str, Any]:
    account = state.get("account", {})
    alerts: list[RiskAlert] = []
    _add_alert(
        alerts,
        "critical",
        "quote_chain_error",
        "行情链路异常",
        "；".join(errors[:4]) + "。本轮风险状态未更新。",
    )
    return {
        "timestamp": current.isoformat(timespec="seconds"),
        "risk_update_blocked": True,
        "account": {
            "current_asset": _number(account.get("last_monitor_asset"), 0.0) or 0.0,
            "positions_value": _number(account.get("last_monitor_positions_value"), 0.0) or 0.0,
            "cash": _number(account.get("cash"), 0.0) or 0.0,
        },
        "positions": [],
        "alerts": alerts,
        "quote_errors": errors,
    }


def monitor_once(
    state_path: Path = DEFAULT_STATE_PATH,
    alert_state_path: Path = DEFAULT_ALERT_STATE_PATH,
    *,
    send: bool = False,
    force: bool = False,
    root: Path = PROJECT_ROOT,
    moment: datetime | None = None,
) -> dict[str, Any]:
    current = moment or now_china()
    state = load_portfolio_state(state_path)
    positions = active_positions(state)
    if not force and not is_trading_window(current):
        return {
            "timestamp": current.isoformat(timespec="seconds"),
            "skipped": True,
            "reason": "outside_trading_window",
            "next_window_seconds": seconds_until_next_trading_window(current),
        }

    quotes, fetch_errors = fetch_quotes_for_positions(positions)
    rules = deep_merge(DEFAULT_RISK_RULES, state.get("risk_rules"))
    health_errors: list[str] = []
    if is_trading_window(current):
        health_errors = validate_quote_health(
            positions,
            quotes,
            current,
            max_age_seconds=float(rules["quote_max_age_seconds"]),
        )
        health_errors.extend(fetch_errors)

    if health_errors:
        result = _quote_chain_error_result(state, current, health_errors)
    else:
        result = evaluate_portfolio(state, quotes, root=root, moment=current, update_context=True)
        if fetch_errors:
            result.setdefault("quote_errors", []).extend(fetch_errors)
        save_portfolio_state(state, state_path)

    if send:
        alert_state = load_alert_state(alert_state_path)
        due = due_alerts(
            result["alerts"],
            alert_state,
            rules,
            current,
            preserve_unseen=bool(result.get("risk_update_blocked")),
        )
        if due:
            message_result = dict(result)
            message_result["alerts"] = due
            webhook = get_wecom_webhook()
            if not webhook:
                result["send_error"] = "WECOM_WEBHOOK not configured"
            else:
                try:
                    result["send_response"] = send_wecom_text(webhook, format_alert_message(message_result))
                    mark_alerts_sent(due, alert_state, current)
                    save_json(alert_state_path, alert_state)
                    result["notification_alerts"] = due
                except Exception as exc:  # noqa: BLE001
                    result["send_error"] = str(exc)
        else:
            save_json(alert_state_path, alert_state)
            result["send_skipped"] = "no_lifecycle_transition"
    return result


def run_monitor_loop(
    state_path: Path = DEFAULT_STATE_PATH,
    alert_state_path: Path = DEFAULT_ALERT_STATE_PATH,
    *,
    interval_seconds: int = 60,
    send: bool = True,
    force: bool = False,
) -> None:
    while True:
        current = now_china()
        try:
            if force or is_trading_window(current):
                result = monitor_once(state_path, alert_state_path, send=send, force=True, moment=current)
                if result.get("alerts") or result.get("notification_alerts"):
                    print(format_alert_message(result), flush=True)
                if result.get("send_error"):
                    print(f"{current.isoformat(timespec='seconds')} send_error: {result['send_error']}", file=sys.stderr, flush=True)
            else:
                wait_seconds = min(seconds_until_next_trading_window(current), 300)
                print(
                    f"{current.isoformat(timespec='seconds')} outside trading window; sleep {wait_seconds}s",
                    flush=True,
                )
                sleep(wait_seconds)
                continue
        except Exception:  # noqa: BLE001
            print(f"{current.isoformat(timespec='seconds')} monitor loop error:", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
        sleep(max(5, int(interval_seconds)))


def apply_trade(
    state: dict[str, Any],
    *,
    trade_date: str,
    code: str,
    name: str,
    side: str,
    price: float,
    quantity: int,
    amount: float | None = None,
    market: str | None = None,
    fees: float = 0.0,
    note: str = "",
) -> dict[str, Any]:
    normalized_code = normalize_code(code)
    side_norm = side.strip().lower()
    if side_norm in {"买入", "buy", "b"}:
        side_norm = "buy"
    elif side_norm in {"卖出", "sell", "s"}:
        side_norm = "sell"
    else:
        raise ValueError(f"unsupported side: {side}")
    quantity = int(quantity)
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    gross_amount = float(amount if amount is not None else price * quantity)
    signed_cash = -(gross_amount + fees) if side_norm == "buy" else gross_amount - fees

    state.setdefault("account", {})["cash"] = round(float(state.setdefault("account", {}).get("cash", 0.0)) + signed_cash, 2)
    positions = state.setdefault("positions", [])
    position = next((item for item in positions if normalize_code(item.get("code")) == normalized_code), None)
    if position is None:
        position = {
            "code": normalized_code,
            "name": name,
            "market": market or ("sh" if normalized_code.startswith("6") else "sz"),
            "quantity": 0,
            "cost_price": 0.0,
        }
        positions.append(position)
    old_qty = _int_quantity(position.get("quantity"))
    old_cost = _number(position.get("cost_price"), 0.0) or 0.0
    if side_norm == "buy":
        new_qty = old_qty + quantity
        new_cost = (old_qty * old_cost + gross_amount + fees) / new_qty if new_qty else 0.0
        position["quantity"] = new_qty
        position["cost_price"] = round(new_cost, 4)
        if "available" in position:
            position["available"] = min(_int_quantity(position.get("available")), new_qty)
    else:
        old_available = _int_quantity(position.get("available", old_qty))
        position["quantity"] = max(0, old_qty - quantity)
        position["available"] = max(0, old_available - quantity)
    position["name"] = name or position.get("name") or normalized_code
    if market:
        position["market"] = market
    position["last_price"] = round(float(price), 3)
    position["last_value"] = round(_int_quantity(position.get("quantity")) * float(price), 2)

    transaction = {
        "date": trade_date,
        "code": normalized_code,
        "name": name,
        "side": side_norm,
        "price": float(price),
        "quantity": quantity,
        "amount": gross_amount,
        "fees": fees,
        "note": note,
        "recorded_at": now_china().isoformat(timespec="seconds"),
    }
    state.setdefault("transactions", []).append(transaction)
    return transaction


def set_position(
    state: dict[str, Any],
    *,
    code: str,
    name: str,
    quantity: int,
    cost_price: float,
    market: str | None = None,
    theme: str | None = None,
    stop_price: float | None = None,
    note: str = "",
) -> dict[str, Any]:
    normalized_code = normalize_code(code)
    positions = state.setdefault("positions", [])
    position = next((item for item in positions if normalize_code(item.get("code")) == normalized_code), None)
    if position is None:
        position = {"code": normalized_code}
        positions.append(position)
    position.update(
        {
            "code": normalized_code,
            "name": name,
            "quantity": int(quantity),
            "available": int(quantity),
            "cost_price": float(cost_price),
            "market": market or position.get("market") or ("sh" if normalized_code.startswith("6") else "sz"),
        }
    )
    if theme is not None:
        position["theme"] = theme
    if stop_price is not None:
        position["stop_price"] = float(stop_price)
    event = {
        "type": "position_sync",
        "code": normalized_code,
        "name": name,
        "quantity": int(quantity),
        "cost_price": float(cost_price),
        "stop_price": position.get("stop_price"),
        "note": note,
        "recorded_at": now_china().isoformat(timespec="seconds"),
    }
    state.setdefault("transactions", []).append(event)
    return event


def set_stop_price(
    state: dict[str, Any],
    *,
    code: str,
    stop_price: float,
    note: str = "",
) -> dict[str, Any]:
    normalized_code = normalize_code(code)
    position = next(
        (item for item in state.setdefault("positions", []) if normalize_code(item.get("code")) == normalized_code),
        None,
    )
    if position is None:
        raise ValueError(f"position not found: {normalized_code}")
    if stop_price <= 0:
        raise ValueError("stop_price must be positive")
    position["stop_price"] = float(stop_price)
    event = {
        "type": "stop_price_update",
        "code": normalized_code,
        "name": position.get("name") or normalized_code,
        "stop_price": float(stop_price),
        "note": note,
        "recorded_at": now_china().isoformat(timespec="seconds"),
    }
    state.setdefault("transactions", []).append(event)
    return event
