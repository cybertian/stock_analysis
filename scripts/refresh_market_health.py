from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.market_health import MarketHealthConfig, build_market_health_dataset


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the daily A-share market health dataset."
    )
    parser.add_argument("--distribution-window", type=int, default=25)
    parser.add_argument("--distribution-drop", type=float, default=-0.002)
    parser.add_argument("--follow-through-gain", type=float, default=0.015)
    args = parser.parse_args()

    result = build_market_health_dataset(
        MarketHealthConfig(
            distribution_window=args.distribution_window,
            distribution_drop=args.distribution_drop,
            follow_through_gain=args.follow_through_gain,
        )
    )
    summary = result["summary"]
    print(
        "market health refresh finished: "
        f"latest_date={summary['latest_date'].date().isoformat()}, "
        f"score={summary['overall_health_score']:.1f}, "
        f"label={summary['health_label']}, "
        f"state={summary['market_state']}, "
        f"indexes={summary['available_index_count']}/{summary['configured_index_count']}, "
        f"missing={summary['missing_indexes'] or 'none'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
