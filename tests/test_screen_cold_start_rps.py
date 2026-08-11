from __future__ import annotations

import unittest

import pandas as pd

from scripts.screen_cold_start_rps import screen_candidates


def make_stock(
    code: str,
    dates: pd.DatetimeIndex,
    final_signal_indexes: set[int] | None = None,
    is_base_stock: bool = True,
    rps_20: float = 91.0,
    rps_30: float = 80.0,
    qfq_high_values: list[float] | None = None,
) -> pd.DataFrame:
    signal_indexes = final_signal_indexes or set()
    highs = qfq_high_values or [float(index + 1) for index in range(len(dates))]
    return pd.DataFrame(
        {
            "code": [code] * len(dates),
            "name": [f"Stock {code}"] * len(dates),
            "date": dates,
            "final_signal": [index in signal_indexes for index in range(len(dates))],
            "is_base_stock": [is_base_stock] * len(dates),
            "rps_20": [rps_20] * len(dates),
            "rps_30": [rps_30] * len(dates),
            "qfq_close": [10.0] * len(dates),
            "qfq_high": highs,
        }
    )


class ColdStartRpsScreenTests(unittest.TestCase):
    def test_recent_offset_signal_is_allowed_when_cooldown_window_is_quiet(self) -> None:
        dates = pd.date_range("2026-01-01", periods=130, freq="D")
        frame = make_stock("000001", dates, final_signal_indexes={129})

        latest_date, windows, candidates = screen_candidates(frame)

        self.assertEqual(latest_date, pd.Timestamp("2026-05-10"))
        self.assertEqual(windows["cooldown_start"], pd.Timestamp(dates[107]))
        self.assertEqual(windows["cooldown_end"], pd.Timestamp(dates[126]))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates.loc[0, "code"], "000001")
        self.assertEqual(int(candidates.loc[0, "cooldown_final_signal_days"]), 0)
        self.assertEqual(int(candidates.loc[0, "latest_offset_final_signal_days"]), 1)
        self.assertEqual(int(candidates.loc[0, "half_year_final_signal_days"]), 1)

    def test_signal_on_t_minus_three_excludes_candidate(self) -> None:
        dates = pd.date_range("2026-01-01", periods=130, freq="D")
        frame = make_stock("000001", dates, final_signal_indexes={126})

        _, _, candidates = screen_candidates(frame)

        self.assertTrue(candidates.empty)

    def test_more_than_fifteen_half_year_signal_days_excludes_candidate(self) -> None:
        dates = pd.date_range("2026-01-01", periods=130, freq="D")
        frame = make_stock("000001", dates, final_signal_indexes=set(range(10, 26)))

        _, _, candidates = screen_candidates(frame)

        self.assertTrue(candidates.empty)

    def test_requires_current_base_stock_and_strict_rps20_or_rps30_above_threshold(self) -> None:
        dates = pd.date_range("2026-01-01", periods=130, freq="D")
        frame = pd.concat(
            [
                make_stock("000001", dates, is_base_stock=False, rps_20=99.0, rps_30=99.0),
                make_stock("000002", dates, is_base_stock=True, rps_20=90.0, rps_30=80.0),
                make_stock("000003", dates, is_base_stock=True, rps_20=80.0, rps_30=90.1),
            ],
            ignore_index=True,
        )

        _, _, candidates = screen_candidates(frame)

        self.assertEqual(candidates["code"].tolist(), ["000003"])

    def test_requires_recent_half_year_or_one_year_new_high(self) -> None:
        dates = pd.date_range("2026-01-01", periods=260, freq="D")
        frame = make_stock("000001", dates, qfq_high_values=[100.0] * len(dates))

        _, _, candidates = screen_candidates(frame)

        self.assertTrue(candidates.empty)

    def test_recent_half_year_new_high_without_one_year_new_high_is_enough(self) -> None:
        dates = pd.date_range("2026-01-01", periods=260, freq="D")
        highs = [100.0] * len(dates)
        highs[20] = 500.0
        highs[-1] = 150.0
        frame = make_stock("000001", dates, qfq_high_values=highs)

        _, _, candidates = screen_candidates(frame)

        self.assertEqual(len(candidates), 1)
        self.assertTrue(bool(candidates.loc[0, "recent_half_year_new_high"]))
        self.assertFalse(bool(candidates.loc[0, "recent_one_year_new_high"]))


if __name__ == "__main__":
    unittest.main()
