from __future__ import annotations

from argparse import Namespace
import unittest
from unittest.mock import patch

from scripts.refresh_analysis import refresh_profiles_after_analysis


class RefreshAnalysisScriptTest(unittest.TestCase):
    @staticmethod
    def args(**overrides) -> Namespace:
        values = {
            "skip_external_profiles": False,
            "external_profile_refresh_days": 30,
            "external_profile_sleep": 0.15,
            "force_external_profiles": False,
        }
        values.update(overrides)
        return Namespace(**values)

    def test_external_profiles_are_refreshed_after_analysis(self) -> None:
        expected = {
            "signal_count": 10,
            "profile_count": 10,
            "refreshed_count": 2,
            "cached_count": 8,
            "error_count": 0,
        }
        with patch("scripts.refresh_analysis.refresh_external_profiles", return_value=expected) as refresh:
            summary, status = refresh_profiles_after_analysis(
                self.args(external_profile_refresh_days=14, external_profile_sleep=0.0)
            )

        self.assertEqual(summary, expected)
        self.assertEqual(status, "ok")
        refresh.assert_called_once_with(
            refresh_days=14,
            force=False,
            sleep_seconds=0.0,
            show_progress=False,
        )

    def test_external_profile_refresh_can_be_skipped(self) -> None:
        with patch("scripts.refresh_analysis.refresh_external_profiles") as refresh:
            summary, status = refresh_profiles_after_analysis(
                self.args(skip_external_profiles=True)
            )

        self.assertIsNone(summary)
        self.assertEqual(status, "skipped")
        refresh.assert_not_called()

    def test_external_profile_failure_is_reported(self) -> None:
        with patch(
            "scripts.refresh_analysis.refresh_external_profiles",
            side_effect=RuntimeError("offline"),
        ):
            summary, status = refresh_profiles_after_analysis(self.args())

        self.assertIsNone(summary)
        self.assertEqual(status, "failed: offline")


if __name__ == "__main__":
    unittest.main()
