from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.watchlist_pullback_monitor import (  # noqa: E402
    DEFAULT_STATE_PATH,
    DEFAULT_WATCHLIST_ID,
    format_events_message,
    monitor_once,
    run_monitor_loop,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Watchlist EMA/AVWAP pullback monitor with Bark alerts.")
    parser.add_argument("--watchlist-id", default=DEFAULT_WATCHLIST_ID, help="Web app watchlist id, e.g. watchlist-2.")
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH), help="Alert state JSON path.")
    parser.add_argument("--near-pct", type=float, default=1.5, help="Distance above a line that counts as near.")
    parser.add_argument("--cooldown-minutes", type=int, default=15, help="Cooldown for cross/reclaim events.")

    subparsers = parser.add_subparsers(dest="command", required=True)
    snapshot = subparsers.add_parser("snapshot", help="Run one evaluation.")
    snapshot.add_argument("--send", action="store_true", help="Send due Bark alerts.")
    snapshot.add_argument("--force", action="store_true", help="Run outside trading windows.")
    snapshot.add_argument("--json", action="store_true", help="Print raw JSON.")

    monitor = subparsers.add_parser("monitor", help="Run the long-lived monitor loop.")
    monitor.add_argument("--interval-seconds", type=int, default=60)
    monitor.add_argument("--no-send", action="store_true")
    monitor.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    state_path = Path(args.state).resolve()

    if args.command == "snapshot":
        result = monitor_once(
            watchlist_id=args.watchlist_id,
            state_path=state_path,
            send=args.send,
            force=args.force,
            near_pct=args.near_pct,
            cooldown_minutes=args.cooldown_minutes,
        )
        if args.json or result.get("skipped"):
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        else:
            events = result.get("notification_events") or result.get("events") or []
            if events:
                from src.watchlist_pullback_monitor import WatchEvent

                print(format_events_message([WatchEvent(**event) for event in events], result["timestamp"]))
            else:
                print(json.dumps({"timestamp": result["timestamp"], "events": 0}, ensure_ascii=False))
        return 0

    if args.command == "monitor":
        run_monitor_loop(
            watchlist_id=args.watchlist_id,
            interval_seconds=args.interval_seconds,
            send=not args.no_send,
            force=args.force,
            near_pct=args.near_pct,
            cooldown_minutes=args.cooldown_minutes,
        )
        return 0

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

