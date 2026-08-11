from __future__ import annotations

import json
import unittest
from pathlib import Path

import pandas as pd

from scripts.screen_pullback_base import merge_pullback_base_candidates


class PullbackBaseScreenTests(unittest.TestCase):
    def test_merge_keeps_best_setup_provenance_and_real_event_date(self) -> None:
        ema = pd.DataFrame(
            {
                "code": ["000001"],
                "date": [pd.Timestamp("2026-07-09")],
                "pullback_touch_date": [pd.Timestamp("2026-07-09")],
                "nearby_ema": ["EMA21"],
                "setup_tier": ["primary"],
                "setup_status": ["reclaimed"],
                "setup_score": [82.0],
                "rps_30": [95.0],
            }
        )
        persistent = pd.DataFrame(
            {
                "code": ["000001"],
                "date": [pd.Timestamp("2026-07-09")],
                "pullback_low_date": [pd.Timestamp("2026-07-08")],
                "nearby_ma": ["MA200"],
                "setup_tier": ["deep_repair"],
                "setup_status": ["touch"],
                "setup_score": [99.0],
                "rps_30": [20.0],
            }
        )

        out = merge_pullback_base_candidates(
            ema,
            persistent,
            data_dir=Path.cwd() / ".test_tmp" / "pullback_merge_no_snapshot",
        )

        self.assertEqual(out.loc[0, "setup_tier"], "primary")
        self.assertEqual(out.loc[0, "nearby_ema"], "EMA21")
        self.assertEqual(out.loc[0, "setup_event_date"], "2026-07-09")
        self.assertEqual(out.loc[0, "setup_tags"], "ema_pullback|ma_pullback")
        details = json.loads(out.loc[0, "setup_details"])
        self.assertEqual({item["setup_type"] for item in details}, {"ema_pullback", "ma_pullback"})


if __name__ == "__main__":
    unittest.main()
