from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.screen_final_signal_ema_pullback import build_candidates as build_ema_candidates
from scripts.screen_persistent_signal_ma_pullback import (
    DEFAULT_SUPPORT_CEILING_PCT_BY_MA,
    build_candidates as build_persistent_ma_candidates,
)
from scripts.screen_price_utils import fill_latest_change_pct


DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs" / "pullback_base"

TAG_PRIORITY = {
    "ema_pullback": 0,
    "ma_pullback": 1,
    "vcp": 2,
}


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and value == ""


def _date_value(value: Any) -> pd.Timestamp | None:
    if _is_missing(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return pd.Timestamp(parsed)


def _source_frame(frame: pd.DataFrame, tag: str) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=["code", "_setup_tag", "_source_priority"])
    work = frame.copy()
    work["code"] = work["code"].astype(str).str.zfill(6)
    work["_setup_tag"] = tag
    work["_source_priority"] = TAG_PRIORITY[tag]
    if "setup_tier" not in work.columns:
        work["setup_tier"] = "primary"
    if "setup_status" not in work.columns:
        work["setup_status"] = "candidate"
    if "setup_score" not in work.columns:
        score_values = work["signal_score"] if "signal_score" in work.columns else pd.Series(index=work.index, dtype="float64")
        work["setup_score"] = pd.to_numeric(score_values, errors="coerce").fillna(50.0)
    if tag == "ema_pullback":
        work["nearby_ma"] = work.get("nearby_ema")
        work["event_date"] = work.get("pullback_touch_date", work.get("date"))
    elif tag == "ma_pullback":
        work["event_date"] = work.get("pullback_low_date")
        if "nearby_ema" not in work.columns and "nearby_ma" in work.columns:
            work["nearby_ema"] = work["nearby_ma"]
        if "ema_deviation_pct" not in work.columns and "ma_deviation_pct" in work.columns:
            work["ema_deviation_pct"] = work["ma_deviation_pct"]
    elif tag == "vcp":
        work["event_date"] = work.get("signal_date")
    return work


def _latest_signal_snapshot(data_dir: Path) -> pd.DataFrame:
    path = data_dir / "analysis" / "latest_signals.parquet"
    if not path.exists():
        return pd.DataFrame(columns=["code"])
    keep = [
        "code",
        "date",
        "qfq_close",
        "final_signal",
        "signal_source",
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
        "is_base_stock",
    ]
    latest = pd.read_parquet(path, columns=[column for column in keep if column != "change_pct"])
    latest["code"] = latest["code"].astype(str).str.zfill(6)
    latest = latest.rename(
        columns={
            "date": "latest_signal_snapshot_date",
            "final_signal": "current_final_signal",
            "qfq_close": "latest_qfq_close",
            "signal_source": "current_signal_source",
            "signal_score": "current_signal_score",
            "is_base_stock": "current_is_base_stock",
        }
    )
    return latest


def _add_latest_snapshot(candidates: pd.DataFrame, data_dir: Path) -> pd.DataFrame:
    if candidates.empty:
        return candidates
    latest = _latest_signal_snapshot(data_dir)
    if latest.empty:
        candidates["current_final_signal"] = False
        return candidates
    out = candidates.merge(latest, on="code", how="left", suffixes=("", "_current"))
    if "current_final_signal" not in out.columns:
        out["current_final_signal"] = False
    out["current_final_signal"] = out["current_final_signal"].fillna(False).astype(bool)
    if "signal_source" not in out.columns and "current_signal_source" in out.columns:
        out["signal_source"] = out["current_signal_source"]
    if "signal_score" not in out.columns and "current_signal_score" in out.columns:
        out["signal_score"] = out["current_signal_score"]
    return out


def _event_date(row: dict[str, Any]) -> str | None:
    candidates = []
    for column in ["event_date", "pullback_low_date", "pullback_touch_date", "signal_date"]:
        parsed = _date_value(row.get(column))
        if parsed is not None:
            candidates.append(parsed)
    if not candidates:
        return None
    return max(candidates).date().isoformat()


def merge_pullback_base_candidates(
    ema: pd.DataFrame,
    persistent_ma: pd.DataFrame,
    vcp: pd.DataFrame | None = None,
    data_dir: Path = DATA_DIR,
) -> pd.DataFrame:
    frames = [
        _source_frame(ema, "ema_pullback"),
        _source_frame(persistent_ma, "ma_pullback"),
    ]
    if vcp is not None:
        frames.append(_source_frame(vcp, "vcp"))
    combined = pd.concat(frames, ignore_index=True, sort=False)
    if combined.empty:
        return pd.DataFrame()

    combined["_event_sort"] = pd.to_datetime(combined.get("event_date"), errors="coerce")
    combined["_tier_sort"] = combined.get("setup_tier", pd.Series("primary", index=combined.index)).map(
        {"primary": 0, "watch": 1, "deep_repair": 2}
    ).fillna(3)
    combined["_score_sort"] = pd.to_numeric(combined.get("setup_score"), errors="coerce")
    combined = combined.sort_values(
        ["code", "_tier_sort", "_score_sort", "_event_sort", "_source_priority"],
        ascending=[True, True, False, False, True],
        na_position="last",
    )

    rows: list[dict[str, Any]] = []
    all_columns = [column for column in combined.columns if not column.startswith("_")]
    for code, stock in combined.groupby("code", sort=False):
        best = stock.iloc[0]
        row: dict[str, Any] = {
            column: best.get(column)
            for column in all_columns
            if column == "code" or not _is_missing(best.get(column))
        }

        tags = sorted(set(stock["_setup_tag"].dropna().astype(str)), key=lambda item: TAG_PRIORITY.get(item, 99))
        row["setup_tags"] = "|".join(tags)
        row["as_of_date"] = _date_value(row.get("date")).date().isoformat() if _date_value(row.get("date")) else None
        row["setup_event_date"] = _event_date(row)
        row["event_date"] = row["setup_event_date"]
        line = row.get("nearby_ma") or row.get("nearby_ema") or ""
        row["setup_reason"] = f"{row['setup_tags']}:{line}".rstrip(":")
        row["setup_details"] = json.dumps(
            [
                {
                    "setup_type": item.get("_setup_tag"),
                    "event_date": _event_date(item.to_dict()),
                    "tier": item.get("setup_tier"),
                    "status": item.get("setup_status"),
                    "score": None if _is_missing(item.get("setup_score")) else float(item.get("setup_score")),
                }
                for _, item in stock.iterrows()
            ],
            ensure_ascii=False,
        )
        rows.append(row)

    out = pd.DataFrame(rows)
    out = _add_latest_snapshot(out, data_dir)
    out["_event_sort"] = pd.to_datetime(out["event_date"], errors="coerce")
    out["_tier_sort"] = out["setup_tier"].map({"primary": 0, "watch": 1, "deep_repair": 2}).fillna(3)
    sort_columns = [
        column
        for column in ["_tier_sort", "setup_score", "_event_sort", "rps_30", "signal_days_120"]
        if column in out.columns
    ]
    out = out.sort_values(
        sort_columns,
        ascending=[column == "_tier_sort" for column in sort_columns],
        na_position="last",
    ).drop(columns=["_event_sort", "_tier_sort"])
    out = out.reset_index(drop=True)
    out.insert(0, "setup_rank", range(1, len(out) + 1))
    return out


def build_vcp_candidates(
    date: str | None = "latest",
    include_vcp: bool = True,
    data_dir: Path = DATA_DIR,
    status: dict[str, Any] | None = None,
) -> pd.DataFrame:
    status = status if status is not None else {}
    status.update({"source": "vcp", "status": "disabled", "error": None, "count": 0})
    if not include_vcp:
        return pd.DataFrame()
    if data_dir.resolve() != DATA_DIR.resolve():
        status["error"] = "unsupported_data_dir"
        return pd.DataFrame()

    from scripts.screen_final_signal_enhanced_vcp import STOCK_PATTERN_UTILS, VcpParams, parse_window, scan_window

    stock_pattern_available = STOCK_PATTERN_UTILS.exists()

    params = VcpParams()
    start, end, _ = parse_window(None, date)
    try:
        diagnostics = scan_window(
            start,
            end,
            params,
            bars_left=6,
            bars_right=6,
            eligibility_lookback_days=60,
            min_recent_final_signal_days=20,
        )
    except FileNotFoundError as exc:
        status.update({"status": "dependency_missing", "error": str(exc)})
        return pd.DataFrame()
    except Exception as exc:
        status.update({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
        return pd.DataFrame()
    if diagnostics.empty:
        status.update(
            {
                "status": "ok" if stock_pattern_available else "degraded",
                "error": None if stock_pattern_available else f"stock_pattern_dependency_missing: {STOCK_PATTERN_UTILS}",
                "count": 0,
                "active_engines": ["user_vcp"] + (["stock_pattern_vcpu"] if stock_pattern_available else []),
                "disabled_engines": [] if stock_pattern_available else ["stock_pattern_vcpu"],
            }
        )
        return diagnostics
    candidates = diagnostics[diagnostics["combined_vcp"]].copy()
    status.update(
        {
            "status": "ok" if stock_pattern_available else "degraded",
            "error": None if stock_pattern_available else f"stock_pattern_dependency_missing: {STOCK_PATTERN_UTILS}",
            "count": int(len(candidates)),
            "active_engines": ["user_vcp"] + (["stock_pattern_vcpu"] if stock_pattern_available else []),
            "disabled_engines": [] if stock_pattern_available else ["stock_pattern_vcpu"],
        }
    )
    return candidates


def build_candidates(
    data_dir: Path = DATA_DIR,
    date: str | None = "latest",
    include_vcp: bool = True,
    recent_ema_days: int = 20,
    recent_rps_threshold: float = 98.0,
    ema_distance_pct: float = 3.0,
    recent_pullback_days: int = 5,
    ma_distance_pct: float = 3.0,
    latest_support_floor_pct: float = 3.0,
    support_ceiling_pct_by_ma: dict[int, float] | None = None,
) -> tuple[pd.Timestamp | None, pd.Timestamp | None, pd.DataFrame]:
    latest_date, ema_start, ema = build_ema_candidates(
        data_dir=data_dir,
        as_of_date=date,
        recent_days=recent_ema_days,
        recent_rps_threshold=recent_rps_threshold,
        ema_distance_pct=ema_distance_pct,
    )
    ma_latest, ma_start, persistent = build_persistent_ma_candidates(
        data_dir=data_dir,
        as_of_date=date,
        recent_pullback_days=recent_pullback_days,
        ma_distance_pct=ma_distance_pct,
        latest_support_floor_pct=latest_support_floor_pct,
        support_ceiling_pct_by_ma=support_ceiling_pct_by_ma or DEFAULT_SUPPORT_CEILING_PCT_BY_MA,
    )
    shared_dates = [pd.Timestamp(item) for item in [latest_date, ma_latest] if item is not None]
    vcp_date = max(shared_dates).date().isoformat() if shared_dates else date
    vcp_status: dict[str, Any] = {}
    vcp = build_vcp_candidates(
        date=vcp_date,
        include_vcp=include_vcp,
        data_dir=data_dir,
        status=vcp_status,
    )
    candidates = merge_pullback_base_candidates(ema, persistent, vcp, data_dir=data_dir)

    dates = [pd.Timestamp(item) for item in [latest_date, ma_latest] if item is not None]
    starts = [pd.Timestamp(item) for item in [ema_start, ma_start] if item is not None]
    resolved_latest_date = max(dates) if dates else None
    if not candidates.empty:
        factor_path = data_dir / "analysis" / "stock_daily_factors.parquet"
        if factor_path.exists():
            factors = pd.read_parquet(factor_path, columns=["code", "date", "qfq_close"])
            if resolved_latest_date is None and not factors.empty:
                resolved_latest_date = pd.to_datetime(factors["date"], errors="coerce").max()
            if resolved_latest_date is not None:
                candidates = fill_latest_change_pct(candidates, factors, resolved_latest_date)
                trading_dates = sorted(pd.to_datetime(factors["date"], errors="coerce").dropna().dt.normalize().unique())
                trading_index = {pd.Timestamp(value): index for index, value in enumerate(trading_dates)}
                latest_index = trading_index.get(pd.Timestamp(resolved_latest_date).normalize())
                candidates["setup_age_days"] = pd.to_datetime(
                    candidates["setup_event_date"], errors="coerce"
                ).map(
                    lambda value: latest_index - trading_index.get(pd.Timestamp(value).normalize(), latest_index)
                    if latest_index is not None and pd.notna(value)
                    else pd.NA
                )
    source_counts = {
        "ema_pullback": int(len(ema)),
        "ma_pullback": int(len(persistent)),
        "vcp": int(len(vcp)),
    }
    source_status = {
        "ema_pullback": {"status": "ok", "count": int(len(ema))},
        "ma_pullback": {"status": "ok", "count": int(len(persistent))},
        "vcp": vcp_status,
    }
    candidates.attrs["screen_metadata"] = {
        "screen": "pullback_base",
        "screen_version": 2,
        "status": "ok" if vcp_status.get("status") in {"ok", "disabled"} else "degraded",
        "as_of_date": resolved_latest_date.date().isoformat() if resolved_latest_date is not None else None,
        "active_sources": [key for key, value in source_status.items() if value.get("status") in {"ok", "degraded"}],
        "disabled_sources": [key for key, value in source_status.items() if value.get("status") not in {"ok", "degraded"}],
        "source_counts": source_counts,
        "source_status": source_status,
    }
    return (
        resolved_latest_date,
        min(starts) if starts else None,
        candidates,
    )


def output_columns(candidates: pd.DataFrame) -> list[str]:
    preferred = [
        "setup_rank",
        "code",
        "market",
        "name",
        "date",
        "as_of_date",
        "setup_event_date",
        "event_date",
        "setup_age_days",
        "setup_tier",
        "setup_status",
        "setup_score",
        "setup_tags",
        "setup_reason",
        "setup_details",
        "qfq_close",
        "change_pct",
        "nearby_ema",
        "nearby_ema_value",
        "ema_deviation_pct",
        "ema21_slope10_pct",
        "ema_reclaim_confirmed",
        "nearby_ma",
        "ma_value_on_pullback",
        "ma_deviation_pct",
        "pullback_low_date",
        "pullback_low",
        "latest_support_deviation_pct",
        "latest_support_ceiling_pct",
        "target_ma_slope20_pct",
        "latest_close_position_pct",
        "volume_ratio20",
        "bounce_confirmed",
        "close_above_ma200",
        "bullish_ma_stack",
        "current_short_rps_max",
        "close_to_250d_high_pct",
        "high20_pullback_pct",
        "latest_signal_date",
        "signal_date",
        "recent_final_signal_days",
        "recent_final_signal_days_30",
        "signal_days_250",
        "signal_days_120",
        "signal_days_60",
        "matched_signal_window",
        "combined_source",
        "vcp_start_date",
        "vcp_bottom_date",
        "drawdown_pct",
        "in_range_ratio_pct",
        "close_position_pct",
        "rps_20",
        "rps_30",
        "rps_50",
        "rps_120",
        "rps_250",
        "turnover_rate",
        "amount",
        "volume",
        "current_final_signal",
        "current_is_base_stock",
        "signal_source",
        "signal_score",
        "qsxg_final",
        "mrgc_watch_final",
    ]
    return [column for column in preferred if column in candidates.columns]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the merged Pullback/Base screen from EMA, persistent MA, and VCP setups."
    )
    parser.add_argument("--date", default="latest", help="As-of date for every setup source, or latest.")
    parser.add_argument("--skip-vcp", action="store_true")
    parser.add_argument("--recent-ema-days", type=int, default=20)
    parser.add_argument("--recent-rps-threshold", type=float, default=98.0)
    parser.add_argument("--ema-distance-pct", type=float, default=3.0)
    parser.add_argument("--recent-pullback-days", type=int, default=5)
    parser.add_argument("--ma-distance-pct", type=float, default=3.0)
    parser.add_argument("--latest-support-floor-pct", type=float, default=3.0)
    parser.add_argument("--ma50-support-ceiling-pct", type=float, default=5.0)
    parser.add_argument("--ma120-support-ceiling-pct", type=float, default=7.0)
    parser.add_argument("--ma200-support-ceiling-pct", type=float, default=10.0)
    parser.add_argument("--show", type=int, default=30)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()

    latest_date, recent_start, candidates = build_candidates(
        date=args.date,
        include_vcp=not args.skip_vcp,
        recent_ema_days=args.recent_ema_days,
        recent_rps_threshold=args.recent_rps_threshold,
        ema_distance_pct=args.ema_distance_pct,
        recent_pullback_days=args.recent_pullback_days,
        ma_distance_pct=args.ma_distance_pct,
        latest_support_floor_pct=args.latest_support_floor_pct,
        support_ceiling_pct_by_ma={
            50: args.ma50_support_ceiling_pct,
            120: args.ma120_support_ceiling_pct,
            200: args.ma200_support_ceiling_pct,
        },
    )
    label = latest_date.date().isoformat() if latest_date is not None else "no-data"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    screen_metadata = candidates.attrs.get("screen_metadata", {})
    output_path = args.output_dir / f"{label}_pullback_base_candidates.csv"
    output = candidates[output_columns(candidates)].copy()
    output.to_csv(output_path, index=False, encoding="utf-8-sig")
    screen_metadata["tier_counts"] = output["setup_tier"].value_counts().to_dict() if "setup_tier" in output.columns else {}
    metadata_path = args.output_dir / f"{label}_pullback_base_metadata.json"
    metadata_path.write_text(json.dumps(screen_metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    tag_counts = (
        output["setup_tags"].astype(str).str.get_dummies(sep="|").sum().to_dict()
        if "setup_tags" in output.columns and not output.empty
        else {}
    )
    recent_start_text = recent_start.date().isoformat() if recent_start is not None else "n/a"
    print(
        f"latest_date={label} recent_start={recent_start_text} candidates={len(output)} "
        f"tags={tag_counts}"
    )
    if not output.empty and args.show > 0:
        preview_columns = [
            "setup_rank",
            "code",
            "name",
            "setup_tags",
            "event_date",
            "nearby_ema",
            "ema_deviation_pct",
            "rps_30",
        ]
        preview_columns = [column for column in preview_columns if column in output.columns]
        print(output[preview_columns].head(args.show).to_string(index=False))
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
