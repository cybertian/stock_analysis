from __future__ import annotations

import unittest

import pandas as pd

from scripts.explore_pre_breakout import add_targets, relaxed_pre_breakout_mask


class ExplorePreBreakoutTests(unittest.TestCase):
    def test_next_day_target_does_not_cross_stock_boundary(self) -> None:
        frame = pd.DataFrame(
            {
                "code": ["000001", "000001", "000002", "000002"],
                "date": pd.to_datetime(
                    ["2026-01-01", "2026-01-02", "2026-01-01", "2026-01-02"]
                ),
                "final_signal": [False, True, False, False],
                "macd_dif": [1.0] * 4,
                "rps_20": [95.0] * 4,
                "rps_50": [95.0] * 4,
                "qfq_close": [9.0, 11.0, 9.0, 9.0],
                "prior_high20": [10.0] * 4,
                "event_vol_ratio20": [1.5] * 4,
                "close_location": [0.8] * 4,
                "prior_tight10": [0.1] * 4,
            }
        )

        result = add_targets(frame)

        self.assertTrue(bool(result.loc[0, "target_next1"]))
        self.assertFalse(bool(result.loc[1, "target_next1"]))
        self.assertFalse(bool(result.loc[2, "target_next1"]))

    def test_relaxed_mask_allows_three_percent_below_ma9_and_ma21(self) -> None:
        frame = pd.DataFrame(
            {
                "final_signal": [True],
                "macd_dif": [1.0],
                "rps_20": [90.0],
                "rps_50": [90.0],
                "qfq_close": [97.0],
                "ma9": [100.0],
                "ma21": [103.0],
                "prior_high20": [100.0],
                "prior_tight10": [0.10],
                "close_location": [0.60],
            }
        )

        self.assertTrue(bool(relaxed_pre_breakout_mask(frame)[0]))


if __name__ == "__main__":
    unittest.main()
