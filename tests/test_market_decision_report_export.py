from __future__ import annotations

import inspect
import unittest

from scripts.build_market_decision_report_data import ANALYSIS_GROUP_TYPES, ETF_GROUP_TYPES
from scripts.export_market_decision_pdf import (
    build_action_items,
    build_html,
    build_follow_up_questions,
    format_generated_at,
    pct_cell,
    stock_links,
    table_html,
)


class MarketDecisionReportExportTest(unittest.TestCase):
    def test_stock_links_point_to_web_app_chart(self) -> None:
        html = stock_links("平安银行(000001)、中船特气(688146)")

        self.assertIn('/chart.html?code=000001&amp;watchlist=final', html)
        self.assertIn('/chart.html?code=688146&amp;watchlist=final', html)
        self.assertIn('target="_blank"', html)
        self.assertIn("平安银行(000001)", html)

    def test_top_gainers_table_includes_representative_stock_links(self) -> None:
        html = table_html(
            [
                {
                    "group_name": "铜",
                    "day_return_pct": 6.34,
                    "ret_5_pct": 0.98,
                    "ret_20_pct": -3.67,
                    "momentum_score": 82.53,
                    "signal_stock_count": 1,
                    "representative_stocks": "海亮股份(002203)",
                }
            ],
            "今日涨幅领先板块",
            "按板块单日收益排序。",
            12,
        )

        self.assertIn("今日涨幅领先板块", html)
        self.assertIn('class="table-scroll"', html)
        self.assertIn("代表个股", html)
        self.assertIn('/chart.html?code=002203&amp;watchlist=final', html)

    def test_analysis_group_types_exclude_etf_from_main_report(self) -> None:
        self.assertEqual(ANALYSIS_GROUP_TYPES, ("industry", "concept"))
        self.assertEqual(ETF_GROUP_TYPES, ("etf",))

    def test_action_items_use_current_rows_instead_of_static_sector_text(self) -> None:
        items = build_action_items(
            priority=[{"group_name": "机器人", "signal_stock_count": 4}],
            top=[
                {"group_name": "机器人", "signal_stock_count": 4},
                {"group_name": "黄金", "signal_stock_count": 0},
            ],
            pullbacks=[{"group_name": "农业综合"}],
            reversals=[{"group_name": "减速器"}],
        )
        html = "".join(items)

        self.assertIn("机器人", html)
        self.assertIn("黄金", html)
        self.assertIn("农业综合", html)
        self.assertIn("减速器", html)
        self.assertNotIn("煤炭", html)

    def test_follow_up_questions_are_generated_from_current_rows(self) -> None:
        questions = build_follow_up_questions(
            top=[{"group_name": "机器人"}],
            priority=[{"group_name": "化学制药"}],
            reversals=[{"group_name": "减速器"}],
            weak_neutral_count=271,
        )

        text = "\n".join(questions)
        self.assertIn("机器人", text)
        self.assertIn("化学制药", text)
        self.assertIn("减速器", text)
        self.assertIn("271", text)
        self.assertNotIn("陶瓷", text)

    def test_pct_cell_uses_a_share_red_green_colors(self) -> None:
        self.assertIn("pct-up", pct_cell(1.23))
        self.assertIn("+1.23%", pct_cell(1.23))
        self.assertIn("pct-down", pct_cell(-0.45))
        self.assertIn("-0.45%", pct_cell(-0.45))

    def test_generated_at_format_matches_report_header(self) -> None:
        self.assertEqual(
            format_generated_at("2026-06-09T22:08:04+08:00"),
            "2026-06-09 22:08:04 +0800",
        )

    def test_report_template_keeps_mobile_responsive_rules(self) -> None:
        source = inspect.getsource(build_html)

        self.assertIn('name="viewport"', source)
        self.assertIn("overflow-x: hidden", source)
        self.assertIn("@media (max-width: 760px)", source)
        self.assertIn("table-layout: auto", source)
        self.assertIn("@media (max-width: 420px)", source)
        self.assertIn("overflow-wrap: anywhere", source)


if __name__ == "__main__":
    unittest.main()
