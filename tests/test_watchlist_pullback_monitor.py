from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.watchlist_pullback_monitor import (
    CHINA_TZ,
    WatchLine,
    append_realtime_daily_bar,
    calculate_lines,
    due_events,
    evaluate_line_events,
    is_line_selected,
    load_anchor_settings,
    load_watchlist_codes,
    load_watchlist_line_settings,
    mark_events_sent,
    monitor_once,
)


class WatchlistPullbackMonitorTests(unittest.TestCase):
    def test_loads_web_app_watchlist_and_anchors(self) -> None:
        root = Path(".test_tmp") / "watchlist_pullback_config"
        root.mkdir(parents=True, exist_ok=True)
        watchlist_path = root / "watchlists.json"
        anchor_path = root / "anchor_settings.json"
        watchlist_path.write_text(
            """
[
  {"id": "final", "system": true, "codes": []},
  {"id": "watchlist-2", "system": false, "codes": ["1", "000002", "000002"], "monitor_enabled_codes": ["000002", "000003"], "monitor_line_settings": {"000002": ["ema21", "avwap"]}}
]
""".strip(),
            encoding="utf-8",
        )
        anchor_path.write_text('{"1": ["2026-07-01", "2026-07-01", ""]}', encoding="utf-8")

        self.assertEqual(load_watchlist_codes("watchlist-2", watchlist_path), ["000002"])
        self.assertEqual(load_watchlist_line_settings("watchlist-2", watchlist_path), {"000002": ["ema21", "avwap"]})
        self.assertEqual(load_anchor_settings(anchor_path), {"000001": ["2026-07-01"]})

    def test_watchlist_without_monitor_enabled_codes_monitors_nothing(self) -> None:
        root = Path(".test_tmp") / "watchlist_pullback_no_enabled"
        root.mkdir(parents=True, exist_ok=True)
        watchlist_path = root / "watchlists.json"
        watchlist_path.write_text('[{"id":"watchlist-2","system":false,"codes":["000001"]}]', encoding="utf-8")

        self.assertEqual(load_watchlist_codes("watchlist-2", watchlist_path), [])

    def test_calculate_lines_uses_web_app_avwap_formula(self) -> None:
        history = pd.DataFrame(
            [
                {
                    "date": "2026-07-01",
                    "raw_close": 10.0,
                    "qfq_close": 20.0,
                    "amount": 1000.0,
                    "volume": 1.0,
                },
                {
                    "date": "2026-07-02",
                    "raw_close": 12.0,
                    "qfq_close": 24.0,
                    "amount": 2400.0,
                    "volume": 2.0,
                },
            ]
        )
        history["date"] = pd.to_datetime(history["date"]).dt.date

        lines = calculate_lines(history, ["2026-07-01"], "000001", "Alpha")
        by_label = {line.label: line.value for line in lines}

        self.assertIn("EMA9", by_label)
        self.assertIn("AVWAP1 2026-07-01", by_label)
        self.assertAlmostEqual(by_label["AVWAP1 2026-07-01"], (1000.0 * 2 + 2400.0 * 2) / ((1.0 + 2.0) * 100))

    def test_evaluate_line_events_near_breakdown_and_reclaim(self) -> None:
        line = WatchLine("000001", "Alpha", "ema9", "EMA9", 10.0)
        near_events, state = evaluate_line_events(line, 10.1, {}, near_pct=1.5)
        self.assertEqual([event.event_type for event in near_events], ["near"])
        self.assertEqual(state["last_side"], "above")

        break_events, state = evaluate_line_events(line, 9.8, state, near_pct=1.5)
        self.assertEqual([event.event_type for event in break_events], ["break_down"])
        self.assertTrue(state["breached"])

        reclaim_events, state = evaluate_line_events(line, 10.2, state, near_pct=1.5)
        self.assertEqual([event.event_type for event in reclaim_events], ["reclaim"])
        self.assertFalse(state["breached"])

    def test_line_selection_treats_avwap_as_all_anchor_lines(self) -> None:
        self.assertFalse(is_line_selected(WatchLine("000001", "Alpha", "ema9", "EMA9", 10.0), ["ema21", "avwap"]))
        self.assertTrue(is_line_selected(WatchLine("000001", "Alpha", "ema21", "EMA21", 10.0), ["ema21", "avwap"]))
        self.assertTrue(is_line_selected(WatchLine("000001", "Alpha", "avwap_2", "AVWAP2 2026-07-01", 10.0), ["ema21", "avwap"]))

    def test_due_events_suppresses_duplicate_near_same_day(self) -> None:
        line = WatchLine("000001", "Alpha", "ema9", "EMA9", 10.0)
        events, _ = evaluate_line_events(line, 10.1, {}, near_pct=1.5)
        moment = datetime(2026, 7, 16, 10, 0, tzinfo=CHINA_TZ)
        state: dict[str, object] = {"sent": {}, "sent_count": 0}

        due = due_events(events, state, moment, cooldown_minutes=15)
        self.assertEqual(len(due), 1)
        mark_events_sent(due, state, moment)
        self.assertEqual(due_events(events, state, moment.replace(hour=11), cooldown_minutes=15), [])

    def test_append_realtime_daily_bar_replaces_same_date(self) -> None:
        history = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "market": "sz",
                    "date": pd.Timestamp("2026-07-16").date(),
                    "raw_close": 10.0,
                    "qfq_close": 20.0,
                    "raw_open": 9.8,
                    "raw_high": 10.2,
                    "raw_low": 9.7,
                    "qfq_open": 19.6,
                    "qfq_high": 20.4,
                    "qfq_low": 19.4,
                    "amount": 1000.0,
                    "volume": 1.0,
                }
            ]
        )
        quote = pd.Series(
            {
                "code": "000001",
                "market": "sz",
                "realtime_price": 11.0,
                "realtime_open": 10.0,
                "realtime_high": 11.2,
                "realtime_low": 9.9,
                "realtime_amount": 5000.0,
                "realtime_volume": 5.0,
                "realtime_snapshot_at": datetime(2026, 7, 16, 10, 0),
            }
        )

        out = append_realtime_daily_bar(history, quote, "000001")

        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(float(out.iloc[-1]["raw_close"]), 11.0)
        self.assertAlmostEqual(float(out.iloc[-1]["qfq_close"]), 22.0)

    def test_monitor_once_updates_state_without_sending_when_no_due_events(self) -> None:
        root = Path(".test_tmp") / "watchlist_monitor_once"
        data_dir = root / "data"
        daily_dir = data_dir / "daily_qfq"
        state_path = root / "state.json"
        watchlist_path = root / "watchlists.json"
        anchor_path = root / "anchors.json"
        daily_dir.mkdir(parents=True, exist_ok=True)
        watchlist_path.write_text(
            '[{"id":"watchlist-2","system":false,"codes":["000001"],"monitor_enabled_codes":["000001"]}]',
            encoding="utf-8",
        )
        anchor_path.write_text("{}", encoding="utf-8")
        pd.DataFrame(
            [
                {
                    "code": "000001",
                    "market": "sz",
                    "date": "2026-07-15",
                    "raw_close": 10.0,
                    "qfq_close": 10.0,
                    "raw_open": 10.0,
                    "raw_high": 10.0,
                    "raw_low": 10.0,
                    "qfq_open": 10.0,
                    "qfq_high": 10.0,
                    "qfq_low": 10.0,
                    "amount": 1000.0,
                    "volume": 1.0,
                }
            ]
        ).to_parquet(daily_dir / "000001.parquet")
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "market": "sz",
                    "name": "Alpha",
                    "realtime_price": 12.0,
                    "realtime_open": 12.0,
                    "realtime_high": 12.0,
                    "realtime_low": 12.0,
                    "realtime_amount": 1200.0,
                    "realtime_volume": 1.0,
                    "realtime_snapshot_at": datetime(2026, 7, 16, 10, 0),
                }
            ]
        )

        with patch(
            "src.watchlist_pullback_monitor.fetch_tencent_realtime_quotes",
            return_value=type("Result", (), {"quotes": quotes, "errors": []})(),
        ):
            result = monitor_once(
                watchlist_path=watchlist_path,
                anchor_path=anchor_path,
                state_path=state_path,
                data_dir=data_dir,
                send=True,
                force=True,
                moment=datetime(2026, 7, 16, 10, 0, tzinfo=CHINA_TZ),
            )

        self.assertEqual(result.get("send_skipped"), "no_due_events")
        self.assertTrue(state_path.exists())

    def test_monitor_once_filters_events_by_selected_lines(self) -> None:
        root = Path(".test_tmp") / "watchlist_monitor_line_filter"
        data_dir = root / "data"
        daily_dir = data_dir / "daily_qfq"
        state_path = root / "state.json"
        watchlist_path = root / "watchlists.json"
        anchor_path = root / "anchors.json"
        daily_dir.mkdir(parents=True, exist_ok=True)
        watchlist_path.write_text(
            """
[{"id":"watchlist-2","system":false,"codes":["000001"],"monitor_enabled_codes":["000001"],"monitor_line_settings":{"000001":["ema21"]}}]
""".strip(),
            encoding="utf-8",
        )
        anchor_path.write_text("{}", encoding="utf-8")
        state_path.write_text(
            """
{"version":1,"lines":{"000001:ema9":{"last_side":"above"},"000001:ema21":{"last_side":"above"}},"sent":{},"sent_count":0}
""".strip(),
            encoding="utf-8",
        )
        pd.DataFrame(
            [
                {
                    "code": "000001",
                    "market": "sz",
                    "date": "2026-07-15",
                    "raw_close": 10.0,
                    "qfq_close": 10.0,
                    "amount": 1000.0,
                    "volume": 1.0,
                }
            ]
        ).to_parquet(daily_dir / "000001.parquet")
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "market": "sz",
                    "name": "Alpha",
                    "realtime_price": 9.8,
                    "realtime_snapshot_at": datetime(2026, 7, 16, 10, 0),
                }
            ]
        )
        lines = [
            WatchLine("000001", "Alpha", "ema9", "EMA9", 10.0),
            WatchLine("000001", "Alpha", "ema21", "EMA21", 10.0),
        ]

        with (
            patch("src.watchlist_pullback_monitor.fetch_tencent_realtime_quotes", return_value=type("Result", (), {"quotes": quotes, "errors": []})()),
            patch("src.watchlist_pullback_monitor.calculate_lines", return_value=lines),
        ):
            result = monitor_once(
                watchlist_path=watchlist_path,
                anchor_path=anchor_path,
                state_path=state_path,
                data_dir=data_dir,
                force=True,
                moment=datetime(2026, 7, 16, 10, 0, tzinfo=CHINA_TZ),
            )

        self.assertEqual([event["label"] for event in result["events"]], ["EMA21"])


if __name__ == "__main__":
    unittest.main()
