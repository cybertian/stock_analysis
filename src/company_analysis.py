from __future__ import annotations

import argparse
import csv
import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from .tdx_paths import ANALYSIS_DIR, COMPANY_ANALYSIS_DIR, GROUPS_DIR, METADATA_DIR, ensure_data_dirs


DEFAULT_REFRESH_DAYS = 21
SOURCE_NAME = "东方财富 F10 主营构成接口；腾讯财经行情接口兜底；本地通达信板块/信号数据"


@dataclass(frozen=True)
class CompanyItem:
    code: str
    name: str

    @property
    def market(self) -> str:
        if self.code.startswith("6"):
            return "SH"
        if self.code.startswith(("0", "3")):
            return "SZ"
        if self.code.startswith(("4", "8", "9")):
            return "BJ"
        return "SZ"

    @property
    def em_symbol(self) -> str:
        return f"{self.market}{self.code}"

    @property
    def tencent_symbol(self) -> str:
        return f"{self.market.lower()}{self.code}"


def analysis_path(code: str, name: str) -> Path:
    safe_name = re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")
    return COMPANY_ANALYSIS_DIR / "reports" / f"{code}_{safe_name}.md"


def manifest_path() -> Path:
    return COMPANY_ANALYSIS_DIR / "manifest.csv"


def load_company_list(path: Path) -> list[CompanyItem]:
    rows: list[CompanyItem] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            code = str(row.get("code", "")).strip().zfill(6)
            name = str(row.get("name", "")).strip()
            if re.fullmatch(r"\d{6}", code) and name:
                rows.append(CompanyItem(code=code, name=name))
    if not rows:
        raise RuntimeError(f"No valid companies found in {path}")
    return rows


def _requests_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0 company-analysis-refresh",
            "Referer": "https://emweb.securities.eastmoney.com/",
        }
    )
    return session


def _request_json(session: requests.Session, url: str, retries: int = 2) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, timeout=15)
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < retries:
                time.sleep(0.8 + attempt * 0.8)
    raise RuntimeError(str(last_error))


def fetch_em_business(item: CompanyItem, session: requests.Session) -> dict[str, Any]:
    url = f"https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax?code={item.em_symbol}"
    return _request_json(session, url)


def fetch_tencent_basic(item: CompanyItem, session: requests.Session) -> dict[str, str]:
    url = f"https://qt.gtimg.cn/q={item.tencent_symbol}"
    try:
        response = session.get(url, timeout=10)
        response.raise_for_status()
        text = response.content.decode("gbk", "ignore")
        payload = text.split("=", 1)[-1].strip().strip('";')
        parts = payload.split("~")
        if len(parts) > 45:
            return {
                "name": parts[1],
                "price": parts[3],
                "market_cap": parts[45] if len(parts) > 45 else "",
                "pe": parts[39] if len(parts) > 39 else "",
            }
    except Exception:  # noqa: BLE001
        return {}
    return {}


def _latest_rows(rows: list[dict[str, Any]], mainop_type: str) -> tuple[str, list[dict[str, Any]]]:
    typed = [row for row in rows if str(row.get("MAINOP_TYPE")) == mainop_type]
    if not typed:
        return "", []
    latest = max(str(row.get("REPORT_DATE", ""))[:10] for row in typed)
    latest_rows = [row for row in typed if str(row.get("REPORT_DATE", ""))[:10] == latest]
    latest_rows.sort(key=lambda row: int(row.get("RANK") or 999))
    return latest, latest_rows


def _money_yi(value: Any) -> str:
    try:
        num = float(value) / 100_000_000
    except Exception:  # noqa: BLE001
        return "-"
    return f"{num:.2f}亿元"


def _pct(value: Any) -> str:
    try:
        num = float(value)
    except Exception:  # noqa: BLE001
        return "-"
    if abs(num) <= 1.5:
        num *= 100
    return f"{num:.2f}%"


def _table(rows: list[list[str]], headers: list[str]) -> str:
    lines = ["|" + "|".join(headers) + "|", "|" + "|".join(["---"] * len(headers)) + "|"]
    lines.extend("|" + "|".join(row) + "|" for row in rows)
    return "\n".join(lines)


def _segment_table(rows: list[dict[str, Any]], limit: int = 8) -> str:
    table_rows = []
    for row in rows[:limit]:
        item = str(row.get("ITEM_NAME") or "-").replace("|", "/")
        if item in {"合计", "内部抵消", "抵销"}:
            continue
        table_rows.append(
            [
                item,
                _money_yi(row.get("MAIN_BUSINESS_INCOME")),
                _pct(row.get("MBI_RATIO")),
                _pct(row.get("GROSS_RPOFIT_RATIO")),
            ]
        )
    if not table_rows:
        table_rows.append(["暂无可解析数据", "-", "-", "-"])
    return _table(table_rows, ["类别", "收入", "收入占比", "毛利率"])


def _load_local_industry(code: str) -> tuple[list[str], list[str]]:
    path = GROUPS_DIR / "group_members.parquet"
    if not path.exists():
        return [], []
    df = pd.read_parquet(path)
    hit = df[df["component_code"].astype(str).str.zfill(6) == code]
    industries = hit[hit["group_type"] == "industry"]["group_name"].dropna().astype(str).drop_duplicates().tolist()
    concepts = hit[hit["group_type"] == "concept"]["group_name"].dropna().astype(str).drop_duplicates().head(12).tolist()
    return industries, concepts


def _load_signal_snapshot(code: str) -> dict[str, Any]:
    path = ANALYSIS_DIR / "latest_signals.parquet"
    if not path.exists():
        return {}
    df = pd.read_parquet(path)
    hit = df[df["code"].astype(str).str.zfill(6) == code]
    if hit.empty:
        return {}
    row = hit.iloc[0].to_dict()
    keys = ["date", "rps_30", "rps_50", "rps_120", "rps_250", "signal_score", "signal_source", "final_signal"]
    return {key: row.get(key) for key in keys if key in row}


def needs_refresh(path: Path, refresh_days: int = DEFAULT_REFRESH_DAYS) -> bool:
    if not path.exists():
        return True
    mtime = datetime.fromtimestamp(path.stat().st_mtime)
    return datetime.now() - mtime > timedelta(days=refresh_days)


def _rarity_from_segments(item: CompanyItem, products: list[dict[str, Any]], industries: list[str]) -> tuple[str, str]:
    names = "、".join(str(row.get("ITEM_NAME", "")) for row in products[:5]) + "、" + "、".join(industries)
    rare_keywords = ["半导体", "芯片", "集成电路", "光模块", "光通信", "先进封装", "PCB", "服务器", "液冷", "工业软件", "机器人", "人形", "高端装备", "航空", "特气", "稀有金属"]
    cyc_keywords = ["电力", "地产", "照明", "贸易", "包装", "塑料", "生态", "煤炭"]
    if any(keyword in names for keyword in rare_keywords):
        return "比较稀缺", "公司处在国产替代、AI算力、半导体材料/设备、高端制造等壁垒较高方向，若收入结构能持续向核心产品集中，稀缺性有上调空间。"
    if any(keyword in names for keyword in cyc_keywords):
        return "稀缺性一般", "业务更偏资源、周期、公用事业或传统制造，长期护城河主要看成本、区域资源和经营效率，技术垄断属性通常不强。"
    return "稀缺性一般偏上", "公司具备一定细分行业位置，但仅凭自动数据尚不足以证明其属于绝对龙头或不可替代资产。"


def render_report(item: CompanyItem, em_data: dict[str, Any], tencent: dict[str, str]) -> str:
    rows = em_data.get("zygcfx") or []
    product_date, product_rows = _latest_rows(rows, "1")
    industry_date, industry_rows = _latest_rows(rows, "2")
    region_date, region_rows = _latest_rows(rows, "3")
    industries, concepts = _load_local_industry(item.code)
    signal = _load_signal_snapshot(item.code)
    rarity, rarity_reason = _rarity_from_segments(item, product_rows, industries)
    updated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    business_scope = ""
    if em_data.get("zyfw"):
        business_scope = str((em_data["zyfw"][0] or {}).get("BUSINESS_SCOPE") or "").strip()
    title = f"# {item.code} {item.name} 公司分析"
    lines = [
        title,
        "",
        f"> 更新时间：{updated}",
        f"> 数据来源：{SOURCE_NAME}",
        f"> 报告性质：自动生成的 Company Analysis Template 底稿；护城河、市占率和同行竞争力为初筛判断，后续用于正式投资结论时建议联网深度复核。",
        "",
        "## 一、公司主业与收入结构",
        "",
        f"{item.name} 主营业务可从最新主营构成和本地板块归属来判断。公开经营范围摘要：{business_scope[:260] or '暂无可解析经营范围。'}",
        "",
        "### 1. 产品收入占比",
        "",
        f"最新可解析主营构成报告期：{product_date or '暂无'}。",
        "",
        _segment_table(product_rows),
        "",
        "需要注意：这里采用东方财富 F10 主营构成口径，若公司年报披露口径与 F10 归类不同，应以年报为准。",
        "",
        "### 2. 境内外销售占比",
        "",
        f"最新可解析地区构成报告期：{region_date or '暂无'}。",
        "",
        _segment_table(region_rows),
        "",
        "## 二、稀缺性/护城河分析",
        "",
        "### 1. 护城河一：细分赛道位置",
        "",
        f"本地通达信行业归属：{'、'.join(industries) if industries else '暂无'}。相关概念：{'、'.join(concepts[:10]) if concepts else '暂无'}。",
        "",
        f"自动初筛判断：{rarity_reason}",
        "",
        "### 2. 护城河二：收入结构集中度",
        "",
        "如果前两大产品收入占比高，说明公司主业清晰，但也需要进一步确认其是否拥有成本、客户认证、技术迭代或规模优势；如果收入结构过于分散，则要警惕主业不够锐利。",
        "",
        "### 3. 护城河三：技术和客户壁垒",
        "",
        "当前自动底稿无法直接验证核心客户、专利质量、认证周期和真实市占率，因此这部分暂按“需深度复核”处理。正式使用时应补充年报、投资者关系纪要、行业排名和可比公司数据。",
        "",
        "## 三、增长动力",
        "",
        "1. 最大增长动力：来自主营产品所处行业景气度，以及公司在核心产品上的收入占比提升。",
        "2. 第二增长动力：来自国产替代、AI算力、半导体/高端制造、新能源或出海等主题能否转化为订单和毛利率。",
        "3. 第三增长动力：来自经营效率改善、产能释放和费用率下降。",
        "4. 中长期期权：新产品、新客户或海外市场扩张，但不能在未兑现前直接当作强护城河。",
        "",
        "## 四、同板块竞争力对比",
        "",
        _table(
            [
                ["第一梯队龙头", "需按公司所处细分赛道另行确认", "看全球/国内份额、成本、客户和研发投入"],
                [item.name, "自动初筛：" + rarity, "已有主营构成底稿，但同行排名需要深度复核"],
                ["二三线同行", "需结合行业归属补充", "看收入规模、毛利率、客户绑定和出海能力"],
            ],
            ["公司/梯队", "竞争力", "判断依据"],
        ),
        "",
        "结论：当前底稿只能给出同板块初筛定位，不能替代正式同行表。未来刷新脚本若接入行业份额数据库，可自动补齐该部分。",
        "",
        "## 五、市占率判断",
        "",
        "精确市占率暂无自动可验证数据。建议后续按以下方式补强：",
        "",
        _table(
            [
                ["主营产品", "根据 F10/年报产品收入确认", "需要行业总量或第三方排名"],
                ["国内地位", "结合行业板块和同业公司", "需要行业协会/咨询机构/招股书数据"],
                ["全球地位", "若涉及出海或全球竞争", "需要海外客户、认证和出口收入验证"],
            ],
            ["领域", "当前判断", "待补数据"],
        ),
        "",
        "## 六、亮点总结",
        "",
        f"亮点一：主业结构已可追踪，最新产品构成报告期为 {product_date or '暂无'}。",
        f"亮点二：板块标签显示公司涉及 {'、'.join((industries + concepts)[:5]) if (industries or concepts) else '暂无可解析板块'}。",
        "亮点三：未来可以和每日最终选股信号联动，只对进入信号池且报告过期的公司自动刷新。",
        "",
        "## 七、主要短板和风险",
        "",
        "1. 自动底稿阶段的信息深度不足，特别是客户结构、订单质量和真实市占率。",
        "2. 若公司处于电子、半导体、新能源等热门赛道，需警惕价格战、技术迭代和资本开支压力。",
        "3. 若公司处于周期或公用事业赛道，需重点看价格、成本、政策和资产负债表。",
        "4. 境外收入占比若偏低，全球化稀缺性通常需要降权。",
        "",
        "## 八、长期稀缺性最终评级",
        "",
        _table(
            [
                ["行业空间", "需结合细分赛道复核"],
                ["公司成长性", "需结合最新年报/季报复核"],
                ["技术壁垒", "自动初筛暂定中等"],
                ["客户壁垒", "需深度复核"],
                ["市占率", "暂无精确口径"],
                ["长期稀缺性", rarity],
            ],
            ["维度", "评价"],
        ),
        "",
        f"最终判断：{item.name} 当前自动初筛评级为“{rarity}”。这个结论适合作为股票池初筛，不应直接作为最终投资结论。",
        "",
        "上调条件：核心产品收入占比继续提升、毛利率稳定改善、行业排名进入头部、海外收入或大客户订单明显兑现。",
        "",
        "下调条件：主营产品价格战恶化、核心客户流失、收入增长依赖低毛利业务、技术期权长期不能商业化。",
        "",
        "## 本地信号快照",
        "",
        "```json",
        json.dumps(signal, ensure_ascii=False, default=str, indent=2) if signal else "{}",
        "```",
    ]
    if tencent:
        lines.extend(["", "## 腾讯行情兜底信息", "", "```json", json.dumps(tencent, ensure_ascii=False, indent=2), "```"])
    return "\n".join(lines) + "\n"


def refresh_company(item: CompanyItem, force: bool = False, refresh_days: int = DEFAULT_REFRESH_DAYS) -> dict[str, Any]:
    ensure_data_dirs()
    out_path = analysis_path(item.code, item.name)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not force and not needs_refresh(out_path, refresh_days):
        return {"code": item.code, "name": item.name, "status": "fresh", "path": str(out_path)}
    session = _requests_session()
    em_data: dict[str, Any] = {}
    em_error = ""
    try:
        em_data = fetch_em_business(item, session)
    except Exception as exc:  # noqa: BLE001
        em_error = str(exc)
    tencent = fetch_tencent_basic(item, session)
    if not em_data:
        em_data = {"zyfw": [], "zygcfx": [], "jyps": []}
    report = render_report(item, em_data, tencent)
    if em_error:
        report += f"\n> 东方财富主营构成抓取失败：{em_error}\n"
    out_path.write_text(report, encoding="utf-8")
    return {"code": item.code, "name": item.name, "status": "updated", "path": str(out_path), "em_error": em_error}


def write_manifest(results: list[dict[str, Any]]) -> None:
    manifest_path().parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(results).to_csv(manifest_path(), index=False, encoding="utf-8-sig")


def refresh_many(
    companies: list[CompanyItem],
    force: bool = False,
    refresh_days: int = DEFAULT_REFRESH_DAYS,
    limit: int | None = None,
    sleep_seconds: float = 0.2,
) -> list[dict[str, Any]]:
    selected = companies[:limit] if limit else companies
    results = []
    for index, item in enumerate(selected, start=1):
        result = refresh_company(item, force=force, refresh_days=refresh_days)
        results.append(result)
        print(f"{index}/{len(selected)} {item.code} {item.name}: {result['status']}")
        if sleep_seconds:
            time.sleep(sleep_seconds)
    write_manifest(results)
    return results


def due_companies(companies: list[CompanyItem], refresh_days: int = DEFAULT_REFRESH_DAYS) -> list[CompanyItem]:
    return [item for item in companies if needs_refresh(analysis_path(item.code, item.name), refresh_days)]


def default_list_path() -> Path:
    return COMPANY_ANALYSIS_DIR / "company_list.csv"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Refresh Company Analysis Template markdown reports.")
    parser.add_argument("--input", default=str(default_list_path()), help="CSV with code,name columns.")
    parser.add_argument("--force", action="store_true", help="Refresh even when report is newer than refresh-days.")
    parser.add_argument("--refresh-days", type=int, default=DEFAULT_REFRESH_DAYS)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--due-only", action="store_true", help="Only print companies that need refresh.")
    args = parser.parse_args(argv)

    companies = load_company_list(Path(args.input))
    if args.due_only:
        for item in due_companies(companies, args.refresh_days):
            print(f"{item.code},{item.name}")
        return
    refresh_many(companies, force=args.force, refresh_days=args.refresh_days, limit=args.limit, sleep_seconds=args.sleep)


if __name__ == "__main__":
    main()
