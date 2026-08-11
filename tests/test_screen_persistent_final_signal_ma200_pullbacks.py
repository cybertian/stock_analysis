from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_persistent_final_signal_ma200_pullbacks import (
    screen_candidates,
)


class PersistentFinalSignalMa200PullbackTests(unittest.TestCase):
    def test_requires_ten_distinct_signal_months_and_ma200_pullback(self) -> None:
        dates = pd.date_range("2025-07-01", "2026-06-12", freq="D")
        monthly_hits = set(
            pd.date_range("2025-07-01", periods=10, freq="MS").strftime("%Y-%m-%d")
        )
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "final_signal": [
                    date.strftime("%Y-%m-%d") in monthly_hits for date in dates
                ],
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": [100.0] * (len(dates) - 1) + [101.0],
                "qfq_high": [120.0] * len(dates),
                "ma200": [100.0] * len(dates),
            }
        )

        _, _, result = screen_candidates(signals, factors)

        self.assertEqual(len(result), 1)
        self.assertEqual(int(result.loc[0, "signal_months"]), 10)
        self.assertAlmostEqual(float(result.loc[0, "ma200_distance_pct"]), 1.0)

    def test_excludes_stock_with_only_nine_signal_months(self) -> None:
        dates = pd.date_range("2025-07-01", "2026-06-12", freq="D")
        monthly_hits = set(
            pd.date_range("2025-07-01", periods=9, freq="MS").strftime("%Y-%m-%d")
        )
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "final_signal": [
                    date.strftime("%Y-%m-%d") in monthly_hits for date in dates
                ],
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": [120.0] * (len(dates) - 1) + [101.0],
                "qfq_high": [120.0] * len(dates),
                "ma200": [100.0] * len(dates),
            }
        )

        _, _, result = screen_candidates(signals, factors)

        self.assertTrue(result.empty)

    def test_can_require_at_least_200_signal_days(self) -> None:
        dates = pd.date_range("2025-07-01", periods=240, freq="D")
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "final_signal": [True] * 200 + [False] * 40,
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": [120.0] * (len(dates) - 1) + [101.0],
                "qfq_high": [120.0] * len(dates),
                "ma200": [100.0] * len(dates),
            }
        )

        _, _, result = screen_candidates(
            signals,
            factors,
            min_signal_months=0,
            min_signal_days=200,
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(int(result.loc[0, "signal_days"]), 200)

        _, _, excluded = screen_candidates(
            signals.assign(final_signal=[True] * 199 + [False] * 41),
            factors,
            min_signal_months=0,
            min_signal_days=200,
        )
        self.assertTrue(excluded.empty)

    def test_can_match_ma120_when_ma200_is_not_nearby(self) -> None:
        dates = pd.date_range("2025-07-01", periods=240, freq="D")
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "final_signal": [True] * 180 + [False] * 60,
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": [100.0] * (len(dates) - 1) + [101.0],
                "qfq_high": [120.0] * len(dates),
                "ma200": [70.0] * len(dates),
            }
        )

        _, _, result = screen_candidates(
            signals,
            factors,
            min_signal_months=0,
            min_signal_days=180,
            moving_average_windows=(120, 200),
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result.loc[0, "nearest_ma"], "MA120")

    def test_recent_week_touch_can_pass_when_current_price_rebounds_above_ma10(
        self,
    ) -> None:
        dates = pd.date_range("2025-07-01", periods=240, freq="D")
        closes = [100.0] * 235 + [100.0, 101.0, 103.0, 105.0, 107.0]
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "final_signal": [True] * 140 + [False] * 100,
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": closes,
                "qfq_high": [120.0] * len(dates),
                "ma200": [100.0] * len(dates),
            }
        )

        _, _, result = screen_candidates(
            signals,
            factors,
            min_signal_months=0,
            min_signal_days=140,
            moving_average_windows=(120, 200),
            recent_ma_touch_days=5,
            require_above_ma10=True,
        )

        self.assertEqual(len(result), 1)
        self.assertTrue(bool(result.loc[0, "above_ma10"]))
        self.assertEqual(
            pd.Timestamp(result.loc[0, "recent_ma_touch_date"]), dates[-2]
        )


if __name__ == "__main__":
    unittest.main()
