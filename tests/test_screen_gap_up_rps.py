from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_gap_up_rps import screen_candidates


def make_rows(
    code: str,
    dates: pd.DatetimeIndex,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    rps20: list[float],
    rps30: list[float],
    is_base_stock: bool = True,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "code": [code] * len(dates),
            "market": ["sz"] * len(dates),
            "name": [f"Stock {code}"] * len(dates),
            "date": dates,
            "qfq_open": opens,
            "qfq_high": highs,
            "qfq_low": lows,
            "qfq_close": closes,
            "rps_20": rps20,
            "rps_30": rps30,
            "is_base_stock": [is_base_stock] * len(dates),
        }
    )


class GapUpRpsScreenTests(unittest.TestCase):
    def test_rps_and_gap_hits_can_be_on_different_recent_days(self) -> None:
        dates = pd.date_range("2026-01-01", periods=8, freq="D")
        frame = make_rows(
            "000001",
            dates,
            opens=[10, 10, 10, 10, 10, 10, 10.6, 10.2],
            highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 11.0, 11.1],
            lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.4, 10.6],
            closes=[10, 10, 10, 10, 10, 10, 10.8, 10.9],
            rps20=[80, 80, 80, 80, 99, 80, 80, 80],
            rps30=[80, 80, 80, 80, 80, 80, 80, 80],
        )

        _, _, candidates = screen_candidates(frame)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates.loc[0, "recent_rps_hit_dates"], "2026-01-05")
        self.assertEqual(candidates.loc[0, "recent_gap_up_dates"], "2026-01-07")

    def test_gap_with_close_below_open_can_pass_by_close_position(self) -> None:
        dates = pd.date_range("2026-01-01", periods=8, freq="D")
        frame = make_rows(
            "000001",
            dates,
            opens=[10, 10, 10, 10, 10, 10, 10.6, 10.7],
            highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 11.0, 11.1],
            lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.0, 10.6],
            closes=[10, 10, 10, 10, 10, 10, 10.55, 10.9],
            rps20=[80, 80, 80, 80, 80, 80, 80, 80],
            rps30=[80, 80, 80, 80, 80, 80, 98.5, 80],
        )

        _, _, candidates = screen_candidates(frame)

        self.assertEqual(len(candidates), 1)
        self.assertLess(candidates.loc[0, "latest_gap_close"], candidates.loc[0, "latest_gap_open"])
        self.assertGreaterEqual(candidates.loc[0, "latest_gap_close_position_pct"], 50.0)

    def test_default_gap_threshold_is_three_point_nine_pct(self) -> None:
        dates = pd.date_range("2026-01-01", periods=8, freq="D")
        frame = pd.concat(
            [
                make_rows(
                    "000001",
                    dates,
                    opens=[10, 10, 10, 10, 10, 10, 10.39, 10.2],
                    highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 10.7, 10.6],
                    lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.3, 10.1],
                    closes=[10, 10, 10, 10, 10, 10, 10.5, 10.4],
                    rps20=[80, 80, 80, 80, 99, 80, 80, 80],
                    rps30=[80] * 8,
                ),
                make_rows(
                    "000002",
                    dates,
                    opens=[10, 10, 10, 10, 10, 10, 10.38, 10.2],
                    highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 10.7, 10.6],
                    lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.3, 10.1],
                    closes=[10, 10, 10, 10, 10, 10, 10.5, 10.4],
                    rps20=[80, 80, 80, 80, 99, 80, 80, 80],
                    rps30=[80] * 8,
                ),
            ],
            ignore_index=True,
        )

        _, _, candidates = screen_candidates(frame)

        self.assertEqual(candidates["code"].tolist(), ["000001"])
        self.assertAlmostEqual(candidates.loc[0, "gap_threshold_pct"], 3.9)

    def test_obvious_gap_fade_is_excluded(self) -> None:
        dates = pd.date_range("2026-01-01", periods=8, freq="D")
        frame = make_rows(
            "000001",
            dates,
            opens=[10, 10, 10, 10, 10, 10, 10.6, 10.7],
            highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 11.0, 11.1],
            lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.0, 10.6],
            closes=[10, 10, 10, 10, 10, 10, 10.2, 10.3],
            rps20=[80, 80, 80, 80, 99, 80, 80, 80],
            rps30=[80, 80, 80, 80, 80, 80, 80, 80],
        )

        _, _, candidates = screen_candidates(frame)

        self.assertTrue(candidates.empty)

    def test_requires_base_stock_and_recent_rps_hit(self) -> None:
        dates = pd.date_range("2026-01-01", periods=8, freq="D")
        qualified_gap = dict(
            opens=[10, 10, 10, 10, 10, 10, 10.6, 10.7],
            highs=[10.2, 10.2, 10.2, 10.2, 10.2, 10.2, 11.0, 11.1],
            lows=[9.8, 9.8, 9.8, 9.8, 9.8, 9.8, 10.4, 10.6],
            closes=[10, 10, 10, 10, 10, 10, 10.8, 10.9],
        )
        frame = pd.concat(
            [
                make_rows(
                    "000001",
                    dates,
                    rps20=[80] * 8,
                    rps30=[80] * 8,
                    is_base_stock=True,
                    **qualified_gap,
                ),
                make_rows(
                    "000002",
                    dates,
                    rps20=[80, 80, 80, 80, 99, 80, 80, 80],
                    rps30=[80] * 8,
                    is_base_stock=False,
                    **qualified_gap,
                ),
            ],
            ignore_index=True,
        )

        _, _, candidates = screen_candidates(frame)

        self.assertTrue(candidates.empty)


if __name__ == "__main__":
    unittest.main()
