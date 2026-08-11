from __future__ import annotations

import argparse
import html
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from .tdx_paths import ANALYSIS_DIR, COMPANY_ANALYSIS_DIR, ensure_data_dirs


DEFAULT_REFRESH_DAYS = 30
CACHE_PATH = COMPANY_ANALYSIS_DIR / "external_profiles_cache.parquet"
CURRENT_PATH = COMPANY_ANALYSIS_DIR / "final_signal_external_profiles.parquet"
CURRENT_CSV_PATH = COMPANY_ANALYSIS_DIR / "final_signal_external_profiles.csv"
SUMMARY_PATH = COMPANY_ANALYSIS_DIR / "external_profiles_summary.parquet"

EASTMONEY_CORE_URL = (
    "https://emweb.securities.eastmoney.com/PC_HSF10/CoreConception/PageAjax?code={symbol}"
)
THS_OPERATE_URL = "https://basic.10jqka.com.cn/new/{code}/operate.html"

TRANSIENT_TAG_PATTERNS = (
    "新高",
    "振幅",
    "涨停",
    "跌停",
    "连板",
    "昨日",
    "近期",
    "百元股",
    "小盘股",
    "中盘股",
    "大盘股",
    "成长",
    "融资融券",
    "沪股通",
    "深股通",
    "机构重仓",
    "基金重仓",
)

INDUSTRY_RULES = (
    (("湿电子化学品", "电子级磷酸", "电子级硫酸", "电子级双氧水"), "半导体材料"),
    (("光刻胶", "电子特气", "靶材", "硅片", "抛光液"), "半导体材料"),
    (("集成电路设计", "芯片设计", "晶圆设计"), "半导体设计"),
    (("晶圆制造", "晶圆代工"), "晶圆制造"),
    (("半导体设备", "刻蚀设备", "薄膜沉积设备", "离子注入"), "半导体设备"),
    (("封装测试", "半导体封测"), "半导体封测"),
    (("印制电路板", "PCB", "覆铜板"), "PCB"),
    (("机器人", "工业机器人", "人形机器人"), "机器人"),
    (("锂离子电池", "锂电池", "正极材料", "负极材料", "电解液"), "锂电材料"),
    (("光伏逆变器", "光伏组件", "太阳能电池"), "光伏"),
    (("风力发电", "风电设备", "风电叶片"), "风电设备"),
)


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
            ),
            "Referer": "https://emweb.securities.eastmoney.com/",
        }
    )
    return session


def _market_symbol(code: str) -> str:
    if code.startswith("6"):
        return f"SH{code}"
    if code.startswith(("0", "3")):
        return f"SZ{code}"
    if code.startswith(("4", "8", "9")):
        return f"BJ{code}"
    return f"SZ{code}"


def _get_json(session: requests.Session, url: str, retries: int = 2) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, timeout=15)
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(str(last_error))


def fetch_eastmoney_profile(code: str, session: requests.Session) -> dict[str, Any]:
    url = EASTMONEY_CORE_URL.format(symbol=_market_symbol(code))
    return _get_json(session, url)


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_ths_operate_html(text: str, code: str) -> dict[str, str]:
    match = re.search(
        r'<ul[^>]*class=["\'][^"\']*main_intro_list[^"\']*["\'][^>]*>(.*?)</ul>',
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return {"股票代码": code}
    result = {"股票代码": code}
    for item in re.findall(r"<li[^>]*>(.*?)</li>", match.group(1), flags=re.IGNORECASE | re.DOTALL):
        clean = _strip_html(item)
        if "：" not in clean:
            continue
        key, value = clean.split("：", 1)
        result[key.strip()] = value.strip()
    return result


def fetch_ths_profile(code: str, session: requests.Session) -> dict[str, str]:
    response = session.get(THS_OPERATE_URL.format(code=code), timeout=15)
    response.raise_for_status()
    response.encoding = "gb2312"
    return parse_ths_operate_html(response.text, code)


def parse_eastmoney_profile(payload: dict[str, Any]) -> dict[str, Any]:
    boards = payload.get("ssbk") or []
    points = payload.get("hxtc") or []
    ranked = sorted(boards, key=lambda row: int(row.get("BOARD_RANK") or 999))
    industry_hierarchy = [
        str(row.get("BOARD_NAME") or "").strip()
        for row in ranked[:3]
        if str(row.get("BOARD_NAME") or "").strip()
    ]
    concepts = []
    other_tags = []
    for row in ranked:
        name = str(row.get("BOARD_NAME") or "").strip()
        if not name or name in industry_hierarchy:
            continue
        if str(row.get("IS_PRECISE") or "") == "1":
            concepts.append(name)
        elif not any(pattern in name for pattern in TRANSIENT_TAG_PATTERNS):
            other_tags.append(name)

    point_map = {}
    for row in points:
        key = str(row.get("KEYWORD") or row.get("KEY_CLASSIF") or "").strip()
        content = str(row.get("MAINPOINT_CONTENT") or "").strip()
        if key and content:
            point_map[key] = content
    return {
        "eastmoney_industry_hierarchy": industry_hierarchy,
        "eastmoney_concepts": list(dict.fromkeys(concepts)),
        "eastmoney_other_tags": list(dict.fromkeys(other_tags)),
        "eastmoney_main_business": point_map.get("主营业务", ""),
        "eastmoney_core_competence": point_map.get("核心竞争力", ""),
        "eastmoney_industry_background": point_map.get("行业背景", ""),
    }


def normalize_industry(
    industry_hierarchy: list[str],
    main_business: str,
    product_types: str,
    product_names: str,
) -> str:
    corpus = " ".join(industry_hierarchy + [main_business, product_types, product_names])
    for keywords, label in INDUSTRY_RULES:
        if any(keyword in corpus for keyword in keywords):
            return label
    if industry_hierarchy:
        return re.sub(r"[ⅠⅡⅢIVX]+$", "", industry_hierarchy[-1]).strip()
    return product_types.split("、", 1)[0].strip() if product_types else ""


def _shorten(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", "", str(text or "")).strip("。；; ")
    if len(clean) <= limit:
        return clean
    sentence = re.split(r"[。；;]", clean)[0]
    if 12 <= len(sentence) <= limit:
        return sentence
    return clean[:limit].rstrip("，、") + "…"


def _extract_competence_summary(text: str) -> str:
    if not text:
        return ""
    phrases = []
    if any(keyword in text for keyword in ("专利", "专有技术", "关键技术", "技术研发", "技术创新")):
        phrases.append("技术研发")
    if any(keyword in text for keyword in ("客户", "客户粘性", "客户资源", "供应链", "客户认证")):
        phrases.append("客户认证")
    if any(keyword in text for keyword in ("原材料", "产业链", "资源储备", "供应保障")):
        phrases.append("产业链保障")
    if any(keyword in text for keyword in ("规模", "产能", "成本优势")):
        phrases.append("规模与成本")
    return "、".join(dict.fromkeys(phrases[:3]))


def _clean_main_business(text: str) -> str:
    clean = re.sub(r"\s+", "", str(text or "")).strip()
    clean = re.sub(r"^(报告期内，?)?公司(主要)?从事", "", clean)
    clean = re.split(r"[，,](?:产品|主要产品|产品主要|公司产品)", clean, maxsplit=1)[0]
    return clean


def build_market_impression(
    name: str,
    industry: str,
    main_business: str,
    product_names: str,
    core_competence: str,
) -> str:
    business = _shorten(_clean_main_business(main_business), 74)
    products = _shorten(product_names, 42)
    first = f"{industry or '细分行业'}企业"
    if business:
        first += f"，主营{business}"
    elif products:
        first += f"，核心产品包括{products}"
    first = first.rstrip("。") + "。"

    strengths = _extract_competence_summary(core_competence)
    second_parts = []
    if products and products not in first:
        second_parts.append(f"主要产品包括{products}")
    if strengths:
        second_parts.append(f"{strengths}构成主要竞争壁垒")
    if not second_parts:
        second_parts.append("业务定位和产品结构构成当前市场识别标签")
    return first + "，".join(second_parts).rstrip("。") + "。"


def build_profile_row(
    code: str,
    name: str,
    eastmoney_payload: dict[str, Any],
    ths_payload: dict[str, str],
    *,
    fetched_at: datetime | None = None,
) -> dict[str, Any]:
    em = parse_eastmoney_profile(eastmoney_payload)
    ths_main = ths_payload.get("主营业务", "")
    main_business = em["eastmoney_main_business"] or ths_main
    product_types = ths_payload.get("产品类型", "")
    product_names = re.sub(r"\s*、\s*", "、", ths_payload.get("产品名称", "")).strip()
    industry = normalize_industry(
        em["eastmoney_industry_hierarchy"],
        main_business,
        product_types,
        product_names,
    )
    timestamp = fetched_at or datetime.now()
    return {
        "code": code,
        "name": name,
        "external_industry": industry,
        "eastmoney_industry_hierarchy": " > ".join(em["eastmoney_industry_hierarchy"]),
        "concepts": "、".join(em["eastmoney_concepts"]),
        "other_tags": "、".join(em["eastmoney_other_tags"]),
        "main_business": main_business,
        "product_types": product_types,
        "product_names": product_names,
        "business_scope": ths_payload.get("经营范围", ""),
        "core_competence": em["eastmoney_core_competence"],
        "industry_background": em["eastmoney_industry_background"],
        "market_impression": build_market_impression(
            name,
            industry,
            main_business,
            product_names,
            em["eastmoney_core_competence"],
        ),
        "classification_source": "东方财富F10核心题材",
        "business_source": "东方财富F10核心题材+同花顺主营介绍",
        "fetched_at": timestamp.isoformat(timespec="seconds"),
    }


def load_final_signals() -> pd.DataFrame:
    path = ANALYSIS_DIR / "latest_signals.parquet"
    signals = pd.read_parquet(path)
    signals = signals[signals["final_signal"].fillna(False)].copy()
    signals["code"] = signals["code"].astype(str).str.zfill(6)
    return signals.sort_values("code").reset_index(drop=True)


def load_cache() -> pd.DataFrame:
    if not CACHE_PATH.exists():
        return pd.DataFrame()
    cache = pd.read_parquet(CACHE_PATH)
    cache["code"] = cache["code"].astype(str).str.zfill(6)
    return cache


def _is_fresh(row: pd.Series, refresh_days: int, now: datetime) -> bool:
    fetched_at = pd.to_datetime(row.get("fetched_at"), errors="coerce")
    if pd.isna(fetched_at):
        return False
    return now - fetched_at.to_pydatetime() <= timedelta(days=refresh_days)


def refresh_external_profiles(
    *,
    refresh_days: int = DEFAULT_REFRESH_DAYS,
    force: bool = False,
    limit: int | None = None,
    sleep_seconds: float = 0.15,
    show_progress: bool = True,
) -> dict[str, Any]:
    ensure_data_dirs()
    signals = load_final_signals()
    if limit is not None:
        signals = signals.head(limit)
    cache = load_cache()
    cache_by_code = cache.drop_duplicates("code", keep="last").set_index("code") if not cache.empty else None
    now = datetime.now()
    session = _session()
    rows = []
    refreshed = 0
    cached = 0
    errors = 0

    for index, signal in enumerate(signals.itertuples(index=False), start=1):
        code = str(signal.code).zfill(6)
        name = str(signal.name)
        cached_row = cache_by_code.loc[code] if cache_by_code is not None and code in cache_by_code.index else None
        if not force and cached_row is not None and _is_fresh(cached_row, refresh_days, now):
            row = cached_row.to_dict()
            row["status"] = "cached"
            cached += 1
        else:
            em_payload: dict[str, Any] = {}
            ths_payload: dict[str, str] = {}
            source_errors = []
            try:
                em_payload = fetch_eastmoney_profile(code, session)
            except Exception as exc:  # noqa: BLE001
                source_errors.append(f"eastmoney: {exc}")
            try:
                ths_payload = fetch_ths_profile(code, session)
            except Exception as exc:  # noqa: BLE001
                source_errors.append(f"ths: {exc}")
            try:
                if not em_payload and not ths_payload:
                    raise RuntimeError("; ".join(source_errors))
                row = build_profile_row(code, name, em_payload, ths_payload, fetched_at=now)
                row["status"] = "partial" if source_errors else "refreshed"
                if source_errors:
                    row["error"] = "; ".join(source_errors)
                refreshed += 1
            except Exception as exc:  # noqa: BLE001
                errors += 1
                if cached_row is not None:
                    row = cached_row.to_dict()
                    row["status"] = "stale_cache"
                    row["error"] = str(exc)
                else:
                    row = {
                        "code": code,
                        "name": name,
                        "status": "error",
                        "error": str(exc),
                        "fetched_at": pd.NA,
                    }
        row["code"] = code
        row["name"] = name
        row["signal_date"] = pd.to_datetime(signal.date)
        row["signal_source"] = signal.signal_source
        row["signal_score"] = signal.signal_score
        row["rps_20"] = signal.rps_20
        row["rps_30"] = signal.rps_30
        row["rps_50"] = signal.rps_50
        rows.append(row)
        if show_progress:
            print(f"{index}/{len(signals)} {code} {name}: {row['status']}")
        if row["status"] in {"refreshed", "partial"} and sleep_seconds:
            time.sleep(sleep_seconds)

    current = pd.DataFrame(rows)
    profile_columns = [
        column
        for column in current.columns
        if column not in {"signal_date", "signal_source", "signal_score", "rps_20", "rps_30", "rps_50", "status", "error"}
    ]
    successful = current[
        current["status"].isin(["refreshed", "partial", "cached", "stale_cache"])
    ][profile_columns]
    if not cache.empty:
        cache = cache[~cache["code"].isin(successful["code"])]
    combined_cache = pd.concat([cache, successful], ignore_index=True)
    combined_cache = combined_cache.drop_duplicates("code", keep="last").sort_values("code")
    combined_cache.to_parquet(CACHE_PATH, index=False)
    current.to_parquet(CURRENT_PATH, index=False)
    current.to_csv(CURRENT_CSV_PATH, index=False, encoding="utf-8-sig")

    summary = {
        "signal_date": pd.to_datetime(signals["date"]).max() if not signals.empty else pd.NaT,
        "signal_count": len(signals),
        "profile_count": int(current["market_impression"].notna().sum()) if "market_impression" in current else 0,
        "refreshed_count": refreshed,
        "cached_count": cached,
        "error_count": errors,
        "updated_at": now.isoformat(timespec="seconds"),
    }
    pd.DataFrame([summary]).to_parquet(SUMMARY_PATH, index=False)
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Refresh external industry, concept, business, and market-impression profiles."
    )
    parser.add_argument("--refresh-days", type=int, default=DEFAULT_REFRESH_DAYS)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.15)
    args = parser.parse_args(argv)
    summary = refresh_external_profiles(
        refresh_days=args.refresh_days,
        force=args.force,
        limit=args.limit,
        sleep_seconds=args.sleep,
        show_progress=True,
    )
    print(
        "external profiles refresh finished: "
        f"signals={summary['signal_count']}, profiles={summary['profile_count']}, "
        f"refreshed={summary['refreshed_count']}, cached={summary['cached_count']}, "
        f"errors={summary['error_count']}"
    )


if __name__ == "__main__":
    main()
