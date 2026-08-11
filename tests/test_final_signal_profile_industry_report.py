from __future__ import annotations

import inspect
import unittest

import pandas as pd

from scripts.analyze_final_signal_profile_industries import (
    MIN_EXPANDING_SIGNAL_COUNT,
    PROFILE_STALE_DAYS,
    _classify_industry_state,
    _cold_start_table_html,
    _industry_table_html,
    _profile_freshness,
    _stock_links,
    _write_html_report,
)


class FinalSignalProfileIndustryReportTest(unittest.TestCase):
    def test_expanding_rps_state_requires_minimum_signal_count(self) -> None:
        base = pd.Series(
            {
                "latest_signal_count": MIN_EXPANDING_SIGNAL_COUNT - 1,
                "delta_vs_prior_21d_avg": 1.0,
                "delta_5d": 1,
                "median_rps_composite_delta_5d": 5.0,
                "recent_cold_start_active_latest_count": 0,
                "active_days_prior_21d": 0,
            }
        )

        self.assertEqual(_classify_industry_state(base), "观察")

        with_cold_start = base.copy()
        with_cold_start["recent_cold_start_active_latest_count"] = 1
        self.assertEqual(_classify_industry_state(with_cold_start), "冷启动线索")

        enough_count = base.copy()
        enough_count["latest_signal_count"] = MIN_EXPANDING_SIGNAL_COUNT
        self.assertEqual(_classify_industry_state(enough_count), "数量扩散且RPS增强")

    def test_stock_links_limits_representative_stock_count(self) -> None:
        html = _stock_links(
            "Alpha(000001)；Beta(000002)；Gamma(000003)",
            limit=2,
        )

        self.assertIn("Alpha(000001)", html)
        self.assertIn("Beta(000002)", html)
        self.assertNotIn("Gamma(000003)", html)
        self.assertIn("等 3 只", html)

    def test_cold_start_table_omits_duplicate_representative_stock_column(self) -> None:
        frame = pd.DataFrame(
            [
                {
                    "first_signal_date_in_recent_5d": pd.Timestamp("2026-07-03"),
                    "profile_industry": "机器人",
                    "name": "拓斯达",
                    "code": "300607",
                    "signal_source": "QSXG",
                    "signal_score": 88.99,
                    "rps_30": 95.70,
                }
            ]
        )

        html = _cold_start_table_html(frame, "冷启动", "说明", limit=10)

        self.assertIn('class="table-scroll"', html)
        self.assertIn("拓斯达(300607)", html)
        self.assertNotIn("代表个股", html)
        self.assertNotIn("来源", html)
        self.assertNotIn("QSXG", html)

    def test_industry_table_can_hide_representative_stock_column(self) -> None:
        frame = pd.DataFrame(
            [
                {
                    "profile_industry": "PCB",
                    "latest_signal_count": 22,
                    "delta_5d": -3,
                    "delta_vs_prior_21d_avg": -3.43,
                    "median_rps_composite": 93.95,
                    "median_rps_composite_delta_5d": -1.63,
                    "industry_state": "数量收缩且RPS走弱",
                    "representative_signal_stocks": "Alpha(000001)",
                }
            ]
        )

        html = _industry_table_html(
            frame,
            "降温行业：数量收缩且 RPS 走弱",
            "说明",
            include_representative_stocks=False,
        )

        self.assertIn('class="table-scroll"', html)
        self.assertNotIn("代表个股", html)
        self.assertNotIn("Alpha", html)
        self.assertIn("PCB", html)

    def test_profile_freshness_counts_stale_profiles(self) -> None:
        latest = pd.Timestamp("2026-07-03")
        frame = pd.DataFrame(
            {
                "profile_industry": ["机器人", "未覆盖profile行业", "半导体"],
                "fetched_at": [
                    pd.Timestamp("2026-07-03 20:00:00"),
                    pd.NaT,
                    latest - pd.Timedelta(days=PROFILE_STALE_DAYS + 1),
                ],
            }
        )

        freshness = _profile_freshness(frame, latest)

        self.assertEqual(freshness["covered_count"], 2)
        self.assertEqual(freshness["total_count"], 3)
        self.assertEqual(freshness["stale_count"], 2)
        self.assertEqual(freshness["missing_fetched_at_count"], 1)

    def test_html_report_template_keeps_mobile_responsive_rules(self) -> None:
        source = inspect.getsource(_write_html_report)

        self.assertIn('name="viewport"', source)
        self.assertIn("overflow-x: hidden", source)
        self.assertIn("@media (max-width: 760px)", source)
        self.assertIn("table-layout: auto", source)
        self.assertIn("@media (max-width: 420px)", source)
        self.assertIn("overflow-wrap: anywhere", source)


if __name__ == "__main__":
    unittest.main()
