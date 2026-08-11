from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from scripts.optimize_pre_breakout_scanner import (
    feasible_next_day_breakout_mask,
    select_daily_top_n,
)


class OptimizePreBreakoutScannerTests(unittest.TestCase):
    def test_select_daily_top_n_caps_each_date(self) -> None:
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    [
                        "2026-01-01",
                        "2026-01-01",
                        "2026-01-01",
                        "2026-01-02",
                        "2026-01-02",
                    ]
                ),
                "code": ["1", "2", "3", "1", "2"],
            }
        )
        score = np.array([1.0, 3.0, 2.0, 5.0, 4.0])
        mask = np.ones(len(frame), dtype=bool)

        selected = select_daily_top_n(frame, score, mask, 2)

        np.testing.assert_array_equal(
            np.flatnonzero(selected),
            np.array([1, 2, 3, 4]),
        )

    def test_feasible_mask_uses_board_specific_daily_limit(self) -> None:
        frame = pd.DataFrame(
            {
                "code": ["600001", "300001", "600002"],
                "qfq_close": [100.0, 100.0, 100.0],
                "prior_high20": [112.0, 118.0, 95.0],
            }
        )

        result = feasible_next_day_breakout_mask(frame)

        np.testing.assert_array_equal(
            result,
            np.array([False, True, False]),
        )


if __name__ == "__main__":
    unittest.main()
