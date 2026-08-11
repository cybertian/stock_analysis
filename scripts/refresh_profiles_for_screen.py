from __future__ import annotations

import argparse
import glob
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.external_company_profiles import (
    CACHE_PATH,
    DEFAULT_REFRESH_DAYS,
    _is_fresh,
    _session,
    build_profile_row,
    fetch_eastmoney_profile,
    fetch_ths_profile,
    load_cache,
)


def resolve_screen_paths(screens: list[Path], latest_patterns: list[str]) -> list[Path]:
    paths = [Path(screen) for screen in screens]
    for pattern in latest_patterns:
        matches = [Path(match) for match in glob.glob(pattern)]
        if not matches:
            raise FileNotFoundError(f"no screen CSV matched pattern: {pattern}")
        paths.append(max(matches, key=lambda path: path.stat().st_mtime))
    seen: set[Path] = set()
    resolved: list[Path] = []
    for path in paths:
        absolute = path.resolve()
        if absolute in seen:
            continue
        seen.add(absolute)
        resolved.append(path)
    return resolved


def load_screen_targets(screen_paths: list[Path]) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for path in screen_paths:
        screen = pd.read_csv(path, dtype={"code": str})
        if "code" not in screen.columns:
            raise ValueError(f"screen CSV missing code column: {path}")
        frame = screen[["code"]].copy()
        frame["name"] = screen["name"] if "name" in screen.columns else ""
        frame["source_screen"] = str(path)
        frames.append(frame)

    if not frames:
        return pd.DataFrame(columns=["code", "name"])

    targets = pd.concat(frames, ignore_index=True)
    targets["code"] = targets["code"].astype(str).str.strip()
    targets = targets[targets["code"].str.fullmatch(r"\d{1,6}", na=False)].copy()
    targets["code"] = targets["code"].str.zfill(6)
    targets["name"] = targets["name"].fillna("").astype(str).str.strip()
    targets["_missing_name"] = targets["name"].eq("")
    targets = targets.sort_values(["code", "_missing_name", "source_screen"])
    return targets.drop_duplicates("code", keep="first")[["code", "name"]].reset_index(drop=True)


def refresh_screen_profiles(
    targets: pd.DataFrame,
    *,
    refresh_days: int = DEFAULT_REFRESH_DAYS,
    force: bool = False,
    sleep_seconds: float = 0.15,
) -> dict[str, int]:
    cache = load_cache()
    cache_by_code = cache.drop_duplicates("code", keep="last").set_index("code") if not cache.empty else None
    session = _session()
    now = datetime.now()
    rows: list[dict[str, object]] = []
    cached = 0
    refreshed = 0
    stale_cache = 0
    errors: list[str] = []

    for index, target in enumerate(targets.itertuples(index=False), start=1):
        code = str(target.code).zfill(6)
        name = str(target.name)
        cached_row = cache_by_code.loc[code] if cache_by_code is not None and code in cache_by_code.index else None
        if not force and cached_row is not None and _is_fresh(cached_row, refresh_days, now):
            cached += 1
            status = "cached"
            print(f"{index}/{len(targets)} {code} {name}: {status}")
            continue

        source_errors = []
        eastmoney_payload = {}
        ths_payload = {}
        try:
            eastmoney_payload = fetch_eastmoney_profile(code, session)
        except Exception as exc:  # noqa: BLE001
            source_errors.append(f"eastmoney: {exc}")
        try:
            ths_payload = fetch_ths_profile(code, session)
        except Exception as exc:  # noqa: BLE001
            source_errors.append(f"ths: {exc}")

        if eastmoney_payload or ths_payload:
            rows.append(
                build_profile_row(
                    code,
                    name,
                    eastmoney_payload,
                    ths_payload,
                    fetched_at=now,
                )
            )
            refreshed += 1
            status = "partial" if source_errors else "refreshed"
        elif cached_row is not None:
            stale_cache += 1
            status = "stale_cache"
            errors.append(f"{code} {name}: {'; '.join(source_errors)}")
        else:
            status = "error"
            errors.append(f"{code} {name}: {'; '.join(source_errors)}")
        print(f"{index}/{len(targets)} {code} {name}: {status}")
        if status in {"refreshed", "partial"} and sleep_seconds:
            time.sleep(sleep_seconds)

    if rows:
        successful = pd.DataFrame(rows)
        if not cache.empty:
            cache = cache[~cache["code"].isin(successful["code"])]
        updated = pd.concat([cache, successful], ignore_index=True)
        updated = updated.drop_duplicates("code", keep="last").sort_values("code")
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        updated.to_parquet(CACHE_PATH, index=False)

    summary = {
        "targets": int(len(targets)),
        "cached": int(cached),
        "refreshed": int(refreshed),
        "stale_cache": int(stale_cache),
        "errors": int(len(errors)),
    }
    print(
        f"targets={summary['targets']} cached={summary['cached']} "
        f"refreshed={summary['refreshed']} stale_cache={summary['stale_cache']} "
        f"errors={summary['errors']}"
    )
    for error in errors:
        print(error)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Refresh external company profiles for all stocks in a screen CSV."
    )
    parser.add_argument("--screen", action="append", default=[], type=Path)
    parser.add_argument(
        "--latest-screen",
        action="append",
        default=[],
        help="Glob pattern; the newest matching CSV is used. Can be repeated.",
    )
    parser.add_argument("--refresh-days", type=int, default=DEFAULT_REFRESH_DAYS)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.15)
    args = parser.parse_args()

    if not args.screen and not args.latest_screen:
        parser.error("at least one --screen or --latest-screen is required")

    screen_paths = resolve_screen_paths(args.screen, args.latest_screen)
    print("screens=" + ",".join(str(path) for path in screen_paths))
    targets = load_screen_targets(screen_paths)
    refresh_screen_profiles(
        targets,
        refresh_days=args.refresh_days,
        force=args.force,
        sleep_seconds=args.sleep,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
