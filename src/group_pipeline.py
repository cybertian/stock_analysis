from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from pytdx.reader.block_reader import BlockReader, BlockReader_TYPE_GROUP

from .day_reader import latest_day_file_date, read_day_file, read_day_file_from
from .gbbq_reader import read_gbbq
from .qfq import event_signature
from .tdx_paths import DEFAULT_TDX_DIR, GROUPS_DIR, ensure_data_dirs, gbbq_path, group_parquet_path, tdx_day_dir
from .tnf_reader import stock_names_frame
from .universe import universe_frame


DEFAULT_ETF_CODES = [
    "517770",
    "517520",
    "516600",
    "516560",
    "516510",
    "516290",
    "515880",
    "515230",
    "515220",
    "513970",
    "513780",
    "513750",
    "513290",
    "513120",
    "513090",
    "513050",
    "512890",
    "512880",
    "512770",
    "512690",
    "512660",
    "510360",
    "159997",
    "159937",
    "159936",
    "159934",
    "159928",
    "159896",
    "159887",
    "159883",
    "159870",
    "159869",
    "159852",
    "159851",
    "159843",
    "159828",
    "159825",
    "159819",
    "159779",
    "159770",
    "159755",
    "159752",
    "159751",
    "159735",
    "159730",
    "159713",
    "159667",
    "159663",
    "159611",
    "159567",
    "159530",
    "159516",
    "159393",
    "159366",
    "159338",
    "159326",
    "159301",
    "159218",
    "159201",
]


BOARD_CATEGORIES = {"2": "industry", "4": "concept"}
SUPPLEMENTAL_INDEXES = [
    ("000685", "sh", "科创芯片"),
    ("000688", "sh", "科创50"),
    ("000698", "sh", "科创100"),
    ("399006", "sz", "创业板指"),
    ("899050", "bj", "北证50"),
]
SUPPLEMENTAL_BOARDS = {
    "881241": ("医疗器械", "industry", "X2703", False),
    "881262": ("电池", "industry", "X3002", False),
    "881268": ("电网设备", "industry", "X3003", False),
    "881279": ("光伏逆变器", "industry", "X300404", True),
    "881282": ("风电设备", "industry", "X3005", False),
    "881288": ("航空装备", "industry", "X3102", True),
    "881314": ("机器人", "industry", "X320501", True),
    "881322": ("集成电路设计", "industry", "X400103", True),
    "881334": ("PCB", "industry", "X400401", True),
}
MAPPING_REFRESH_DAYS = 30
GROUP_DAILY_STATE_PATH = GROUPS_DIR / "group_daily_state.parquet"
ETF_SPLIT_CATEGORY = 11


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("gbk", "ignore")


def read_board_universe(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    path = Path(tdxdir) / "T0002" / "hq_cache" / "tdxzs.cfg"
    rows = []
    for line in _read_text(path).replace("\r", "\n").split("\n"):
        parts = line.strip().split("|")
        if len(parts) >= 6 and parts[1].startswith("880") and parts[2] in BOARD_CATEGORIES:
            code = parts[1]
            day_file = tdx_day_dir(tdxdir, "sh") / f"sh{code}.day"
            rows.append(
                {
                    "group_code": code,
                    "market": "sh",
                    "group_name": parts[0],
                    "group_type": BOARD_CATEGORIES[parts[2]],
                    "category": int(parts[2]),
                    "is_leaf": parts[4] == "1",
                    "member_key": parts[5],
                    "day_file": str(day_file),
                    "source": str(path),
                }
            )
    return pd.DataFrame(rows)


def read_supplemental_universe(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    rows = []
    for code, market, name in SUPPLEMENTAL_INDEXES:
        rows.append(
            {
                "group_code": code,
                "market": market,
                "group_name": name,
                "group_type": "index",
                "category": pd.NA,
                "is_leaf": True,
                "member_key": code,
                "day_file": str(tdx_day_dir(tdxdir, market) / f"{market}{code}.day"),
                "source": "configured_supplemental_index",
            }
        )
    for code, (name, group_type, member_key, is_leaf) in SUPPLEMENTAL_BOARDS.items():
        rows.append(
            {
                "group_code": code,
                "market": "sh",
                "group_name": name,
                "group_type": group_type,
                "category": 12 if code.startswith("881") else 4,
                "is_leaf": is_leaf,
                "member_key": member_key,
                "day_file": str(tdx_day_dir(tdxdir, "sh") / f"sh{code}.day"),
                "source": "configured_supplemental_board",
            }
        )
    return pd.DataFrame(rows)


def read_etf_universe(tdxdir: Path | str = DEFAULT_TDX_DIR, etf_codes: list[str] | None = None) -> pd.DataFrame:
    etf_codes = etf_codes or DEFAULT_ETF_CODES
    names = stock_names_frame(tdxdir)
    rows = []
    for code in etf_codes:
        market = "sh" if code.startswith("5") else "sz"
        day_file = tdx_day_dir(tdxdir, market) / f"{market}{code}.day"
        hit = names[(names["code"] == code) & (names["market"] == market)]
        rows.append(
            {
                "group_code": code,
                "market": market,
                "group_name": hit["name"].iloc[0] if not hit.empty else pd.NA,
                "group_type": "etf",
                "category": pd.NA,
                "is_leaf": True,
                "member_key": code,
                "day_file": str(day_file),
                "source": "tnf+configured_etf_list",
            }
        )
    return pd.DataFrame(rows)


def group_universe(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    boards = read_board_universe(tdxdir)
    supplemental = read_supplemental_universe(tdxdir)
    etfs = read_etf_universe(tdxdir)
    df = pd.concat([boards, supplemental, etfs], ignore_index=True)
    df = df.drop_duplicates("group_code", keep="first")
    return df.sort_values(["group_type", "group_code"]).reset_index(drop=True)


def _read_tdxhy(tdxdir: Path | str) -> pd.DataFrame:
    path = Path(tdxdir) / "T0002" / "hq_cache" / "tdxhy.cfg"
    rows = []
    for line in _read_text(path).replace("\r", "\n").split("\n"):
        parts = line.strip().split("|")
        if len(parts) >= 6 and len(parts[1]) == 6 and parts[1].isdigit():
            rows.append({"component_code": parts[1], "t_key": parts[2], "x_key": parts[5]})
    return pd.DataFrame(rows)


def _read_named_blocks(tdxdir: Path | str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    cache_dir = Path(tdxdir) / "T0002" / "hq_cache"
    for filename in ("block_gn.dat", "block_fg.dat", "block_zs.dat"):
        path = cache_dir / filename
        if not path.exists():
            continue
        df = BlockReader().get_df(str(path), BlockReader_TYPE_GROUP)
        for row in df.itertuples(index=False):
            codes = [code for code in str(row.code_list).split(",") if len(code) == 6 and code.isdigit()]
            result.setdefault(str(row.blockname), codes)
    return result


def _component_lookup(tdxdir: Path | str) -> pd.DataFrame:
    stocks = universe_frame(tdxdir)[["code", "market", "name"]].rename(
        columns={"code": "component_code", "market": "component_market", "name": "component_name"}
    )
    return stocks.drop_duplicates("component_code", keep="first")


def _attach_component_names(members: pd.DataFrame, tdxdir: Path | str) -> pd.DataFrame:
    if members.empty:
        return members
    return members.merge(_component_lookup(tdxdir), on="component_code", how="left")


def build_board_members(universe: pd.DataFrame, tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    tdxhy = _read_tdxhy(tdxdir)
    named_blocks = _read_named_blocks(tdxdir)
    rows = []
    board_rows = universe[universe["group_type"].isin(["industry", "concept", "style"])]
    for board in board_rows.itertuples(index=False):
        codes: list[str] = []
        if board.group_type == "industry":
            key = str(board.member_key)
            if key.startswith("T"):
                matches = tdxhy[tdxhy["t_key"].str.startswith(key)] if not board.is_leaf else tdxhy[tdxhy["t_key"] == key]
                codes = matches["component_code"].drop_duplicates().tolist()
            elif key.startswith("X"):
                matches = tdxhy[tdxhy["x_key"].str.startswith(key)] if not board.is_leaf else tdxhy[tdxhy["x_key"] == key]
                codes = matches["component_code"].drop_duplicates().tolist()
        elif board.group_type in {"concept", "style"}:
            codes = named_blocks.get(str(board.member_key), named_blocks.get(str(board.group_name), []))

        for rank, component_code in enumerate(codes, start=1):
            rows.append(
                {
                    "group_code": board.group_code,
                    "group_name": board.group_name,
                    "group_type": board.group_type,
                    "component_code": component_code,
                    "component_weight": pd.NA,
                    "component_rank": rank,
                    "holding_period": pd.NA,
                    "mapping_source": "tdx_local",
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                }
            )
    return _attach_component_names(pd.DataFrame(rows), tdxdir)


def _fetch_etf_holdings(code: str, years: list[int]) -> pd.DataFrame:
    import akshare as ak

    frames = []
    for year in years:
        try:
            df = ak.fund_portfolio_hold_em(symbol=code, date=str(year))
        except Exception:
            continue
        if df is not None and not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    holdings = pd.concat(frames, ignore_index=True)
    if "季度" not in holdings.columns:
        return holdings
    period = holdings["季度"].astype(str).str.extract(r"(\d{4})年(\d)季度")
    if period.empty:
        return holdings
    holdings["_period_order"] = pd.to_numeric(period[0], errors="coerce").fillna(0) * 10 + pd.to_numeric(
        period[1], errors="coerce"
    ).fillna(0)
    latest = holdings["_period_order"].max()
    holdings = holdings[holdings["_period_order"] == latest].drop(columns=["_period_order"])
    return holdings.reset_index(drop=True)


def build_etf_members(universe: pd.DataFrame, tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    now = datetime.now()
    years = [now.year, now.year - 1]
    rows = []
    for etf in universe[universe["group_type"] == "etf"].itertuples(index=False):
        holdings = _fetch_etf_holdings(etf.group_code, years)
        if holdings.empty:
            rows.append(
                {
                    "group_code": etf.group_code,
                    "group_name": etf.group_name,
                    "group_type": "etf",
                    "component_code": pd.NA,
                    "component_weight": pd.NA,
                    "component_rank": pd.NA,
                    "holding_period": pd.NA,
                    "mapping_source": "akshare_fund_portfolio_hold_em_failed",
                    "updated_at": now.isoformat(timespec="seconds"),
                }
            )
            continue
        for _, row in holdings.iterrows():
            component_code = str(row.get("股票代码", ""))
            if len(component_code) != 6 or not component_code.isdigit():
                continue
            rows.append(
                {
                    "group_code": etf.group_code,
                    "group_name": etf.group_name,
                    "group_type": "etf",
                    "component_code": component_code,
                    "component_weight": row.get("占净值比例"),
                    "component_rank": row.get("序号"),
                    "holding_period": row.get("季度"),
                    "mapping_source": "akshare_fund_portfolio_hold_em",
                    "updated_at": now.isoformat(timespec="seconds"),
                }
            )
    return _attach_component_names(pd.DataFrame(rows), tdxdir)


def group_mapping_source_paths(tdxdir: Path | str = DEFAULT_TDX_DIR) -> list[Path]:
    cache_dir = Path(tdxdir) / "T0002" / "hq_cache"
    return [cache_dir / name for name in ("tdxhy.cfg", "block_gn.dat", "block_fg.dat", "block_zs.dat")]


def mapping_is_stale(path: Path, days: int = MAPPING_REFRESH_DAYS, tdxdir: Path | str = DEFAULT_TDX_DIR) -> bool:
    if not path.exists():
        return True
    mapping_mtime = path.stat().st_mtime
    if any(source.exists() and source.stat().st_mtime > mapping_mtime for source in group_mapping_source_paths(tdxdir)):
        return True
    age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
    return age.days >= days


def build_group_mapping(
    universe: pd.DataFrame,
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    include_etf: bool = True,
) -> pd.DataFrame:
    frames = [build_board_members(universe, tdxdir)]
    if include_etf:
        frames.append(build_etf_members(universe, tdxdir))
    mapping = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return mapping.sort_values(["group_type", "group_code", "component_rank"], na_position="last").reset_index(drop=True)


def load_group_gbbq_cached(tdxdir: Path | str = DEFAULT_TDX_DIR) -> pd.DataFrame:
    gbbq_file = gbbq_path(tdxdir)
    cache_path = GROUPS_DIR / "group_gbbq_events.parquet"
    if cache_path.exists() and cache_path.stat().st_mtime >= gbbq_file.stat().st_mtime:
        try:
            return pd.read_parquet(cache_path)
        except Exception:  # noqa: BLE001
            pass
    gbbq = read_gbbq(gbbq_file)
    gbbq.to_parquet(cache_path, index=False)
    return gbbq


def _empty_group_events() -> pd.DataFrame:
    return pd.DataFrame(columns=["code", "date", "category", "fenhong", "peigujia", "songzhuangu", "peigu"])


def _events_for_group(
    gbbq: pd.DataFrame | None,
    group_code: str,
    latest_date: pd.Timestamp | None = None,
) -> pd.DataFrame:
    if gbbq is None or gbbq.empty:
        return _empty_group_events()
    events = gbbq[gbbq["code"].astype(str).str.zfill(6) == str(group_code).zfill(6)].copy()
    if events.empty:
        return events
    events["date"] = pd.to_datetime(events["date"], errors="coerce")
    events = events.dropna(subset=["date"])
    if latest_date is not None:
        events = events[events["date"].le(pd.to_datetime(latest_date))]
    return events.sort_values(["date", "category"]).reset_index(drop=True)


def _apply_etf_qfq_prices(frame: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if events.empty:
        return out
    price_columns = ["open", "high", "low", "close"]
    for event in events.sort_values("date").itertuples(index=False):
        ex_date = getattr(event, "date")
        mask = pd.to_datetime(out["date"]).lt(ex_date)
        if not mask.any():
            continue

        category = int(getattr(event, "category", 0) or 0)
        fenhong = float(getattr(event, "fenhong", 0.0) or 0.0)
        peigujia = float(getattr(event, "peigujia", 0.0) or 0.0)
        songzhuangu = float(getattr(event, "songzhuangu", 0.0) or 0.0)
        peigu = float(getattr(event, "peigu", 0.0) or 0.0)

        if category == ETF_SPLIT_CATEGORY and songzhuangu > 0:
            out.loc[mask, price_columns] = out.loc[mask, price_columns].astype(float) / songzhuangu
            continue

        denominator = 10.0 + peigu + songzhuangu
        if denominator <= 0:
            continue
        out.loc[mask, price_columns] = (
            out.loc[mask, price_columns].astype(float) * 10.0 - fenhong + peigu * peigujia
        ) / denominator
    return out


def _prepare_group_daily(raw: pd.DataFrame, group, gbbq: pd.DataFrame | None = None) -> pd.DataFrame:
    out = raw.rename(
        columns={
            "raw_open": "open",
            "raw_high": "high",
            "raw_low": "low",
            "raw_close": "close",
        }
    ).copy()
    if group.group_type == "etf":
        out[["open", "high", "low", "close"]] = out[["open", "high", "low", "close"]] / 10.0
        events = _events_for_group(
            gbbq,
            str(group.group_code),
            pd.to_datetime(out["date"]).max() if not out.empty else None,
        )
        out = _apply_etf_qfq_prices(out, events)
        out[["open", "high", "low", "close"]] = out[["open", "high", "low", "close"]].round(3)
        out["qfq_event_hash"] = event_signature(events)
    else:
        out["qfq_event_hash"] = "not_applicable"
    out.insert(0, "group_name", group.group_name)
    out.insert(0, "group_type", group.group_type)
    out.insert(0, "market", group.market)
    out.insert(0, "group_code", group.group_code)
    out["source"] = "tdx_day+gbbq_qfq" if group.group_type == "etf" else "tdx_day"
    out["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return out[["group_code", "market", "group_type", "group_name", "date", "open", "high", "low", "close", "amount", "volume", "qfq_event_hash", "source", "updated_at"]]


def init_group_daily(universe: pd.DataFrame, days: int = 100) -> pd.DataFrame:
    ensure_data_dirs()
    results = []
    gbbq = load_group_gbbq_cached()
    for group in universe.itertuples(index=False):
        if not Path(group.day_file).exists():
            results.append(
                {
                    "group_code": group.group_code,
                    "group_type": group.group_type,
                    "rows": 0,
                    "new_rows": 0,
                    "action": "missing_day_file",
                    "status": "ok",
                }
            )
            continue
        try:
            raw = read_day_file(group.day_file, start_date="1900-01-01").tail(days)
            daily = _prepare_group_daily(raw, group, gbbq)
            daily.to_parquet(group_parquet_path(group.group_code), index=False)
            results.append({"group_code": group.group_code, "group_type": group.group_type, "rows": len(daily), "new_rows": len(daily), "action": "init", "status": "ok"})
        except Exception as exc:  # noqa: BLE001
            results.append({"group_code": group.group_code, "group_type": group.group_type, "rows": 0, "new_rows": 0, "action": "init_error", "status": "error", "error": str(exc)})
    return pd.DataFrame(results)


def _empty_group_state() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "group_code",
            "market",
            "group_type",
            "last_date",
            "rows",
            "qfq_event_hash",
            "parquet_path",
            "updated_at",
        ]
    )


def build_group_daily_state(universe: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for group in universe.itertuples(index=False):
        path = group_parquet_path(group.group_code)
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
        dates = df["date"]
        if dates.empty:
            continue
        qfq_event_hash = (
            str(df["qfq_event_hash"].dropna().iloc[-1])
            if "qfq_event_hash" in df.columns and df["qfq_event_hash"].notna().any()
            else ""
        )
        rows.append(
            {
                "group_code": group.group_code,
                "market": group.market,
                "group_type": group.group_type,
                "last_date": pd.to_datetime(dates).max(),
                "rows": len(dates),
                "qfq_event_hash": qfq_event_hash,
                "parquet_path": str(path),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    state = pd.DataFrame(rows) if rows else _empty_group_state()
    state.to_parquet(GROUP_DAILY_STATE_PATH, index=False)
    return state


def load_group_daily_state(universe: pd.DataFrame) -> pd.DataFrame:
    if GROUP_DAILY_STATE_PATH.exists():
        try:
            state = pd.read_parquet(GROUP_DAILY_STATE_PATH)
            if {"group_code", "last_date", "rows"}.issubset(state.columns):
                state["last_date"] = pd.to_datetime(state["last_date"], errors="coerce")
                return state
        except Exception:  # noqa: BLE001
            pass
    return build_group_daily_state(universe)


def update_group_daily_state(state: pd.DataFrame, results: list[dict[str, object]]) -> pd.DataFrame:
    if state.empty:
        state = _empty_group_state()
    state = state.copy()
    state = state[~state["group_code"].isin([result.get("group_code") for result in results])]
    new_rows = []
    for result in results:
        if result.get("status") != "ok":
            continue
        new_rows.append(
            {
                "group_code": result.get("group_code"),
                "market": result.get("market"),
                "group_type": result.get("group_type"),
                "last_date": result.get("last_date"),
                "rows": result.get("rows"),
                "qfq_event_hash": result.get("qfq_event_hash", ""),
                "parquet_path": str(group_parquet_path(str(result.get("group_code")))),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    if new_rows:
        state = pd.concat([state, pd.DataFrame(new_rows)], ignore_index=True)
    state["last_date"] = pd.to_datetime(state["last_date"], errors="coerce")
    state = state.sort_values(["group_type", "group_code"]).reset_index(drop=True)
    state.to_parquet(GROUP_DAILY_STATE_PATH, index=False)
    return state


def refresh_group_daily(universe: pd.DataFrame, init_days: int = 100) -> pd.DataFrame:
    ensure_data_dirs()
    results = []
    gbbq = load_group_gbbq_cached()
    state = load_group_daily_state(universe)
    state = state[state["group_code"].isin(universe["group_code"])].copy()
    state_by_code = state.drop_duplicates("group_code", keep="last").set_index("group_code") if not state.empty else pd.DataFrame()
    for group in universe.itertuples(index=False):
        updated_rows = 0
        output_path = group_parquet_path(group.group_code)
        if not Path(group.day_file).exists():
            results.append(
                {
                    "group_code": group.group_code,
                    "market": group.market,
                    "group_type": group.group_type,
                    "rows": 0,
                    "new_rows": 0,
                    "last_date": pd.NaT,
                    "action": "missing_day_file",
                    "status": "ok",
                }
            )
            continue
        try:
            day_latest = latest_day_file_date(group.day_file)
            events = _events_for_group(gbbq, str(group.group_code), day_latest) if group.group_type == "etf" else _empty_group_events()
            qfq_event_hash = event_signature(events) if group.group_type == "etf" else "not_applicable"
            if not output_path.exists():
                raw = read_day_file(group.day_file, start_date="1900-01-01").tail(init_days)
                daily = _prepare_group_daily(raw, group, gbbq)
                action = "init_missing"
                new_rows = len(daily)
                daily.to_parquet(output_path, index=False)
                results.append(
                    {
                        "group_code": group.group_code,
                        "market": group.market,
                        "group_type": group.group_type,
                        "rows": len(daily),
                        "new_rows": new_rows,
                        "last_date": pd.to_datetime(daily["date"]).max() if not daily.empty else pd.NaT,
                        "qfq_event_hash": qfq_event_hash,
                        "action": action,
                        "status": "ok",
                    }
                )
                continue

            state_row = state_by_code.loc[group.group_code] if not state_by_code.empty and group.group_code in state_by_code.index else None
            if state_row is not None and not pd.isna(state_row.get("last_date")):
                state_last_date = pd.to_datetime(state_row.get("last_date"))
                state_rows = int(state_row.get("rows", 0))
                if day_latest is not None and day_latest < state_last_date:
                    results.append(
                        {
                            "group_code": group.group_code,
                            "market": group.market,
                            "group_type": group.group_type,
                            "rows": state_rows,
                            "new_rows": 0,
                            "last_date": state_last_date,
                            "qfq_event_hash": qfq_event_hash,
                            "action": "no_change_fast",
                            "status": "ok",
                        }
                    )
                    continue

            existing_dates = pd.read_parquet(output_path, columns=["date"])
            if existing_dates.empty:
                raw = read_day_file(group.day_file, start_date="1900-01-01").tail(init_days)
                daily = _prepare_group_daily(raw, group, gbbq)
                action = "init_empty"
                new_rows = len(daily)
            else:
                existing = pd.read_parquet(output_path)
                last_date = pd.to_datetime(existing_dates["date"]).max()
                stored_event_hash = ""
                if "qfq_event_hash" in existing.columns and existing["qfq_event_hash"].notna().any():
                    stored_event_hash = str(existing["qfq_event_hash"].dropna().iloc[-1])
                if group.group_type == "etf" and stored_event_hash != qfq_event_hash:
                    raw = read_day_file(group.day_file, start_date="1900-01-01").tail(init_days)
                    daily = _prepare_group_daily(raw, group, gbbq)
                    daily.to_parquet(output_path, index=False)
                    results.append(
                        {
                            "group_code": group.group_code,
                            "market": group.market,
                            "group_type": group.group_type,
                            "rows": len(daily),
                            "new_rows": len(daily),
                            "updated_rows": len(daily),
                            "last_date": pd.to_datetime(daily["date"]).max() if not daily.empty else pd.NaT,
                            "qfq_event_hash": qfq_event_hash,
                            "action": "rebuild_qfq_events",
                            "status": "ok",
                        }
                    )
                    continue
                if day_latest is not None and day_latest < last_date:
                    results.append(
                        {
                            "group_code": group.group_code,
                            "market": group.market,
                            "group_type": group.group_type,
                            "rows": len(existing_dates),
                            "new_rows": 0,
                            "last_date": last_date,
                            "qfq_event_hash": qfq_event_hash,
                            "action": "no_change",
                            "status": "ok",
                        }
                    )
                    continue
                new_raw = read_day_file_from(group.day_file, last_date)
                if new_raw.empty:
                    results.append(
                        {
                            "group_code": group.group_code,
                            "market": group.market,
                            "group_type": group.group_type,
                            "rows": len(existing_dates),
                            "new_rows": 0,
                            "last_date": last_date,
                            "qfq_event_hash": qfq_event_hash,
                            "action": "no_change",
                            "status": "ok",
                        }
                    )
                    continue
                appended = _prepare_group_daily(new_raw, group, gbbq)
                existing_last = existing[pd.to_datetime(existing["date"]) == last_date]
                appended_last = appended[pd.to_datetime(appended["date"]) == last_date]
                compare_columns = ["open", "high", "low", "close", "amount", "volume"]
                last_row_changed = (
                    appended_last.empty
                    or existing_last.empty
                    or not existing_last[compare_columns].reset_index(drop=True).equals(
                        appended_last[compare_columns].reset_index(drop=True)
                    )
                )
                rows_after_last = int((pd.to_datetime(appended["date"]) > last_date).sum())
                if not last_row_changed and rows_after_last == 0:
                    results.append(
                        {
                            "group_code": group.group_code,
                            "market": group.market,
                            "group_type": group.group_type,
                            "rows": len(existing),
                            "new_rows": 0,
                            "updated_rows": 0,
                            "last_date": last_date,
                            "qfq_event_hash": qfq_event_hash,
                            "action": "no_change",
                            "status": "ok",
                        }
                    )
                    continue
                daily = pd.concat([existing, appended], ignore_index=True).drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
                updated_rows = int(last_row_changed and not appended_last.empty)
                action = "append_replace_last" if rows_after_last and updated_rows else "append" if rows_after_last else "replace_last"
                new_rows = rows_after_last
            daily.to_parquet(output_path, index=False)
            results.append(
                {
                    "group_code": group.group_code,
                    "market": group.market,
                    "group_type": group.group_type,
                    "rows": len(daily),
                    "new_rows": new_rows,
                    "updated_rows": updated_rows,
                    "last_date": pd.to_datetime(daily["date"]).max() if not daily.empty else pd.NaT,
                    "qfq_event_hash": qfq_event_hash,
                    "action": action,
                    "status": "ok",
                }
            )
        except Exception as exc:  # noqa: BLE001
            results.append({"group_code": group.group_code, "market": group.market, "group_type": group.group_type, "rows": 0, "new_rows": 0, "action": "refresh_error", "status": "error", "error": str(exc)})
    update_group_daily_state(state, results)
    return pd.DataFrame(results)


def init_groups(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    days: int = 100,
    update_mapping: bool = False,
    include_etf_mapping: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame | None]:
    ensure_data_dirs()
    universe = group_universe(tdxdir)
    universe.to_parquet(GROUPS_DIR / "group_universe.parquet", index=False)
    daily_summary = init_group_daily(universe, days=days)
    daily_summary.to_parquet(GROUPS_DIR / "group_daily_summary.parquet", index=False)
    mapping = None
    if update_mapping:
        mapping = build_group_mapping(universe, tdxdir=tdxdir, include_etf=include_etf_mapping)
        mapping.to_parquet(GROUPS_DIR / "group_members.parquet", index=False)
    return universe, daily_summary, mapping


def refresh_groups(
    tdxdir: Path | str = DEFAULT_TDX_DIR,
    init_days: int = 100,
    update_mapping: bool = False,
    include_etf_mapping: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame | None]:
    ensure_data_dirs()
    universe_path = GROUPS_DIR / "group_universe.parquet"
    universe = group_universe(tdxdir)
    universe.to_parquet(universe_path, index=False)
    daily_summary = refresh_group_daily(universe, init_days=init_days)
    daily_summary.to_parquet(GROUPS_DIR / "group_refresh_summary.parquet", index=False)
    mapping_path = GROUPS_DIR / "group_members.parquet"
    mapping = None
    if update_mapping or mapping_is_stale(mapping_path, tdxdir=tdxdir):
        mapping = build_group_mapping(universe, tdxdir=tdxdir, include_etf=include_etf_mapping)
        mapping.to_parquet(mapping_path, index=False)
    return universe, daily_summary, mapping
