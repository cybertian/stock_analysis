from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.market_health_report import generate_market_health_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the Lean V1 A-share market health report.")
    parser.add_argument("--output-root", default="outputs/market_health")
    args = parser.parse_args()
    result = generate_market_health_report(Path(args.output_root))
    if result["status"] != "ready":
        print(f"market health report blocked: {result['quality']['failures']}")
        return 2
    print(
        "market health report finished: "
        f"date={result['report_date'].date().isoformat()}, output={result['output_dir']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
