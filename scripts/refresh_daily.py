from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STOCK_APP_PORT = 8765
STOCK_APP_START_CMD = ROOT / "ensure_stock_analysis_app.cmd"


@dataclass(frozen=True)
class RefreshStep:
    name: str
    args: tuple[str, ...]


def build_steps(args: argparse.Namespace) -> list[RefreshStep]:
    steps = [
        RefreshStep("stock qfq incremental refresh", ("scripts/refresh_incremental.py",)),
        RefreshStep("group daily refresh", ("scripts/refresh_groups.py",)),
        RefreshStep("group factor refresh", ("scripts/refresh_group_analysis.py",)),
        RefreshStep("stock analysis refresh", ("scripts/refresh_analysis.py",)),
        RefreshStep("market index refresh", ("scripts/refresh_market_indexes.py",)),
        RefreshStep("market health refresh", ("scripts/refresh_market_health.py",)),
        RefreshStep("Activation screen", ("scripts/screen_activation.py",)),
        RefreshStep(
            "VCP screen",
            ("scripts/screen_final_signal_enhanced_vcp.py", "--date", "latest"),
        ),
        RefreshStep(
            "Pullback/Base screen",
            ("scripts/screen_pullback_base.py", "--date", "latest", "--skip-vcp"),
        ),
    ]
    if not getattr(args, "skip_market_health_report", False):
        steps.insert(
            6,
            RefreshStep(
                "market health Lean V1 report",
                ("scripts/generate_market_health_report.py",),
            ),
        )
    if not getattr(args, "skip_screen_profile_refresh", False):
        screen_profile_args = [
            "scripts/refresh_profiles_for_screen.py",
            "--latest-screen",
            "outputs/activation/*_activation_candidates.csv",
            "--latest-screen",
            "outputs/pullback_base/*_pullback_base_candidates.csv",
            "--refresh-days",
            str(getattr(args, "screen_profile_refresh_days", 1)),
        ]
        if getattr(args, "force_screen_profiles", False):
            screen_profile_args.append("--force")
        steps.append(
            RefreshStep(
                "screen profile refresh",
                tuple(screen_profile_args),
            )
        )
    if not args.skip_market_decision_report:
        steps.append(
            RefreshStep("market decision report", ("scripts/generate_market_decision_report.py",))
        )
    if not args.skip_profile_industry_report:
        steps.append(
            RefreshStep(
                "final signal profile industry report",
                ("scripts/analyze_final_signal_profile_industries.py",),
            )
        )
    steps.append(
        RefreshStep(
            "Tencent qfq price validation",
            (
                "scripts/validate_init.py",
                "--sample-size",
                "10",
                "--per-stock-dates",
                "20",
            ),
        )
    )
    return steps


def run_step(step: RefreshStep) -> int:
    command = [sys.executable, *step.args]
    print(f"\n==> {step.name}: {' '.join(command)}", flush=True)
    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode != 0:
        print(f"daily refresh stopped: step={step.name}, exit_code={completed.returncode}")
    return completed.returncode


def stock_analysis_app_is_running(port: int = STOCK_APP_PORT) -> bool:
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/manage_stock_app.py",
            "health",
            "--quiet",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        check=False,
    )
    return completed.returncode == 0


def ensure_stock_analysis_app(port: int = STOCK_APP_PORT) -> int:
    print("\n==> stock analysis app health/start", flush=True)
    if stock_analysis_app_is_running(port):
        print(f"stock analysis app already running: http://127.0.0.1:{port}/")
        return 0

    if not STOCK_APP_START_CMD.exists():
        print(f"daily refresh stopped: missing cmd={STOCK_APP_START_CMD}")
        return 1

    command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(STOCK_APP_START_CMD), "--port", str(port)]
    print(f"stock analysis app is down; starting via cmd: {' '.join(command)}", flush=True)
    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode != 0:
        print(f"daily refresh stopped: step=stock analysis app start, exit_code={completed.returncode}")
    return completed.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the daily local A-share incremental refresh.")
    parser.add_argument(
        "--skip-market-health-report",
        action="store_true",
        help="Skip generating the Lean V1 market health HTML and PNG report.",
    )
    parser.add_argument(
        "--skip-market-decision-report",
        action="store_true",
        help="Skip generating the A-share market decision HTML report.",
    )
    parser.add_argument(
        "--skip-profile-industry-report",
        action="store_true",
        help="Skip generating the final signal profile industry report.",
    )
    parser.add_argument(
        "--skip-screen-profile-refresh",
        action="store_true",
        help="Skip refreshing external profiles for the Activation and Pullback/Base screens.",
    )
    parser.add_argument(
        "--screen-profile-refresh-days",
        type=int,
        default=1,
        help="Use cached screen profiles newer than this many days.",
    )
    parser.add_argument(
        "--force-screen-profiles",
        action="store_true",
        help="Force external profile refetch for every stock in the screen outputs.",
    )
    args = parser.parse_args()

    for step in build_steps(args):
        code = run_step(step)
        if code != 0:
            return code
    code = ensure_stock_analysis_app()
    if code != 0:
        return code
    print("\ndaily refresh finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
