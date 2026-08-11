from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_sparse_final_signals_after_streak import screen_sparse_signals


class SparseFinalSignalsAfterStreakTests(unittest.TestCase):
    def test_prior_streak_can_end_up_to_five_days_before_window(self) -> None:
        dates = pd.date_range("2026-01-01", periods=30, freq="D")
        signal = [False] * 30
        signal[10:15] = [True] * 5
        signal[-1] = True
        frame = pd.DataFrame(
            {
                "code": ["002709"] * 30,
                "name": ["天赐材料"] * 30,
                "date": dates,
                "final_signal": signal,
                "rps_50": [91.0] * 30,
                "rps_120": [80.0] * 30,
                "rps_250": [70.0] * 30,
            }
        )

        _, details, final = screen_sparse_signals(frame)

        self.assertEqual(set(details["window"]), {"2w", "3w"})
        self.assertEqual(len(final), 1)
        self.assertEqual(int(final.loc[0, "recent_2w_signal_days"]), 1)
        self.assertEqual(int(final.loc[0, "prior_2w_streak_days"]), 5)
        self.assertEqual(int(final.loc[0, "prior_2w_gap_trading_days"]), 5)

    def test_prior_streak_more_than_five_days_before_window_is_excluded(self) -> None:
        dates = pd.date_range("2026-01-01", periods=30, freq="D")
        signal = [False] * 30
        signal[4:9] = [True] * 5
        signal[-1] = True
        frame = pd.DataFrame(
            {
                "code": ["002709"] * 30,
                "date": dates,
                "final_signal": signal,
                "rps_50": [91.0] * 30,
                "rps_120": [80.0] * 30,
                "rps_250": [70.0] * 30,
            }
        )

        _, details, final = screen_sparse_signals(frame)

        self.assertTrue(details.empty)
        self.assertTrue(final.empty)

    def test_recent_signal_limit_is_applied_per_window(self) -> None:
        dates = pd.date_range("2026-01-01", periods=30, freq="D")
        signal = [False] * 30
        signal[0:5] = [True] * 5
        signal[-4:] = [True] * 4
        frame = pd.DataFrame(
            {
                "code": ["000001"] * 30,
                "date": dates,
                "final_signal": signal,
                "rps_50": [91.0] * 30,
                "rps_120": [80.0] * 30,
                "rps_250": [70.0] * 30,
            }
        )

        _, details, final = screen_sparse_signals(frame)

        self.assertTrue(details.empty)
        self.assertTrue(final.empty)

    def test_at_least_one_long_rps_must_be_strictly_above_90(self) -> None:
        dates = pd.date_range("2026-01-01", periods=30, freq="D")
        signal = [False] * 30
        signal[10:15] = [True] * 5
        frame = pd.DataFrame(
            {
                "code": ["000001"] * 30,
                "date": dates,
                "final_signal": signal,
                "rps_50": [90.0] * 30,
                "rps_120": [89.0] * 30,
                "rps_250": [90.0] * 30,
            }
        )

        _, details, final = screen_sparse_signals(frame)

        self.assertTrue(details.empty)
        self.assertTrue(final.empty)


if __name__ == "__main__":
    unittest.main()
