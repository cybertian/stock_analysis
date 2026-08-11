from __future__ import annotations

import unittest
from unittest.mock import patch

import pandas as pd

from src.market_health import (
    MarketHealthConfig,
    add_index_health_factors,
    apply_market_state_machine,
    build_distribution_pressure,
    build_market_divergence,
)
from src.analysis_pipeline import _add_group_factors
from src.market_indexes import index_universe_frame
from src.tencent_validate import fetch_tencent_qfq


class MarketHealthTests(unittest.TestCase):
    def test_strict_new_high_does_not_repeat_at_equal_price(self) -> None:
        dates = pd.bdate_range("2025-01-01", periods=23)
        close = list(range(1, 21)) + [21, 21, 22]
        stock = pd.DataFrame(
            {
                "date": dates,
                "qfq_close": close,
                "qfq_high": close,
                "qfq_low": close,
            }
        )

        factors = _add_group_factors(stock)

        self.assertTrue(bool(factors.iloc[20]["new_high_20"]))
        self.assertFalse(bool(factors.iloc[21]["new_high_20"]))
        self.assertTrue(bool(factors.iloc[22]["new_high_20"]))
        self.assertEqual(int(factors.iloc[-1]["history_days"]), 23)

    def test_divergence_keeps_market_scope_and_confirmation_separate(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=60)
        breadth = pd.DataFrame(
            {
                "date": dates,
                "above_ma50_pct_change_20_pp": [0.0] * 59 + [-12.0],
                "above_ma200_pct_change_50_pp": [0.0] * 60,
                "net_nh_nl_250_ma5": [0.0] * 55 + [-0.6] * 5,
            }
        )
        rows = []
        for code in ["000001", "399106"]:
            for idx, date in enumerate(dates):
                rows.append(
                    {
                        "index_code": code,
                        "date": date,
                        "close": 100.0 if idx <= 39 else 104.0,
                        "source": "tdx_local",
                    }
                )

        result = build_market_divergence(breadth, pd.DataFrame(rows))
        current = result[
            result["date"].eq(dates[-1])
            & result["index_code"].eq("000001")
            & result["horizon"].eq("tactical")
        ].iloc[0]

        self.assertEqual(int(current["direction"]), -1)
        self.assertEqual(current["market_scope"], "上海")
        self.assertEqual(current["breadth_confirmation"], "新高/新低确认")
        self.assertEqual(int(current["matrix_value"]), -2)

    def test_index_universe_does_not_map_internal_codes_to_same_number_stocks(self) -> None:
        universe = index_universe_frame()
        paths = universe.set_index("code")["day_file"].to_dict()
        fallback = universe.set_index("code")["allow_tencent_fallback"].to_dict()

        self.assertTrue(paths["000688"].endswith(r"sh\lday\sh000688.day"))
        self.assertTrue(paths["000698"].endswith(r"sh\lday\sh000698.day"))
        self.assertTrue(paths["000699"].endswith(r"sh\lday\sh000699.day"))
        self.assertTrue(paths["000852"].endswith(r"sh\lday\sh000852.day"))
        self.assertTrue(paths["880823"].endswith(r"sh\lday\sh880823.day"))
        self.assertFalse(paths["000698"].endswith(r"sz\lday\sz000698.day"))
        self.assertNotIn("932000", paths)
        self.assertFalse(bool(fallback["880823"]))
        self.assertTrue(bool(fallback["000699"]))

    def test_distribution_day_requires_decline_and_higher_activity(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=30)
        frame = pd.DataFrame(
            {
                "index_code": ["000300"] * len(dates),
                "index_name": ["沪深300"] * len(dates),
                "market": ["sh"] * len(dates),
                "segment": ["broad"] * len(dates),
                "role": ["大盘权重"] * len(dates),
                "date": dates,
                "open": [100.0] * len(dates),
                "high": [101.0] * len(dates),
                "low": [98.0] * len(dates),
                "close": [100.0] * 29 + [99.0],
                "amount": list(range(100, 129)) + [200],
                "volume": [10.0] * len(dates),
                "source": ["test"] * len(dates),
            }
        )

        result = add_index_health_factors(frame)

        self.assertTrue(bool(result.iloc[-1]["distribution_day"]))
        self.assertFalse(bool(result.iloc[-2]["distribution_day"]))

    def test_market_distribution_counts_correlated_indexes_once_per_date(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=3)
        rows = []
        for code in ["000300", "399006"]:
            for idx, date in enumerate(dates):
                rows.append(
                    {
                        "index_code": code,
                        "date": date,
                        "is_distribution_core": True,
                        "distribution_day": idx == 2,
                        "suspected_distribution_day": False,
                    }
                )
        pressure, events = build_distribution_pressure(
            pd.DataFrame(rows), MarketHealthConfig()
        )

        self.assertEqual(int(events.iloc[-1]["distribution_index_count"]), 2)
        self.assertEqual(int(pressure.iloc[-1]["distribution_count_25"]), 1)
        self.assertEqual(float(pressure.iloc[-1]["distribution_weighted_25"]), 1.0)

    def test_follow_through_day_confirms_rally_attempt_on_day_four(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=6)
        health = pd.DataFrame(
            {
                "date": dates,
                "median_ret_1_pct": [0.5] * 6,
                "trend_score": [55.0] * 6,
                "above_ma20_pct": [40, 41, 42, 45, 46, 47],
                "up_share_pct": [60.0] * 6,
                "distribution_weighted_25": [0.0] * 6,
            }
        )
        index_rows = []
        for code in ["000300", "399006"]:
            for idx, date in enumerate(dates):
                index_rows.append(
                    {
                        "date": date,
                        "index_code": code,
                        "is_distribution_core": True,
                        "ret_1": 0.016 if idx == 3 else 0.005,
                        "turnover_higher": idx == 3,
                        "close_location": 0.8,
                        "drawdown_20": -0.02,
                    }
                )

        result = apply_market_state_machine(
            health, pd.DataFrame(index_rows), MarketHealthConfig()
        )

        self.assertTrue(bool(result.iloc[3]["follow_through_day"]))
        self.assertTrue(bool(result.iloc[3]["strong_follow_through_day"]))
        self.assertEqual(result.iloc[3]["market_state"], "确认上涨")

    def test_tencent_empty_windows_return_empty_frame(self) -> None:
        with patch(
            "src.tencent_validate._fetch_tencent_qfq_once",
            return_value=pd.DataFrame(),
        ):
            result = fetch_tencent_qfq(
                "sh", "932000", "2023-08-11", "2026-06-12"
            )

        self.assertTrue(result.empty)


if __name__ == "__main__":
    unittest.main()
