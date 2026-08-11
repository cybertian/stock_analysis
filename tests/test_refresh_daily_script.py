from __future__ import annotations

from argparse import Namespace
import unittest

from scripts.refresh_daily import build_steps


class RefreshDailyScriptTest(unittest.TestCase):
    @staticmethod
    def args(**overrides) -> Namespace:
        values = {
            "skip_market_decision_report": False,
            "skip_market_health_report": False,
            "skip_profile_industry_report": False,
            "skip_screen_profile_refresh": False,
            "screen_profile_refresh_days": 1,
            "force_screen_profiles": False,
        }
        values.update(overrides)
        return Namespace(**values)

    def test_daily_refresh_includes_market_decision_report_after_analysis(self) -> None:
        steps = build_steps(self.args())
        command_args = [step.args for step in steps]

        self.assertIn(("scripts/generate_market_decision_report.py",), command_args)
        self.assertIn(("scripts/analyze_final_signal_profile_industries.py",), command_args)
        self.assertIn(("scripts/refresh_market_indexes.py",), command_args)
        self.assertIn(("scripts/refresh_market_health.py",), command_args)
        self.assertIn(("scripts/generate_market_health_report.py",), command_args)
        self.assertIn(("scripts/screen_activation.py",), command_args)
        self.assertIn(
            ("scripts/screen_final_signal_enhanced_vcp.py", "--date", "latest"),
            command_args,
        )
        self.assertIn(
            ("scripts/screen_pullback_base.py", "--date", "latest", "--skip-vcp"),
            command_args,
        )
        self.assertIn(
            (
                "scripts/refresh_profiles_for_screen.py",
                "--latest-screen",
                "outputs/activation/*_activation_candidates.csv",
                "--latest-screen",
                "outputs/pullback_base/*_pullback_base_candidates.csv",
                "--refresh-days",
                "1",
            ),
            command_args,
        )
        self.assertLess(
            command_args.index(("scripts/refresh_analysis.py",)),
            command_args.index(("scripts/refresh_market_indexes.py",)),
        )
        self.assertLess(
            command_args.index(("scripts/refresh_market_indexes.py",)),
            command_args.index(("scripts/refresh_market_health.py",)),
        )
        self.assertLess(
            command_args.index(("scripts/refresh_market_health.py",)),
            command_args.index(("scripts/generate_market_health_report.py",)),
        )
        self.assertLess(
            command_args.index(("scripts/generate_market_health_report.py",)),
            command_args.index(("scripts/screen_activation.py",)),
        )
        self.assertLess(
            command_args.index(("scripts/screen_activation.py",)),
            command_args.index(
                ("scripts/screen_pullback_base.py", "--date", "latest", "--skip-vcp")
            ),
        )
        self.assertLess(
            command_args.index(
                ("scripts/screen_pullback_base.py", "--date", "latest", "--skip-vcp")
            ),
            command_args.index(
                (
                    "scripts/refresh_profiles_for_screen.py",
                    "--latest-screen",
                    "outputs/activation/*_activation_candidates.csv",
                    "--latest-screen",
                    "outputs/pullback_base/*_pullback_base_candidates.csv",
                    "--refresh-days",
                    "1",
                )
            ),
        )
        self.assertLess(
            command_args.index(
                (
                    "scripts/refresh_profiles_for_screen.py",
                    "--latest-screen",
                    "outputs/activation/*_activation_candidates.csv",
                    "--latest-screen",
                    "outputs/pullback_base/*_pullback_base_candidates.csv",
                    "--refresh-days",
                    "1",
                )
            ),
            command_args.index(("scripts/generate_market_decision_report.py",)),
        )
        self.assertNotIn(("scripts/screen_gap_up_rps.py",), command_args)
        self.assertNotIn(("scripts/screen_cold_start_rps.py",), command_args)
        self.assertNotIn(("scripts/screen_final_signal_ema_pullback.py",), command_args)
        self.assertNotIn(("scripts/screen_persistent_signal_ma_pullback.py",), command_args)
        self.assertLess(
            command_args.index(("scripts/refresh_analysis.py",)),
            command_args.index(("scripts/screen_final_signal_enhanced_vcp.py", "--date", "latest")),
        )
        self.assertLess(
            command_args.index(("scripts/refresh_analysis.py",)),
            command_args.index(("scripts/analyze_final_signal_profile_industries.py",)),
        )
        self.assertNotIn(("scripts/generate_group_momentum_report.py", "--period", "both"), command_args)

    def test_market_health_report_can_be_skipped(self) -> None:
        steps = build_steps(self.args(skip_market_health_report=True))

        self.assertIn(("scripts/refresh_market_health.py",), [step.args for step in steps])
        self.assertNotIn(("scripts/generate_market_health_report.py",), [step.args for step in steps])

    def test_market_decision_report_can_be_skipped(self) -> None:
        steps = build_steps(self.args(skip_market_decision_report=True))

        self.assertNotIn(
            ("scripts/generate_market_decision_report.py",),
            [step.args for step in steps],
        )

    def test_profile_industry_report_can_be_skipped(self) -> None:
        steps = build_steps(self.args(skip_profile_industry_report=True))

        self.assertNotIn(
            ("scripts/analyze_final_signal_profile_industries.py",),
            [step.args for step in steps],
        )

    def test_screen_profile_refresh_can_be_skipped(self) -> None:
        steps = build_steps(self.args(skip_screen_profile_refresh=True))

        self.assertNotIn(
            "scripts/refresh_profiles_for_screen.py",
            [step.args[0] for step in steps],
        )

    def test_screen_profile_refresh_can_be_forced(self) -> None:
        steps = build_steps(self.args(force_screen_profiles=True))
        screen_profile_steps = [
            step.args for step in steps if step.args[0] == "scripts/refresh_profiles_for_screen.py"
        ]

        self.assertEqual(len(screen_profile_steps), 1)
        self.assertIn("--force", screen_profile_steps[0])

    def test_daily_refresh_ends_with_tencent_validation_for_ten_stocks(self) -> None:
        steps = build_steps(self.args())

        self.assertEqual(
            steps[-1].args,
            (
                "scripts/validate_init.py",
                "--sample-size",
                "10",
                "--per-stock-dates",
                "20",
            ),
        )


if __name__ == "__main__":
    unittest.main()
