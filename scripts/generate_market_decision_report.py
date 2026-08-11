from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "market_decision"


def run(command: list[str]) -> None:
    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the A-share market decision report.")
    parser.add_argument("--artifact-url", help="Optional URL to the online report application.")
    args = parser.parse_args()

    run([sys.executable, "scripts/build_market_decision_report_data.py"])
    snapshots = sorted(OUTPUT_DIR.glob("????-??-??_snapshot.json"))
    if not snapshots:
        raise SystemExit("No market decision snapshot was generated.")
    snapshot = snapshots[-1]
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    report_date = data["latest_date"]
    output_dir = OUTPUT_DIR / f"{report_date}_report"
    command = [
        sys.executable,
        "scripts/export_market_decision_pdf.py",
        "--snapshot",
        str(snapshot),
        "--output-dir",
        str(output_dir),
    ]
    if args.artifact_url:
        command.extend(["--artifact-url", args.artifact_url])
    run(command)


if __name__ == "__main__":
    main()
