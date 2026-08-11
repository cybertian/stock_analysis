from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_persistent_signal_ma_pullback import _evaluate_stock


class PersistentSignalMaPullbackTests(unittest.TestCase):
    def test_ma_specific_ceiling_excludes_rebound_that_is_too_far_from_support(self) -> None:
        dates = pd.date_range("2026-01-01", periods=6, freq="D")
        history = pd.DataFrame(
            {
                "date": [date.date() for date in dates],
                "qfq_low": [101.0, 101.0, 100.5, 100.0, 105.0, 109.0],
                "qfq_close": [101.0, 101.0, 100.5, 100.0, 105.0, 110.0],
                "ma9": [103.0, 103.0, 102.0, 101.0, 101.0, 101.0],
                "ma21": [104.0, 104.0, 102.0, 101.0, 101.0, 101.0],
                "ma50": [100.0] * 6,
                "ma120": [200.0] * 6,
                "ma200": [300.0] * 6,
            }
        )
        recent_dates = set(history["date"].tail(5))

        excluded = _evaluate_stock(
            history,
            dates[-1].date(),
            recent_dates,
            ma_distance_pct=3.0,
            latest_support_floor_pct=3.0,
            support_ceiling_pct_by_ma={50: 8.0, 120: 12.0, 200: 15.0},
        )
        included = _evaluate_stock(
            history,
            dates[-1].date(),
            recent_dates,
            ma_distance_pct=3.0,
            latest_support_floor_pct=3.0,
            support_ceiling_pct_by_ma={50: 12.0, 120: 12.0, 200: 15.0},
        )

        self.assertEqual(excluded, [])
        self.assertEqual(len(included), 1)
        self.assertEqual(included[0]["nearby_ma"], "MA50")
        self.assertAlmostEqual(included[0]["latest_support_deviation_pct"], 10.0)


if __name__ == "__main__":
    unittest.main()
