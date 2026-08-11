from __future__ import annotations

import unittest

import pandas as pd

from src.group_momentum_report import (
    _format_representative_stocks,
    attach_group_signals,
    build_final_signals,
    build_group_momentum,
)


class GroupMomentumReportTests(unittest.TestCase):
    def test_representative_stocks_link_to_full_chart_page(self) -> None:
        html = _format_representative_stocks("中船特气(688146)、风华高科(000636)")

        self.assertIn('/chart.html?code=688146&amp;watchlist=final', html)
        self.assertIn('target="_top"', html)
        self.assertIn("风华高科(000636)", html)

    def test_representative_stocks_use_all_final_signals_sorted_by_rps30(self) -> None:
        date = pd.Timestamp("2026-06-05")
        signals = pd.DataFrame(
            {
                "date": [date] * 12,
                "code": [f"{index:06d}" for index in range(12)],
                "name": [f"stock-{index}" for index in range(12)],
                "signal_score": list(reversed(range(12))),
                "rps_30": list(range(12)),
                "signal_source": ["QSXG"] * 12,
                "final_signal": [True] * 11 + [False],
            }
        )
        members = pd.DataFrame(
            {
                "group_code": ["group"] * 12,
                "component_code": signals["code"],
            }
        )
        groups = pd.DataFrame({"group_code": ["group"]})

        final_signals = build_final_signals(signals, date)
        result = attach_group_signals(groups, final_signals, members, representative_stocks=10)

        self.assertEqual(result.loc[0, "signal_stock_count"], 11)
        representatives = result.loc[0, "representative_stocks"]
        self.assertTrue(representatives.startswith("stock-10(000010)、stock-9(000009)"))
        self.assertNotIn("stock-0(000000)", representatives)

    def test_representative_stocks_are_capped_at_eleven(self) -> None:
        signals = pd.DataFrame(
            {
                "code": [f"{index:06d}" for index in range(15)],
                "name": [f"stock-{index}" for index in range(15)],
                "rps_30": list(range(15)),
                "signal_source": ["QSXG"] * 15,
            }
        )
        members = pd.DataFrame(
            {
                "group_code": ["group"] * 15,
                "component_code": signals["code"],
            }
        )

        result = attach_group_signals(
            pd.DataFrame({"group_code": ["group"]}),
            signals,
            members,
            representative_stocks=18,
        )

        self.assertEqual(result.loc[0, "signal_stock_count"], 15)
        self.assertEqual(result.loc[0, "representative_stocks"].count(")、") + 1, 11)

    def test_mapping_members_are_used_when_group_has_no_final_signals(self) -> None:
        signals = pd.DataFrame(
            {
                "code": ["999999"],
                "name": ["unmatched"],
                "rps_30": [99.0],
                "signal_source": ["QSXG"],
            }
        )
        members = pd.DataFrame(
            {
                "group_code": ["group"] * 3,
                "component_code": ["000003", "000001", "000002"],
                "component_name": ["third", "first", "second"],
                "component_rank": [3, 1, 2],
                "component_weight": [30.0, 10.0, 20.0],
            }
        )

        result = attach_group_signals(
            pd.DataFrame({"group_code": ["group"]}),
            signals,
            members,
            representative_stocks=11,
        )

        self.assertEqual(result.loc[0, "signal_stock_count"], 0)
        self.assertEqual(
            result.loc[0, "representative_stocks"],
            "first(000001)、second(000002)、third(000003)",
        )

    def test_daily_ranks_by_one_day_return(self) -> None:
        dates = pd.bdate_range("2026-05-20", periods=6)
        rows = []
        closes = {
            "high-rps-low-return": [10, 10, 10, 10, 10, 10.1],
            "low-rps-high-return": [10, 10, 10, 10, 10, 11.0],
        }
        for code, values in closes.items():
            rps = 99 if code == "high-rps-low-return" else 20
            for date, close in zip(dates, values):
                rows.append(
                    {
                        "group_code": code,
                        "group_name": code,
                        "group_type": "concept",
                        "date": date,
                        "close": close,
                        "rps_5": rps,
                        "rps_10": rps,
                        "rps_20": rps,
                        "rps_50": rps,
                    }
                )

        result = build_group_momentum(pd.DataFrame(rows), dates[-1], "daily")

        self.assertEqual(result.loc[0, "group_code"], "low-rps-high-return")
        self.assertEqual(result.loc[0, "rank_metric_name"], "ret_1")

    def test_weekly_ranks_by_rps5(self) -> None:
        dates = pd.bdate_range("2026-05-20", periods=11)
        rows = []
        for code, rps_5 in {"best": 98, "middle": 70, "worst": 30}.items():
            for index, date in enumerate(dates):
                rows.append(
                    {
                        "group_code": code,
                        "group_name": code,
                        "group_type": "concept",
                        "date": date,
                        "close": 10 + index,
                        "rps_5": rps_5,
                        "rps_10": 50,
                        "rps_20": 50,
                        "rps_50": 50,
                    }
                )

        result = build_group_momentum(pd.DataFrame(rows), dates[-1], "weekly")

        self.assertEqual(result.loc[0, "group_code"], "best")
        self.assertEqual(result.loc[0, "rank_metric_name"], "rps_5")

    def test_daily_momentum_score_excludes_rps50(self) -> None:
        dates = pd.bdate_range("2026-05-20", periods=6)
        rows = [
            {
                "group_code": "weighted",
                "group_name": "weighted",
                "group_type": "concept",
                "date": date,
                "close": 10 + index,
                "rps_5": 100.0,
                "rps_10": 80.0,
                "rps_20": 40.0,
                "rps_50": 0.0,
            }
            for index, date in enumerate(dates)
        ]

        result = build_group_momentum(pd.DataFrame(rows), dates[-1], "daily")

        self.assertAlmostEqual(result.loc[0, "momentum_score"], 73.0)


if __name__ == "__main__":
    unittest.main()
