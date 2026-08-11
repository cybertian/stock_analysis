from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.portfolio_monitor import (
    CHINA_TZ,
    RiskAlert,
    acknowledge_alerts,
    apply_trade,
    due_alerts,
    evaluate_portfolio,
    is_trading_window,
    load_portfolio_state,
    mark_alerts_sent,
    monitor_once,
    save_portfolio_state,
    validate_quote_health,
)


class PortfolioMonitorTests(unittest.TestCase):
    def test_evaluate_flags_account_and_position_risk(self) -> None:
        moment = datetime(2026, 7, 8, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "account": {"cash": 0.0},
            "positions": [
                {
                    "code": "000001",
                    "name": "测试股票",
                    "market": "sz",
                    "quantity": 1000,
                    "cost_price": 100.0,
                    "theme": "测试主题",
                }
            ],
            "risk_context": {
                "baseline_date": "2026-07-08",
                "prev_close_asset": 100000.0,
                "intraday_high_asset": 104000.0,
            },
        }
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "realtime_price": 93.0,
                    "realtime_prev_close": 100.0,
                    "realtime_high": 108.0,
                    "realtime_change_pct": -7.0,
                }
            ]
        )

        result = evaluate_portfolio(state, quotes, root=Path("missing-root"), moment=moment)
        alert_ids = {alert.alert_id for alert in result["alerts"]}

        self.assertIn("account_loss_stop", alert_ids)
        self.assertIn("account_high_pullback_reduce", alert_ids)
        self.assertIn("position_cost_loss_sell_000001", alert_ids)
        self.assertIn("position_day_loss_contribution_critical_000001", alert_ids)
        self.assertAlmostEqual(result["account"]["account_return_pct"], -7.0)

    def test_evaluate_flags_profit_protection(self) -> None:
        moment = datetime(2026, 7, 8, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "account": {"cash": 0.0},
            "positions": [
                {
                    "code": "000001",
                    "name": "测试股票",
                    "market": "sz",
                    "quantity": 1000,
                    "cost_price": 90.0,
                }
            ],
            "risk_context": {
                "baseline_date": "2026-07-08",
                "prev_close_asset": 100000.0,
                "intraday_high_asset": 100000.0,
            },
        }
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "realtime_price": 104.5,
                    "realtime_prev_close": 100.0,
                    "realtime_high": 104.5,
                    "realtime_change_pct": 4.5,
                }
            ]
        )

        result = evaluate_portfolio(state, quotes, root=Path("missing-root"), moment=moment)
        alert_ids = {alert.alert_id for alert in result["alerts"]}

        self.assertIn("account_profit_must_reduce", alert_ids)
        self.assertAlmostEqual(result["account"]["account_return_pct"], 4.5)

    def test_position_cost_profit_milestones_escalate_once(self) -> None:
        moment = datetime(2026, 7, 8, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "account": {"cash": 100000.0},
            "positions": [
                {
                    "code": "000001",
                    "name": "娴嬭瘯鑲＄エ",
                    "market": "sz",
                    "quantity": 100,
                    "cost_price": 100.0,
                }
            ],
            "risk_context": {
                "baseline_date": "2026-07-08",
                "prev_close_asset": 110000.0,
                "intraday_high_asset": 110000.0,
            },
        }
        alert_state: dict[str, object] = {"sent": {}, "active": {}}

        def profit_alert_at(price: float, current: datetime) -> RiskAlert:
            quotes = pd.DataFrame(
                [
                    {
                        "code": "000001",
                        "realtime_price": price,
                        "realtime_prev_close": 100.0,
                        "realtime_high": price,
                    }
                ]
            )
            result = evaluate_portfolio(state, quotes, root=Path("missing-root"), moment=current)
            return next(alert for alert in result["alerts"] if alert.alert_id.startswith("position_cost_profit_"))

        first = due_alerts([profit_alert_at(116.0, moment)], alert_state, {}, moment)
        self.assertEqual([alert.alert_id for alert in first], ["position_cost_profit_15_000001"])
        mark_alerts_sent(first, alert_state, moment)

        repeated = due_alerts([profit_alert_at(116.5, moment.replace(hour=10, minute=5))], alert_state, {}, moment.replace(hour=10, minute=5))
        self.assertEqual(repeated, [])

        second = due_alerts([profit_alert_at(121.0, moment.replace(hour=10, minute=10))], alert_state, {}, moment.replace(hour=10, minute=10))
        self.assertEqual([alert.alert_id for alert in second], ["position_cost_profit_20_000001"])
        mark_alerts_sent(second, alert_state, moment.replace(hour=10, minute=10))

        third = due_alerts([profit_alert_at(131.0, moment.replace(hour=10, minute=20))], alert_state, {}, moment.replace(hour=10, minute=20))
        self.assertEqual([alert.alert_id for alert in third], ["position_cost_profit_30_000001"])
        mark_alerts_sent(third, alert_state, moment.replace(hour=10, minute=20))

        recovered = due_alerts([], alert_state, {}, moment.replace(hour=10, minute=30))
        self.assertEqual(recovered, [])

    def test_apply_trade_appends_history_and_updates_cost(self) -> None:
        state = {
            "account": {"cash": 10000.0},
            "positions": [
                {
                    "code": "000001",
                    "name": "测试股票",
                    "market": "sz",
                    "quantity": 100,
                    "cost_price": 10.0,
                }
            ],
            "transactions": [],
        }

        trade = apply_trade(
            state,
            trade_date="2026-07-08",
            code="000001",
            name="测试股票",
            side="buy",
            price=12.0,
            quantity=100,
            amount=1200.0,
        )

        self.assertEqual(trade["side"], "buy")
        self.assertEqual(state["positions"][0]["quantity"], 200)
        self.assertAlmostEqual(state["positions"][0]["cost_price"], 11.0)
        self.assertAlmostEqual(state["positions"][0]["last_value"], 2400.0)
        self.assertAlmostEqual(state["account"]["cash"], 8800.0)
        self.assertEqual(len(state["transactions"]), 1)

    def test_state_round_trip(self) -> None:
        path = Path(".test_tmp") / "portfolio_monitor_test_state.json"
        state = {"account": {"cash": 123.45}, "positions": [], "transactions": []}
        save_portfolio_state(state, path)
        loaded = load_portfolio_state(path)
        self.assertEqual(loaded["account"]["cash"], 123.45)
        self.assertIn("risk_rules", loaded)

    def test_trading_window(self) -> None:
        self.assertFalse(is_trading_window(datetime(2026, 7, 8, 9, 29, tzinfo=CHINA_TZ)))
        self.assertTrue(is_trading_window(datetime(2026, 7, 8, 9, 30, tzinfo=CHINA_TZ)))
        self.assertTrue(is_trading_window(datetime(2026, 7, 8, 14, 59, tzinfo=CHINA_TZ)))
        self.assertFalse(is_trading_window(datetime(2026, 7, 11, 10, 0, tzinfo=CHINA_TZ)))

    def test_quote_health_rejects_stale_and_incomplete_quotes(self) -> None:
        moment = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        positions = [
            {"code": "000001", "name": "甲"},
            {"code": "000002", "name": "乙"},
        ]
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "realtime_price": 10.0,
                    "realtime_prev_close": 9.8,
                    "realtime_snapshot_at": datetime(2026, 7, 10, 9, 57, tzinfo=CHINA_TZ),
                }
            ]
        )

        errors = validate_quote_health(positions, quotes, moment, max_age_seconds=120)

        self.assertTrue(any("过期" in error for error in errors))
        self.assertTrue(any("行情缺失" in error for error in errors))

    def test_stale_quotes_do_not_update_portfolio_risk_context(self) -> None:
        path = Path(".test_tmp") / "portfolio_stale_quote_state.json"
        alert_path = Path(".test_tmp") / "portfolio_stale_quote_alerts.json"
        state = {
            "account": {"cash": 1000.0, "last_monitor_asset": 2000.0, "last_monitor_positions_value": 1000.0},
            "positions": [{"code": "000001", "name": "测试股票", "quantity": 100, "cost_price": 10.0}],
            "risk_context": {"baseline_date": "2026-07-10", "prev_close_asset": 2000.0, "intraday_high_asset": 2100.0},
        }
        save_portfolio_state(state, path)
        moment = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        stale_quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "realtime_price": 12.0,
                    "realtime_prev_close": 10.0,
                    "realtime_snapshot_at": datetime(2026, 7, 10, 9, 57, tzinfo=CHINA_TZ),
                }
            ]
        )

        with patch("src.portfolio_monitor.fetch_quotes_for_positions", return_value=(stale_quotes, [])):
            result = monitor_once(path, alert_path, force=True, moment=moment)

        loaded = load_portfolio_state(path)
        self.assertTrue(result["risk_update_blocked"])
        self.assertEqual(loaded["risk_context"]["intraday_high_asset"], 2100.0)
        self.assertNotIn("last_monitor_at", loaded["account"])

    def test_projected_stop_risk_and_high_volatility_weight(self) -> None:
        moment = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "account": {"cash": 300000.0},
            "positions": [{"code": "000001", "name": "测试股票", "quantity": 1000, "cost_price": 100.0}],
            "risk_context": {"baseline_date": "2026-07-10", "prev_close_asset": 400000.0, "intraday_high_asset": 400000.0},
        }
        quotes = pd.DataFrame(
            [{"code": "000001", "realtime_price": 100.0, "realtime_prev_close": 100.0, "realtime_high": 100.0}]
        )

        with patch("src.portfolio_monitor.adr20_pct", return_value=7.0):
            result = evaluate_portfolio(state, quotes, root=Path("missing-root"), moment=moment)
        alert_ids = {alert.alert_id for alert in result["alerts"]}

        self.assertIn("position_weight_critical_000001", alert_ids)
        self.assertIn("position_stop_risk_watch_000001", alert_ids)
        self.assertAlmostEqual(result["positions"][0]["projected_stop_risk_pct"], 1.75)

    def test_rapid_rise_requires_price_and_amount_acceleration(self) -> None:
        moment = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "account": {"cash": 100000.0},
            "positions": [{"code": "000001", "name": "测试股票", "quantity": 1000, "cost_price": 90.0}],
            "risk_context": {
                "baseline_date": "2026-07-10",
                "prev_close_asset": 200000.0,
                "intraday_high_asset": 200000.0,
                "quote_samples": {
                    "000001": [
                        {"at": "2026-07-10T09:50:00+08:00", "price": 100.0, "amount": 100.0},
                        {"at": "2026-07-10T09:55:00+08:00", "price": 102.0, "amount": 200.0},
                    ]
                },
            },
        }
        quotes = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "realtime_price": 106.0,
                    "realtime_prev_close": 100.0,
                    "realtime_high": 106.0,
                    "realtime_amount": 450.0,
                    "realtime_snapshot_at": moment,
                }
            ]
        )

        result = evaluate_portfolio(state, quotes, root=Path("missing-root"), moment=moment)

        self.assertIn("position_rapid_rise_000001", {alert.alert_id for alert in result["alerts"]})
        self.assertAlmostEqual(result["positions"][0]["amount_speed_ratio"], 2.5)

    def test_alert_lifecycle_enter_escalate_acknowledge_and_recover(self) -> None:
        rules = {"critical_alert_cooldown_minutes": 15}
        state: dict[str, object] = {"sent": {}, "active": {}}
        start = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        warning = RiskAlert("risk_watch", "warning", "风险观察", "观察", (2, "risk_watch", "风险观察"), "risk", 1, True)
        critical = RiskAlert("risk_critical", "critical", "强风控", "处理", (0, "risk_critical", "强风控"), "risk", 3, True)

        first = due_alerts([warning], state, rules, start)
        self.assertEqual([alert.alert_id for alert in first], ["risk_watch"])
        mark_alerts_sent(first, state, start)
        self.assertEqual(due_alerts([warning], state, rules, start.replace(hour=11)), [])

        escalated = due_alerts([critical], state, rules, start.replace(hour=11, minute=1))
        self.assertEqual([alert.alert_id for alert in escalated], ["risk_critical"])
        mark_alerts_sent(escalated, state, start.replace(hour=11, minute=1))
        reminder = due_alerts([critical], state, rules, start.replace(hour=11, minute=17))
        self.assertEqual([alert.alert_id for alert in reminder], ["risk_critical"])
        acknowledged = acknowledge_alerts(state, all_critical=True, moment=start.replace(hour=11, minute=18))
        self.assertEqual(acknowledged, ["risk"])
        self.assertEqual(due_alerts([critical], state, rules, start.replace(hour=11, minute=30)), [])

        recovered = due_alerts([], state, rules, start.replace(hour=11, minute=31))
        self.assertEqual(len(recovered), 1)
        self.assertTrue(recovered[0].alert_id.startswith("recovery_"))

    def test_quote_chain_block_preserves_existing_risk_states(self) -> None:
        moment = datetime(2026, 7, 10, 10, 0, tzinfo=CHINA_TZ)
        state = {
            "sent": {},
            "active": {
                "position_weight_000001": {
                    "alert_id": "position_weight_watch_000001",
                    "severity": "warning",
                    "level": 1,
                    "title": "单股集中度提醒",
                    "last_sent_at": moment.isoformat(timespec="seconds"),
                }
            },
        }
        chain_error = RiskAlert(
            "quote_chain_error",
            "critical",
            "行情链路异常",
            "行情过期",
            (0, "quote_chain_error", "行情链路异常"),
            "quote_chain_error",
            1,
            False,
        )

        due = due_alerts([chain_error], state, {}, moment, preserve_unseen=True)

        self.assertIn("position_weight_000001", state["active"])
        self.assertFalse(any(alert.alert_id.startswith("recovery_") for alert in due))


if __name__ == "__main__":
    unittest.main()
