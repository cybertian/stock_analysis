from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from scripts import screen_final_signal_enhanced_vcp as vcp


def _vcp_like_history(current_close: float) -> pd.DataFrame:
    dates = pd.bdate_range("2026-01-01", periods=170)
    frame = pd.DataFrame(
        {
            "Open": [90.0] * len(dates),
            "High": [94.0] * len(dates),
            "Low": [86.0] * len(dates),
            "Close": [90.0] * len(dates),
            "Volume": [1000.0] * len(dates),
        },
        index=dates,
    )
    frame.iloc[20, frame.columns.get_loc("High")] = 100.0
    frame.iloc[20, frame.columns.get_loc("Low")] = 95.0
    frame.iloc[20, frame.columns.get_loc("Close")] = 98.0
    frame.iloc[25, frame.columns.get_loc("Low")] = 80.0
    frame.iloc[25, frame.columns.get_loc("Close")] = 85.0
    frame.iloc[80, frame.columns.get_loc("High")] = 100.0
    frame.iloc[-5:-2, frame.columns.get_loc("High")] = 99.0
    frame.iloc[-5:-2, frame.columns.get_loc("Low")] = 83.0
    frame.iloc[-2:, frame.columns.get_loc("High")] = 91.0
    frame.iloc[-2:, frame.columns.get_loc("Low")] = 89.0
    frame.iloc[-1, frame.columns.get_loc("Close")] = current_close
    return frame


class EnhancedVcpScreenTests(unittest.TestCase):
    def test_default_close_position_requires_at_least_60_percent(self) -> None:
        result = vcp.evaluate_user_vcp(_vcp_like_history(current_close=90.0), vcp.VcpParams())

        self.assertFalse(result["user_vcp_pass"])
        self.assertIn("close_position_low", result["failures"])
        self.assertAlmostEqual(result["close_position_pct"], 50.0)

    def test_scan_window_accepts_five_final_signals_in_recent_30_days(self) -> None:
        root = Path.cwd() / ".test_tmp" / "enhanced_vcp_recent30"
        analysis_dir = root / "data" / "analysis"
        daily_dir = root / "data" / "daily_qfq"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        daily_dir.mkdir(parents=True, exist_ok=True)

        history = _vcp_like_history(current_close=92.0)
        signals = pd.DataFrame(
            {
                "code": ["000001"] * len(history),
                "market": ["sz"] * len(history),
                "name": ["Alpha"] * len(history),
                "date": history.index,
                "final_signal": [False] * len(history),
                "is_base_stock": [True] * len(history),
                "signal_source": ["MRGC"] * len(history),
                "signal_score": [88.0] * len(history),
                "rps_20": [90.0] * len(history),
                "rps_30": [91.0] * len(history),
                "rps_50": [92.0] * len(history),
                "rps_120": [93.0] * len(history),
                "rps_250": [94.0] * len(history),
            }
        )
        signals.loc[signals.index[-6:-1], "final_signal"] = True
        signals.to_parquet(analysis_dir / "stock_daily_signals.parquet", index=False)

        qfq = history.reset_index(names="date").rename(
            columns={
                "Open": "qfq_open",
                "High": "qfq_high",
                "Low": "qfq_low",
                "Close": "qfq_close",
                "Volume": "volume",
            }
        )
        qfq.to_parquet(daily_dir / "000001.parquet", index=False)

        target = pd.Timestamp(history.index[-1])
        with (
            patch.object(vcp, "SIGNALS_PATH", analysis_dir / "stock_daily_signals.parquet"),
            patch.object(vcp, "QFQ_DIR", daily_dir),
        ):
            diagnostics = vcp.scan_window(
                target,
                target,
                vcp.VcpParams(),
                bars_left=6,
                bars_right=6,
                eligibility_lookback_days=60,
                min_recent_final_signal_days=20,
            )

        self.assertEqual(len(diagnostics), 1)
        row = diagnostics.iloc[0]
        self.assertFalse(row["current_final_signal"])
        self.assertEqual(row["recent_final_signal_days"], 5)
        self.assertEqual(row["recent_final_signal_days_30"], 5)
        self.assertEqual(row["eligibility_reason"], "RECENT_FINAL_COUNT_30")

        with (
            patch.object(vcp, "SIGNALS_PATH", analysis_dir / "stock_daily_signals.parquet"),
            patch.object(vcp, "QFQ_DIR", daily_dir),
        ):
            base_diagnostics = vcp.scan_window(
                target,
                target,
                vcp.VcpParams(),
                bars_left=6,
                bars_right=6,
                eligibility_lookback_days=60,
                min_recent_final_signal_days=20,
                candidate_pool="is_base_stock",
            )

        self.assertEqual(len(base_diagnostics), 1)
        self.assertTrue(base_diagnostics.iloc[0]["is_base_stock"])
        self.assertEqual(base_diagnostics.iloc[0]["eligibility_reason"], "BASE_STOCK")


if __name__ == "__main__":
    unittest.main()
