from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_activation import merge_activation_candidates
from scripts.screen_price_utils import fill_latest_change_pct


class ActivationScreenTests(unittest.TestCase):
    def test_non_final_candidates_below_primary_threshold_are_watch_tier(self) -> None:
        cold = pd.DataFrame(
            {
                "code": ["000001", "000002"],
                "name": ["Strong", "Weak"],
                "date": [pd.Timestamp("2026-07-03")] * 2,
                "current_final_signal": [False, False],
                "current_rps20_or30_max": [96.0, 94.0],
                "rps_20": [96.0, 94.0],
                "rps_30": [91.0, 93.0],
            }
        )

        out = merge_activation_candidates(cold, pd.DataFrame(), primary_rps_threshold=95.0)

        tiers = dict(zip(out["code"], out["tier"]))
        self.assertEqual(tiers["000001"], "primary")
        self.assertEqual(tiers["000002"], "watch")
        self.assertIn("weak_observation", out.loc[out["code"].eq("000002"), "activation_reason"].iloc[0])

    def test_gap_and_cold_start_tags_are_combined_per_code(self) -> None:
        cold = pd.DataFrame(
            {
                "code": ["000001"],
                "name": ["Alpha"],
                "date": [pd.Timestamp("2026-07-03")],
                "current_final_signal": [False],
                "current_rps20_or30_max": [96.0],
            }
        )
        gap = pd.DataFrame(
            {
                "code": ["000001"],
                "name": ["Alpha"],
                "date": [pd.Timestamp("2026-07-03")],
                "final_signal": [False],
                "current_rps20_or30_max": [95.0],
                "latest_gap_up_date": [pd.Timestamp("2026-07-02")],
                "latest_gap_up_pct": [5.1],
            }
        )

        out = merge_activation_candidates(cold, gap)

        self.assertEqual(len(out), 1)
        self.assertEqual(out.loc[0, "activation_tags"], "gap_up|cold_start")
        self.assertEqual(out.loc[0, "tier"], "primary")

    def test_missing_change_pct_is_filled_from_latest_factor_snapshot(self) -> None:
        candidates = pd.DataFrame(
            {
                "code": ["1", "2"],
                "qfq_close": [pd.NA, 20.0],
                "change_pct": [pd.NA, 5.0],
            }
        )
        factors = pd.DataFrame(
            {
                "code": ["000001", "000002", "000001", "000002"],
                "date": [pd.Timestamp("2026-07-02")] * 2 + [pd.Timestamp("2026-07-03")] * 2,
                "qfq_close": [10.0, 19.0, 11.0, 20.0],
            }
        )

        out = fill_latest_change_pct(candidates, factors, pd.Timestamp("2026-07-03"))

        self.assertEqual(out.loc[0, "code"], "000001")
        self.assertEqual(out.loc[0, "qfq_close"], 11.0)
        self.assertAlmostEqual(out.loc[0, "change_pct"], 10.0)
        self.assertAlmostEqual(out.loc[1, "change_pct"], 5.0)

    def test_setup_event_date_uses_real_trigger_instead_of_as_of_date(self) -> None:
        cold = pd.DataFrame(
            {
                "code": ["000001"],
                "date": [pd.Timestamp("2026-07-09")],
                "recent_new_high_dates": ["2026-07-07"],
                "current_final_signal": [False],
                "current_rps20_or30_max": [96.0],
            }
        )
        gap = pd.DataFrame(
            {
                "code": ["000001"],
                "date": [pd.Timestamp("2026-07-09")],
                "latest_gap_up_date": [pd.Timestamp("2026-07-08")],
                "recent_gap_up_dates": ["2026-07-08"],
                "recent_rps_hit_dates": ["2026-07-08|2026-07-09"],
                "current_final_signal": [False],
                "current_rps20_or30_max": [96.0],
                "qfq_close": [11.0],
                "latest_gap_low": [10.0],
                "latest_gap_high": [10.8],
            }
        )

        out = merge_activation_candidates(cold, gap)

        self.assertEqual(out.loc[0, "as_of_date"], "2026-07-09")
        self.assertEqual(out.loc[0, "setup_event_date"], "2026-07-08")
        self.assertTrue(out.loc[0, "gap_rps_same_day"])


if __name__ == "__main__":
    unittest.main()
