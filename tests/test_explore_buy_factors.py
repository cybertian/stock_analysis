from __future__ import annotations

import unittest

import numpy as np

from scripts.explore_buy_factors import event_indices, wilson_interval


class ExploreBuyFactorsTests(unittest.TestCase):
    def test_event_indices_uses_pre_start_history_for_rising_edge(self) -> None:
        trigger = np.array([False, True, True, False, True], dtype=bool)
        eligible = np.array([False, False, True, True, True], dtype=bool)
        same_stock = np.array([False, True, True, True, True], dtype=bool)
        codes = np.array(["000001"] * 5)
        stock_days = np.arange(5)

        result = event_indices(
            trigger,
            eligible,
            same_stock,
            codes,
            stock_days,
        )

        np.testing.assert_array_equal(result, np.array([4]))

    def test_wilson_interval_contains_observed_probability(self) -> None:
        low, high = wilson_interval(55, 100)

        self.assertLess(low, 55.0)
        self.assertGreater(high, 55.0)


if __name__ == "__main__":
    unittest.main()
