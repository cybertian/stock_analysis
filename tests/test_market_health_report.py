from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.market_health_report import (
    CHARTS,
    REFERENCE_CODE,
    REPORT_INDEX_CODES,
    _enrich_report_health,
    _html_document,
    _quality,
    _return_badge,
    build_index_sparkline_series,
    build_report_index_snapshot,
    build_index_breadth_overlay_data,
)


class MarketHealthReportTests(unittest.TestCase):
    def _index_history(self, periods: int = 21) -> pd.DataFrame:
        dates = pd.bdate_range("2026-01-01", periods=periods)
        rows = []
        for position, code in enumerate(REPORT_INDEX_CODES):
            for offset, date in enumerate(dates):
                rows.append(
                    {
                        "index_code": code,
                        "date": date,
                        "close": 100.0 + position + offset,
                        "source": (
                            "tencent_fallback" if code == "000699" else "tdx_local"
                        ),
                        "source_detail": code,
                    }
                )
        return pd.DataFrame(rows)

    def _latest(self) -> pd.Series:
        return pd.Series(
            {
                "date": pd.Timestamp("2026-01-29"),
                "market_breadth_state": "中性分化",
                "stock_count": 5000,
                "base_coverage_pct": 99.0,
                "b20_denominator": 4990,
                "b50_denominator": 4980,
                "b200_denominator": 4800,
                "nhnl250_denominator": 4700,
                "up_count": 2800,
                "down_count": 2000,
                "flat_count": 100,
                "net_advance_pct": 16.6667,
                "above_ma20_pct": 56.0,
                "above_ma20_pct_change_5_pp": 8.5,
                "above_ma50_pct": 53.0,
                "above_ma50_pct_change_5_pp": 4.0,
                "above_ma200_pct": 48.0,
                "above_ma200_pct_change_10_pp": 1.5,
                "new_high_250_count": 120,
                "new_low_250_count": 40,
                "new_high_250_pct": 2.55,
                "new_low_250_pct": 0.85,
                "net_nh_nl_250_pct": 1.70,
                "net_nh_nl_250_ma5": 1.20,
                "net_nh_nl_250_change_10_pp": 2.10,
            }
        )

    def test_index_snapshot_uses_fixed_groups_and_same_report_date(self) -> None:
        history = self._index_history()
        report_date = pd.Timestamp(history["date"].max())

        result = build_report_index_snapshot(history, report_date)

        self.assertEqual(result["code"].tolist(), list(REPORT_INDEX_CODES))
        self.assertEqual(
            result["group"].drop_duplicates().tolist(),
            ["规模行情", "科创梯队", "市场与板块"],
        )
        self.assertTrue(result["available"].all())
        self.assertTrue(result["ret_1_pct"].notna().all())
        self.assertTrue(result["ret_20_pct"].notna().all())
        self.assertEqual(
            result.set_index("code").loc["000699", "source"],
            "tencent_fallback",
        )

    def test_index_snapshot_does_not_use_stale_value_for_missing_same_day(self) -> None:
        history = self._index_history()
        report_date = pd.Timestamp(history["date"].max())
        history = history[
            ~(
                history["index_code"].eq("880823")
                & history["date"].eq(report_date)
            )
        ]

        result = build_report_index_snapshot(history, report_date).set_index("code")

        self.assertFalse(bool(result.loc["880823", "available"]))
        self.assertTrue(pd.isna(result.loc["880823", "ret_1_pct"]))
        self.assertTrue(pd.isna(result.loc["880823", "date"]))

    def test_report_health_metrics_are_symmetric_and_trading_day_based(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=11)
        frame = pd.DataFrame(
            {
                "date": dates,
                "stock_count": [100] * 11,
                "up_count": [60] * 10 + [80],
                "down_count": [30] * 10 + [10],
                "net_nh_nl_250_pct": list(np.arange(10, dtype=float)) + [20.0],
            }
        )

        result = _enrich_report_health(frame)

        self.assertEqual(int(result.iloc[-1]["flat_count"]), 10)
        self.assertAlmostEqual(float(result.iloc[-1]["net_advance_pct"]), 77.7778, places=3)
        self.assertAlmostEqual(
            float(result.iloc[-1]["net_nh_nl_250_change_10_pp"]),
            20.0,
        )
        self.assertFalse(pd.isna(result.iloc[-1]["net_advance_ma5"]))

    def test_quality_blocks_only_when_reference_or_breadth_gate_fails(self) -> None:
        history = self._index_history()
        report_date = pd.Timestamp(history["date"].max())
        snapshot = build_report_index_snapshot(history, report_date)
        without_micro = snapshot.copy()
        without_micro.loc[without_micro["code"].eq("880823"), "available"] = False

        ready = _quality(self._latest(), without_micro, report_date)

        self.assertEqual(ready["status"], "ready")
        self.assertIn("880823", ready["missing_indexes"])

        without_reference = snapshot.copy()
        without_reference.loc[
            without_reference["code"].eq(REFERENCE_CODE), "available"
        ] = False
        blocked = _quality(self._latest(), without_reference, report_date)
        self.assertEqual(blocked["status"], "blocked")
        self.assertTrue(any("深证综指" in item for item in blocked["failures"]))

    def test_overlay_data_aligns_dates_and_normalizes_reference_to_100(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=3)
        health = pd.DataFrame(
            {
                "date": dates,
                "above_ma50_pct": [40.0, 50.0, 60.0],
                "above_ma200_pct": [30.0, 35.0, 40.0],
            }
        )
        reference = pd.DataFrame(
            {
                "date": dates,
                "close": [200.0, 220.0, 180.0],
            }
        )

        result = build_index_breadth_overlay_data(health, reference)

        np.testing.assert_allclose(result["reference_base100"], [100.0, 110.0, 90.0])
        np.testing.assert_allclose(result["above_ma50_pct"], [40.0, 50.0, 60.0])
        np.testing.assert_allclose(result["above_ma200_pct"], [30.0, 35.0, 40.0])

    def test_index_sparklines_use_60_closes(self) -> None:
        history = self._index_history(periods=80)

        result = build_index_sparkline_series(history, history["date"].max())

        self.assertEqual(set(result), set(REPORT_INDEX_CODES))
        self.assertTrue(all(len(values) == 60 for values in result.values()))

    def test_return_badge_heat_has_visible_magnitude_range(self) -> None:
        small = _return_badge(-1.0, 10.0)
        large = _return_badge(-10.0, 10.0)

        self.assertIn("rgba(21,128,61,0.178)", small)
        self.assertIn("rgba(21,128,61,0.700)", large)

    def test_html_contains_sparklines_heat_badges_and_only_latest_chart(self) -> None:
        history = self._index_history()
        report_date = pd.Timestamp(history["date"].max())
        snapshot = build_report_index_snapshot(history, report_date)
        quality = _quality(self._latest(), snapshot, report_date)

        html = _html_document(self._latest(), quality, snapshot, history)

        self.assertIn("A股市场观察（Lean）", html)
        self.assertIn("主要指数观察", html)
        self.assertNotIn("行情大致发生在哪里", html)
        self.assertIn("规模行情", html)
        self.assertIn("科创梯队", html)
        self.assertIn("市场与板块", html)
        for filename, _, _ in CHARTS:
            self.assertIn(filename, html)
        self.assertEqual(len(CHARTS), 1)
        self.assertEqual(CHARTS[0][0], "05_index_breadth_overlay.png")
        self.assertIn("<svg class='sparkline positive'", html)
        self.assertIn("aria-label='近60个交易日走势'", html)
        self.assertIn("<th class='spark-head'>60日走势</th>", html)
        self.assertIn("<th class='num-head'>当日</th>", html)
        self.assertIn("table-layout:fixed", html)
        self.assertIn("@media(max-width:900px)", html)
        self.assertIn("grid-template-areas:'name action' 'code source' 'spark spark' 'day period'", html)
        self.assertEqual(html.count("class='kline-link'"), len(REPORT_INDEX_CODES))
        self.assertIn(
            "href='/chart.html?code=000300&amp;asset=index&amp;returnView=index-strength' target='_top'",
            html,
        )
        self.assertIn("background-color:rgba(194,65,59", html)
        self.assertNotIn("01_reference_index.png", html)
        self.assertNotIn("02_advance_decline.png", html)
        self.assertNotIn("03_ma_breadth.png", html)
        self.assertNotIn("04_net_new_high_low.png", html)
        self.assertNotIn("背离矩阵", html)
        self.assertNotIn("综合健康评分", html)


if __name__ == "__main__":
    unittest.main()
