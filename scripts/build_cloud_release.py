from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / ".cloud_build" / "stock_app_cloud_latest"

OUTPUT_DIRS = [
    "activation",
    "pullback_base",
    "enhanced_vcp",
    "cold_start_rps",
    "gap_up_rps",
    "ema_pullback",
    "persistent_signal_ma_pullback",
    "market_decision",
    "market_health",
    "final_signal_profile_industry_report",
]


def _normalize_code_series(series: pd.Series) -> pd.Series:
    return series.astype(str).str.extract(r"(\d{6})", expand=False).fillna(series.astype(str)).str.zfill(6)


def _filter_frame(
    frame: pd.DataFrame,
    codes: set[str],
    cutoff: pd.Timestamp | None = None,
    filter_date: bool = False,
) -> pd.DataFrame:
    out = frame.copy()
    if "code" in out.columns:
        out["code"] = _normalize_code_series(out["code"])
        out = out[out["code"].isin(codes)].copy()
    if filter_date and cutoff is not None and "date" in out.columns:
        out = out[pd.to_datetime(out["date"], errors="coerce") >= cutoff].copy()
    return out


def _write_frame(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".parquet":
        frame.to_parquet(path, index=False)
    elif path.suffix.lower() == ".csv":
        frame.to_csv(path, index=False, encoding="utf-8-sig")
    else:
        raise ValueError(f"unsupported tabular output: {path}")


def _copy_filtered_table(
    source: Path,
    target: Path,
    codes: set[str],
    cutoff: pd.Timestamp | None = None,
    filter_date: bool = False,
) -> dict[str, Any]:
    suffix = source.suffix.lower()
    if suffix == ".parquet":
        frame = pd.read_parquet(source)
    elif suffix == ".csv":
        frame = pd.read_csv(source, dtype={"code": str})
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return {"path": str(target), "rows": None, "bytes": target.stat().st_size}

    filtered = _filter_frame(frame, codes, cutoff=cutoff, filter_date=filter_date)
    _write_frame(filtered, target)
    return {"path": str(target), "rows": int(len(filtered)), "bytes": target.stat().st_size}


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _table_files(path: Path) -> list[Path]:
    if not path.exists():
        return []
    return sorted(
        item
        for item in path.iterdir()
        if item.is_file() and item.suffix.lower() in {".parquet", ".csv"}
    )


def _copy_analysis(data_dir: Path, out_data_dir: Path, codes: set[str], cutoff: pd.Timestamp) -> list[dict[str, Any]]:
    source_dir = data_dir / "analysis"
    target_dir = out_data_dir / "analysis"
    results = []
    for source in _table_files(source_dir):
        filter_date = source.name.startswith("stock_daily_")
        results.append(
            _copy_filtered_table(
                source,
                target_dir / source.name,
                codes,
                cutoff=cutoff,
                filter_date=filter_date,
            )
        )
    return results


def _copy_metadata(data_dir: Path, out_data_dir: Path, codes: set[str]) -> list[dict[str, Any]]:
    source_dir = data_dir / "metadata"
    target_dir = out_data_dir / "metadata"
    results = []
    for source in _table_files(source_dir):
        results.append(_copy_filtered_table(source, target_dir / source.name, codes))
    return results


def _copy_company_analysis(data_dir: Path, out_data_dir: Path, codes: set[str]) -> list[dict[str, Any]]:
    source_dir = data_dir / "company_analysis"
    target_dir = out_data_dir / "company_analysis"
    results = []
    for source in _table_files(source_dir):
        results.append(_copy_filtered_table(source, target_dir / source.name, codes))
    return results


def _copy_market_table(
    source: Path,
    target: Path,
    cutoff: pd.Timestamp | None = None,
    filter_date: bool = False,
) -> dict[str, Any]:
    suffix = source.suffix.lower()
    if suffix == ".parquet":
        frame = pd.read_parquet(source)
    elif suffix == ".csv":
        frame = pd.read_csv(source)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return {"path": str(target), "rows": None, "bytes": target.stat().st_size}

    out = frame.copy()
    if filter_date and cutoff is not None and "date" in out.columns:
        out = out[pd.to_datetime(out["date"], errors="coerce") >= cutoff].copy()
    _write_frame(out, target)
    return {"path": str(target), "rows": int(len(out)), "bytes": target.stat().st_size}


def _copy_market(data_dir: Path, out_data_dir: Path, cutoff: pd.Timestamp) -> list[dict[str, Any]]:
    source_dir = data_dir / "market"
    target_dir = out_data_dir / "market"
    results = []
    if not source_dir.exists():
        return results

    date_filtered_names = {
        "index_health_daily.parquet",
        "market_events.parquet",
        "market_health_daily.parquet",
    }
    for source in _table_files(source_dir):
        results.append(
            _copy_market_table(
                source,
                target_dir / source.name,
                cutoff=cutoff,
                filter_date=source.name in date_filtered_names,
            )
        )

    index_daily_dir = source_dir / "index_daily"
    if index_daily_dir.exists():
        for source in _table_files(index_daily_dir):
            results.append(
                _copy_market_table(
                    source,
                    target_dir / "index_daily" / source.name,
                    cutoff=cutoff,
                    filter_date=True,
                )
            )
    return results


def _copy_daily_qfq(data_dir: Path, out_data_dir: Path, codes: set[str], cutoff: pd.Timestamp) -> dict[str, Any]:
    source_dir = data_dir / "daily_qfq"
    target_dir = out_data_dir / "daily_qfq"
    target_dir.mkdir(parents=True, exist_ok=True)
    missing = []
    rows = 0
    files = 0
    for code in sorted(codes):
        source = source_dir / f"{code}.parquet"
        if not source.exists():
            missing.append(code)
            continue
        frame = pd.read_parquet(source)
        filtered = frame[pd.to_datetime(frame["date"], errors="coerce") >= cutoff].copy()
        _write_frame(filtered, target_dir / source.name)
        rows += int(len(filtered))
        files += 1
    return {
        "files": files,
        "missing": missing,
        "rows": rows,
        "bytes": _dir_size(target_dir),
    }


def _copy_outputs(outputs_dir: Path, out_outputs_dir: Path, codes: set[str]) -> list[dict[str, Any]]:
    results = []
    for name in OUTPUT_DIRS:
        source_dir = outputs_dir / name
        target_dir = out_outputs_dir / name
        if not source_dir.exists():
            continue
        for source in sorted(item for item in source_dir.rglob("*") if item.is_file()):
            rel = source.relative_to(source_dir)
            target = target_dir / rel
            if source.suffix.lower() in {".parquet", ".csv"}:
                results.append(_copy_filtered_table(source, target, codes))
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                results.append({"path": str(target), "rows": None, "bytes": target.stat().st_size})
    return results


def _release_codes(latest_signals_path: Path, universe: str) -> tuple[pd.DataFrame, set[str], pd.Timestamp]:
    latest = pd.read_parquet(latest_signals_path)
    latest["code"] = _normalize_code_series(latest["code"])
    latest["date"] = pd.to_datetime(latest["date"], errors="coerce")
    latest_date = latest["date"].max()
    if pd.isna(latest_date):
        raise ValueError(f"could not determine latest date from {latest_signals_path}")

    if universe == "all":
        codes = set(latest["code"].dropna().astype(str))
    elif universe in {"is_base_stock", "is_base"} and "is_base_stock" in latest.columns:
        mask = latest["is_base_stock"].fillna(False).astype(bool)
        codes = set(latest.loc[mask, "code"].dropna().astype(str))
    elif universe in {"is_base_stock", "is_base"} and "is_base" in latest.columns:
        mask = latest["is_base"].fillna(False).astype(bool)
        codes = set(latest.loc[mask, "code"].dropna().astype(str))
    else:
        raise ValueError("supported universes: all, is_base_stock")
    if not codes:
        raise ValueError(f"{universe} stock universe is empty")
    return latest, codes, latest_date


def build_release(args: argparse.Namespace) -> dict[str, Any]:
    data_dir = (ROOT / args.data_dir).resolve()
    outputs_dir = (ROOT / args.outputs_dir).resolve()
    out_dir = (ROOT / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out).resolve()
    out_data_dir = out_dir / "data"
    out_outputs_dir = out_dir / "outputs"

    latest, codes, latest_date = _release_codes(data_dir / "analysis" / "latest_signals.parquet", args.universe)
    cutoff = latest_date - pd.DateOffset(years=args.years)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_data_dir.mkdir(parents=True, exist_ok=True)
    out_outputs_dir.mkdir(parents=True, exist_ok=True)

    daily = _copy_daily_qfq(data_dir, out_data_dir, codes, cutoff)
    analysis = _copy_analysis(data_dir, out_data_dir, codes, cutoff)
    metadata = _copy_metadata(data_dir, out_data_dir, codes)
    company = _copy_company_analysis(data_dir, out_data_dir, codes)
    market = _copy_market(data_dir, out_data_dir, cutoff)
    outputs = _copy_outputs(outputs_dir, out_outputs_dir, codes)

    manifest = {
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source_root": str(ROOT),
        "latest_date": latest_date.date().isoformat(),
        "cutoff_date": cutoff.date().isoformat(),
        "universe": args.universe,
        "years": args.years,
        "stock_count": len(codes),
        "latest_signals_rows": int(len(latest)),
        "daily_qfq": daily,
        "analysis_files": analysis,
        "metadata_files": metadata,
        "company_analysis_files": company,
        "market_files": market,
        "output_files": outputs,
        "data_size_bytes": _dir_size(out_data_dir),
        "outputs_size_bytes": _dir_size(out_outputs_dir),
        "total_size_bytes": _dir_size(out_dir),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a cropped cloud release for the stock analysis app.")
    parser.add_argument("--universe", default="is_base_stock", help="Stock universe: is_base_stock or all.")
    parser.add_argument("--years", type=int, default=3, help="Number of recent years to keep in daily/stock_daily data.")
    parser.add_argument("--data-dir", default="data", help="Source full local data directory.")
    parser.add_argument("--outputs-dir", default="outputs", help="Source full local outputs directory.")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output release directory.")
    args = parser.parse_args()

    manifest = build_release(args)
    print(
        "cloud release built: "
        f"stocks={manifest['stock_count']} "
        f"latest={manifest['latest_date']} "
        f"cutoff={manifest['cutoff_date']} "
        f"size_mb={manifest['total_size_bytes'] / 1024 / 1024:.2f} "
        f"path={args.out}"
    )
    if manifest["daily_qfq"]["missing"]:
        print(f"missing daily_qfq files: {len(manifest['daily_qfq']['missing'])}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
