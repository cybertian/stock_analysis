from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.portfolio_monitor import (  # noqa: E402
    DEFAULT_ALERT_STATE_PATH,
    DEFAULT_STATE_PATH,
    acknowledge_alerts,
    active_positions,
    apply_trade,
    format_alert_message,
    load_alert_state,
    load_portfolio_state,
    monitor_once,
    run_monitor_loop,
    save_json,
    save_portfolio_state,
    set_position,
    set_stop_price,
)


def _path(value: str | None, default: Path) -> Path:
    return Path(value).resolve() if value else default


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Portfolio intraday risk monitor with WeCom alerts.")
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH), help="Portfolio state JSON path.")
    parser.add_argument("--alert-state", default=str(DEFAULT_ALERT_STATE_PATH), help="Alert dedupe state JSON path.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    snapshot = subparsers.add_parser("snapshot", help="Run one risk evaluation and print the result.")
    snapshot.add_argument("--send", action="store_true", help="Send due alerts to WeCom.")
    snapshot.add_argument("--force", action="store_true", help="Run outside trading windows.")
    snapshot.add_argument("--json", action="store_true", help="Print raw JSON summary instead of text.")

    monitor = subparsers.add_parser("monitor", help="Run the long-lived trading-hours monitor loop.")
    monitor.add_argument("--interval-seconds", type=int, default=60, help="Polling interval inside trading windows.")
    monitor.add_argument("--no-send", action="store_true", help="Do not send WeCom alerts.")
    monitor.add_argument("--force", action="store_true", help="Monitor even outside trading windows.")

    trade = subparsers.add_parser("trade", help="Append a trade and update cash/position state.")
    trade.add_argument("--date", required=True, help="Trade date, for example 2026-07-07.")
    trade.add_argument("--code", required=True)
    trade.add_argument("--name", required=True)
    trade.add_argument("--side", required=True, choices=["buy", "sell", "买入", "卖出"])
    trade.add_argument("--price", required=True, type=float)
    trade.add_argument("--quantity", required=True, type=int)
    trade.add_argument("--amount", type=float, help="Gross trade amount. Defaults to price * quantity.")
    trade.add_argument("--fees", type=float, default=0.0)
    trade.add_argument("--market", choices=["sh", "sz"])
    trade.add_argument("--note", default="")

    cash = subparsers.add_parser("cash", help="Set current cash balance.")
    cash.add_argument("--cash", required=True, type=float)
    cash.add_argument("--note", default="")

    position = subparsers.add_parser("position", help="Set or sync one current position.")
    position.add_argument("--code", required=True)
    position.add_argument("--name", required=True)
    position.add_argument("--quantity", required=True, type=int)
    position.add_argument("--cost-price", required=True, type=float)
    position.add_argument("--market", choices=["sh", "sz"])
    position.add_argument("--theme", default=None)
    position.add_argument("--stop-price", type=float, default=None)
    position.add_argument("--note", default="")

    stop = subparsers.add_parser("stop", help="Set a stop price for one current position.")
    stop.add_argument("--code", required=True)
    stop.add_argument("--stop-price", required=True, type=float)
    stop.add_argument("--note", default="")

    ack = subparsers.add_parser("ack", help="Acknowledge active alerts and suppress critical reminders.")
    ack_group = ack.add_mutually_exclusive_group(required=True)
    ack_group.add_argument("--group", help="Alert group id or current alert id.")
    ack_group.add_argument("--all-critical", action="store_true", help="Acknowledge all active critical alerts.")

    list_cmd = subparsers.add_parser("list", help="List current positions and cash.")
    list_cmd.add_argument("--json", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    state_path = _path(args.state, DEFAULT_STATE_PATH)
    alert_state_path = _path(args.alert_state, DEFAULT_ALERT_STATE_PATH)

    if args.command == "snapshot":
        result = monitor_once(state_path, alert_state_path, send=args.send, force=args.force)
        if args.json:
            printable = dict(result)
            printable["alerts"] = [alert.__dict__ for alert in result.get("alerts", [])]
            print(json.dumps(printable, ensure_ascii=False, indent=2, default=str))
        elif result.get("skipped"):
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(format_alert_message(result))
        return 0

    if args.command == "monitor":
        run_monitor_loop(
            state_path,
            alert_state_path,
            interval_seconds=args.interval_seconds,
            send=not args.no_send,
            force=args.force,
        )
        return 0

    if args.command == "trade":
        state = load_portfolio_state(state_path)
        transaction = apply_trade(
            state,
            trade_date=args.date,
            code=args.code,
            name=args.name,
            side=args.side,
            price=args.price,
            quantity=args.quantity,
            amount=args.amount,
            market=args.market,
            fees=args.fees,
            note=args.note,
        )
        save_portfolio_state(state, state_path)
        print(json.dumps({"recorded": transaction, "cash": state["account"]["cash"]}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "cash":
        state = load_portfolio_state(state_path)
        state.setdefault("account", {})["cash"] = round(float(args.cash), 2)
        state.setdefault("transactions", []).append(
            {
                "type": "cash_sync",
                "cash": round(float(args.cash), 2),
                "note": args.note,
            }
        )
        save_portfolio_state(state, state_path)
        print(json.dumps({"cash": state["account"]["cash"]}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "position":
        state = load_portfolio_state(state_path)
        event = set_position(
            state,
            code=args.code,
            name=args.name,
            quantity=args.quantity,
            cost_price=args.cost_price,
            market=args.market,
            theme=args.theme,
            stop_price=args.stop_price,
            note=args.note,
        )
        save_portfolio_state(state, state_path)
        print(json.dumps({"recorded": event}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "stop":
        state = load_portfolio_state(state_path)
        event = set_stop_price(
            state,
            code=args.code,
            stop_price=args.stop_price,
            note=args.note,
        )
        save_portfolio_state(state, state_path)
        print(json.dumps({"recorded": event}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "ack":
        alert_state = load_alert_state(alert_state_path)
        acknowledged = acknowledge_alerts(
            alert_state,
            group_id=args.group,
            all_critical=args.all_critical,
        )
        save_json(alert_state_path, alert_state)
        print(json.dumps({"acknowledged": acknowledged}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "list":
        state = load_portfolio_state(state_path)
        data = {"cash": state.get("account", {}).get("cash", 0.0), "positions": active_positions(state)}
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(f"cash: {data['cash']}")
            for position in data["positions"]:
                print(
                    f"{position['code']} {position.get('name', '')} "
                    f"qty={position['quantity']} cost={position.get('cost_price')} theme={position.get('theme', '')}"
                )
        return 0

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
