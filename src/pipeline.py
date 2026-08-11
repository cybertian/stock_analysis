from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from .day_reader import latest_day_file_date, read_day_file, read_day_file_from
from .gbbq_reader import read_gbbq, xdxr_events_for_code
from .qfq import apply_qfq, event_signature
from .tdx_paths import (
    DEFAULT_START_DATE,
    DEFAULT_TDX_DIR,
    METADATA_DIR,
    ensure_data_dirs,
    gbbq_path,
    stock_parquet_path,
)
from .universe import scan_stock_files, universe_frame


DAILY_QFQ_STATE_PATH = METADATA_DIR / "daily_qfq_state.parquet"


def _empty_state() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "code",
            "market",
            "last_date",
            "rows",
            "qfq_event_hash",
            "parquet_path",
            "updated_at",
        ]
    )


def build_daily_qfq_state(stocks: list[object] | None = None) -> pd.DataFrame:
    rows = []
    stock_items = stocks if stocks is not None else scan_stock_files(DEFAULT_TDX_DIR)
    for stock in stock_items:
        path = stock_parquet_path(stock.code)
        if not path.exists():
            continue
        try:
            df = pd.read_parquet(path, columns=["date", "qfq_event_hash"])
        except Exception:  # noqa: BLE001
            try:
                df = pd.read_parquet(path, columns=["date"])
            except Exception:  # noqa: BLE001
                continue
            df["qfq_event_hash"] = ""
        if df.empty:
            continue
        event_hash = (
            str(df["qfq_event_hash"].dropna().iloc[-1])
            if "qfq_event_hash" in df.columns and df["qfq_event_hash"].notna().any()
            else ""
        )
        rows.append(
            {
                "code": stock.code,
                "market": stock.market,
                "last_date": pd.to_datetime(df["date"]).max(),
                "rows": len(df),
                "qfq_event_hash": event_hash,
                "parquet_path": str(path),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    state = pd.DataFrame(rows) if rows else _empty_state()
    state.to_parquet(DAILY_QFQ_STATE_PATH, index=False)
    return state


def load_daily_qfq_state(stocks: list[object]) -> pd.DataFrame:
    if DAILY_QFQ_STATE_PATH.exists():
        try:
            state = pd.read_parquet(DAILY_QFQ_STATE_PATH)
            if {"code", "last_date", "qfq_event_hash", "rows"}.issubset(state.columns):
                state["last_date"] = pd.to_datetime(state["last_date"], errors="coerce")
                return state
        except Exception:  # noqa: BLE001
            pass
    return build_daily_qfq_state(stocks)


def _result_to_state_row(result: dict[str, object]) -> dict[str, object]:
    return {
        "code": result.get("code"),
        "market": result.get("market"),
        "last_date": result.get("last_date"),
        "rows": result.get("rows"),
        "qfq_event_hash": result.get("qfq_event_hash", ""),
        "parquet_path": str(stock_parquet_path(str(result.get("code")))),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def update_daily_qfq_state(state: pd.DataFrame, results: list[dict[str, object]]) -> pd.DataFrame:
    if state.empty:
        state = _empty_state()
    state = state.copy()
    if "code" in state.columns:
        state = state[~state["code"].isin([result.get("code") for result in results])]
    new_rows = [_result_to_state_row(result) for result in results if result.get("status") == "ok"]
    if new_rows:
        state = pd.concat([state, pd.DataFrame(new_rows)], ignore_index=True)
    state["last_date"] = pd.to_datetime(state["last_date"], errors="coerce")
    state = state.sort_values(["market", "code"]).reset_index(drop=True)
    state.to_parquet(DAILY_QFQ_STATE_PATH, index=False)
    return state


def relevant_events(events: pd.DataFrame, start_date: str, end_date: pd.Timestamp | str | None = None) -> pd.DataFrame:
    if events.empty:
        return events.copy()
    start_ts = pd.to_datetime(start_date)
    event_dates = pd.to_datetime(events["date"])
    mask = event_dates > start_ts
    if end_date is not None:
        mask &= event_dates <= pd.to_datetime(end_date)
    return events[mask].copy().reset_index(drop=True)


def build_metadata(tdxdir: Path | str = DEFAULT_TDX_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    ensure_data_dirs()
    universe = universe_frame(tdxdir)
    gbbq_file = gbbq_path(tdxdir)
    gbbq = read_gbbq(gbbq_file)
    universe.to_parquet(METADATA_DIR / "stock_universe.parquet", index=False)
    gbbq.to_parquet(METADATA_DIR / "gbbq_events.parquet", index=False)
    return universe, gbbq


def load_gbbq_cached(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    gbbq_file = gbbq_path(tdxdir)
    cache_path = METADATA_DIR / "gbbq_events.parquet"
    if cache_path.exists() and cache_path.stat().st_mtime >= gbbq_file.stat().st_mtime:
        try:
            return pd.read_parquet(cache_path)
        except Exception:  # noqa: BLE001
            pass
    gbbq = read_gbbq(gbbq_file)
    gbbq.to_parquet(cache_path, index=False)
    return gbbq


def build_stock(
    code: str,
    market: str,
    day_file: Path | str,
    gbbq: pd.DataFrame,
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    start_date: str = DEFAULT_START_DATE,
) -> pd.DataFrame:
    gbbq_file = gbbq_path(tdxdir)
    gbbq_mtime = datetime.fromtimestamp(gbbq_file.stat().st_mtime).isoformat(timespec="seconds")
    raw = read_day_file(day_file, start_date=start_date)
    raw_latest = pd.to_datetime(raw["date"]).max() if not raw.empty else None
    events = relevant_events(xdxr_events_for_code(gbbq, code), start_date, raw_latest)
    adjusted = apply_qfq(raw, events)
    adjusted.insert(0, "market", market)
    adjusted.insert(0, "code", code)
    adjusted["adj_event_count"] = len(events)
    adjusted["qfq_event_hash"] = event_signature(events)
    adjusted["gbbq_mtime"] = gbbq_mtime
    adjusted["source"] = "tdx_day+gbbq"
    adjusted["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return adjusted


def refresh_stock_incremental(
    code: str,
    market: str,
    day_file: Path | str,
    gbbq: pd.DataFrame,
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    start_date: str = DEFAULT_START_DATE,
    force_full: bool = False,
    state_row: pd.Series | None = None,
) -> dict[str, object]:
    output_path = stock_parquet_path(code)
    day_latest = latest_day_file_date(day_file)
    events = relevant_events(xdxr_events_for_code(gbbq, code), start_date, day_latest)
    current_hash = event_signature(events)

    if force_full or not output_path.exists():
        df = build_stock(code, market, day_file, gbbq, tdxdir=tdxdir, start_date=start_date)
        df.to_parquet(output_path, index=False)
        last_date = pd.to_datetime(df["date"]).max() if not df.empty else pd.NaT
        return {
            "code": code,
            "market": market,
            "rows": len(df),
            "new_rows": len(df),
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "full_rebuild",
            "status": "ok",
        }

    if state_row is not None and not pd.isna(state_row.get("last_date")):
        state_last_date = pd.to_datetime(state_row.get("last_date"))
        state_hash = str(state_row.get("qfq_event_hash", ""))
        state_rows = int(state_row.get("rows", 0))
        if state_hash == current_hash and day_latest is not None and day_latest < state_last_date:
            return {
                "code": code,
                "market": market,
                "rows": state_rows,
                "new_rows": 0,
                "last_date": state_last_date,
                "qfq_event_hash": current_hash,
                "action": "no_change_fast",
                "status": "ok",
            }

    existing = pd.read_parquet(output_path)
    if existing.empty or "qfq_event_hash" not in existing.columns:
        df = build_stock(code, market, day_file, gbbq, tdxdir=tdxdir, start_date=start_date)
        df.to_parquet(output_path, index=False)
        last_date = pd.to_datetime(df["date"]).max() if not df.empty else pd.NaT
        return {
            "code": code,
            "market": market,
            "rows": len(df),
            "new_rows": len(df),
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "full_rebuild_missing_hash",
            "status": "ok",
        }

    previous_hash = str(existing["qfq_event_hash"].dropna().iloc[-1]) if existing["qfq_event_hash"].notna().any() else ""
    if previous_hash != current_hash:
        df = build_stock(code, market, day_file, gbbq, tdxdir=tdxdir, start_date=start_date)
        df.to_parquet(output_path, index=False)
        last_date = pd.to_datetime(df["date"]).max() if not df.empty else pd.NaT
        return {
            "code": code,
            "market": market,
            "rows": len(df),
            "new_rows": len(df),
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "full_rebuild_gbbq_changed",
            "status": "ok",
        }

    last_date = pd.to_datetime(existing["date"]).max()
    if day_latest is not None and day_latest < last_date:
        return {
            "code": code,
            "market": market,
            "rows": len(existing),
            "new_rows": 0,
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "no_change",
            "status": "ok",
        }

    new_raw = read_day_file_from(day_file, last_date)
    if new_raw.empty:
        return {
            "code": code,
            "market": market,
            "rows": len(existing),
            "new_rows": 0,
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "no_change",
            "status": "ok",
        }

    gbbq_file = gbbq_path(tdxdir)
    gbbq_mtime = datetime.fromtimestamp(gbbq_file.stat().st_mtime).isoformat(timespec="seconds")
    appended = apply_qfq(new_raw, events)
    appended.insert(0, "market", market)
    appended.insert(0, "code", code)
    appended["adj_event_count"] = len(events)
    appended["qfq_event_hash"] = current_hash
    appended["gbbq_mtime"] = gbbq_mtime
    appended["source"] = "tdx_day+gbbq"
    appended["updated_at"] = datetime.now().isoformat(timespec="seconds")

    existing_last = existing[pd.to_datetime(existing["date"]) == last_date]
    appended_last = appended[pd.to_datetime(appended["date"]) == last_date]
    compare_columns = [
        "raw_open",
        "raw_high",
        "raw_low",
        "raw_close",
        "amount",
        "volume",
        "qfq_open",
        "qfq_high",
        "qfq_low",
        "qfq_close",
    ]
    last_row_changed = (
        appended_last.empty
        or existing_last.empty
        or not existing_last[compare_columns].reset_index(drop=True).equals(
            appended_last[compare_columns].reset_index(drop=True)
        )
    )
    rows_after_last = int((pd.to_datetime(appended["date"]) > last_date).sum())
    if not last_row_changed and rows_after_last == 0:
        return {
            "code": code,
            "market": market,
            "rows": len(existing),
            "new_rows": 0,
            "updated_rows": 0,
            "last_date": last_date,
            "qfq_event_hash": current_hash,
            "action": "no_change",
            "status": "ok",
        }

    combined = pd.concat([existing, appended], ignore_index=True)
    combined = combined.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    combined.to_parquet(output_path, index=False)
    updated_rows = int(last_row_changed and not appended_last.empty)
    action = "append_replace_last" if rows_after_last and updated_rows else "append" if rows_after_last else "replace_last"
    return {
        "code": code,
        "market": market,
        "rows": len(combined),
        "new_rows": rows_after_last,
        "updated_rows": updated_rows,
        "last_date": pd.to_datetime(combined["date"]).max(),
        "qfq_event_hash": current_hash,
        "action": action,
        "status": "ok",
    }


def build_all(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    start_date: str = DEFAULT_START_DATE,
    limit: int | None = None,
    only_code: str | None = None,
) -> pd.DataFrame:
    ensure_data_dirs()
    universe, gbbq = build_metadata(tdxdir)
    stocks = scan_stock_files(tdxdir)
    if only_code:
        stocks = [stock for stock in stocks if stock.code == only_code]
    if limit is not None:
        stocks = stocks[:limit]

    results = []
    for index, stock in enumerate(stocks, start=1):
        try:
            df = build_stock(
                code=stock.code,
                market=stock.market,
                day_file=stock.day_file,
                gbbq=gbbq,
                tdxdir=tdxdir,
                start_date=start_date,
            )
            df.to_parquet(stock_parquet_path(stock.code), index=False)
            results.append({"code": stock.code, "market": stock.market, "rows": len(df), "status": "ok"})
        except Exception as exc:  # noqa: BLE001
            results.append({"code": stock.code, "market": stock.market, "rows": 0, "status": "error", "error": str(exc)})
        if index % 200 == 0:
            print(f"processed {index}/{len(stocks)}")

    summary = pd.DataFrame(results)
    summary.to_parquet(METADATA_DIR / "build_summary.parquet", index=False)
    return summary


def refresh_all_incremental(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    start_date: str = DEFAULT_START_DATE,
    limit: int | None = None,
    only_code: str | None = None,
    force_full: bool = False,
) -> pd.DataFrame:
    ensure_data_dirs()
    universe = universe_frame(tdxdir)
    universe.to_parquet(METADATA_DIR / "stock_universe.parquet", index=False)
    gbbq = load_gbbq_cached(tdxdir)
    stocks = scan_stock_files(tdxdir)
    if only_code:
        stocks = [stock for stock in stocks if stock.code == only_code]
    if limit is not None:
        stocks = stocks[:limit]

    state = load_daily_qfq_state(stocks)
    state_by_code = state.drop_duplicates("code", keep="last").set_index("code") if not state.empty else pd.DataFrame()
    results = []
    for index, stock in enumerate(stocks, start=1):
        try:
            state_row = state_by_code.loc[stock.code] if not state_by_code.empty and stock.code in state_by_code.index else None
            results.append(
                refresh_stock_incremental(
                    code=stock.code,
                    market=stock.market,
                    day_file=stock.day_file,
                    gbbq=gbbq,
                    tdxdir=tdxdir,
                    start_date=start_date,
                    force_full=force_full,
                    state_row=state_row,
                )
            )
        except Exception as exc:  # noqa: BLE001
            results.append({"code": stock.code, "market": stock.market, "rows": 0, "new_rows": 0, "action": "error", "status": "error", "error": str(exc)})
        if index % 200 == 0:
            print(f"refreshed {index}/{len(stocks)}")

    summary = pd.DataFrame(results)
    summary.to_parquet(METADATA_DIR / "refresh_summary.parquet", index=False)
    update_daily_qfq_state(state, results)
    return summary
