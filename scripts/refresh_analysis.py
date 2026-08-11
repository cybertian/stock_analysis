from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analysis_pipeline import AnalysisConfig, build_analysis_dataset
from src.external_company_profiles import DEFAULT_REFRESH_DAYS, refresh_external_profiles


def refresh_profiles_after_analysis(args: argparse.Namespace) -> tuple[dict[str, object] | None, str]:
    if args.skip_external_profiles:
        return None, "skipped"
    try:
        summary = refresh_external_profiles(
            refresh_days=args.external_profile_refresh_days,
            force=args.force_external_profiles,
            sleep_seconds=args.external_profile_sleep,
            show_progress=False,
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"failed: {exc}"
    if int(summary["error_count"]) > 0:
        return summary, "partial"
    return summary, "ok"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or refresh local analysis factors/signals.")
    parser.add_argument("--store-days", type=int, default=460, help="Number of recent trading days to keep.")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=760,
        help="Number of recent trading days to read for calculations before trimming.",
    )
    parser.add_argument("--full", action="store_true", help="Force a full rebuild instead of incremental refresh.")
    parser.add_argument(
        "--skip-external-profiles",
        action="store_true",
        help="Skip the post-analysis Eastmoney/Tonghuashun company-profile refresh.",
    )
    parser.add_argument(
        "--external-profile-refresh-days",
        type=int,
        default=DEFAULT_REFRESH_DAYS,
        help="Refresh cached external company profiles older than this many days.",
    )
    parser.add_argument(
        "--external-profile-sleep",
        type=float,
        default=0.15,
        help="Delay between newly fetched external profiles.",
    )
    parser.add_argument(
        "--force-external-profiles",
        action="store_true",
        help="Force external profile refetch for every current final signal.",
    )
    parser.add_argument(
        "--strict-external-profiles",
        action="store_true",
        help="Return a non-zero exit code when external profile refresh fails or has errors.",
    )
    args = parser.parse_args()

    summary = build_analysis_dataset(
        AnalysisConfig(store_days=args.store_days, lookback_days=args.lookback_days),
        force_full=args.full,
    )
    latest_date = summary["latest_date"]
    latest_text = latest_date.date().isoformat() if hasattr(latest_date, "date") else str(latest_date)
    print(
        "analysis refresh finished: "
        f"mode={summary['refresh_mode']}, "
        f"latest_date={latest_text}, "
        f"factor_rows={summary['factor_rows']}, "
        f"signal_rows={summary['signal_rows']}, "
        f"latest_rows={summary['latest_signal_rows']}, "
        f"final_signal_count={summary['final_signal_count']}, "
        f"appended_factor_rows={summary['appended_factor_rows']}, "
        f"appended_signal_rows={summary['appended_signal_rows']}"
    )
    profile_summary, profile_status = refresh_profiles_after_analysis(args)
    if profile_summary is None:
        print(f"external profiles refresh: status={profile_status}")
    else:
        print(
            "external profiles refresh: "
            f"status={profile_status}, "
            f"signals={profile_summary['signal_count']}, "
            f"profiles={profile_summary['profile_count']}, "
            f"refreshed={profile_summary['refreshed_count']}, "
            f"cached={profile_summary['cached_count']}, "
            f"errors={profile_summary['error_count']}"
        )
    if args.strict_external_profiles and profile_status in {"partial"}:
        return 1
    if args.strict_external_profiles and profile_status.startswith("failed:"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
