# 本地通达信前复权数据管线

本项目从 `C:/new_tdx` 读取通达信本地 `.day` 日线和 `T0002/hq_cache/gbbq` 权息文件，生成 2010 年以来每只沪深 A 股的前复权 Parquet。

## 常用命令

```powershell
& '.venv\Scripts\python.exe' scripts\init_build.py
& '.venv\Scripts\python.exe' scripts\refresh_daily.py
& '.venv\Scripts\python.exe' scripts\refresh_incremental.py
& '.venv\Scripts\python.exe' scripts\validate_init.py --sample-size 50
& '.venv\Scripts\python.exe' scripts\init_groups.py --days 100
& '.venv\Scripts\python.exe' scripts\refresh_groups.py
& '.venv\Scripts\python.exe' scripts\refresh_group_analysis.py
& '.venv\Scripts\python.exe' scripts\import_base_stock_list.py C:\path\to\manual_base_stock_list.txt
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py --full
& '.venv\Scripts\python.exe' scripts\refresh_market_indexes.py
& '.venv\Scripts\python.exe' scripts\refresh_market_health.py
& '.venv\Scripts\python.exe' scripts\generate_market_decision_report.py
& '.venv\Scripts\python.exe' scripts\analyze_final_signal_profile_industries.py
```

单只股票调试：

```powershell
& '.venv\Scripts\python.exe' scripts\init_build.py --code 600036
& '.venv\Scripts\python.exe' scripts\refresh_incremental.py --code 600036
```

## 增量刷新逻辑

`refresh_incremental.py` 按单只股票检查本地 `gbbq` 权息事件签名：

- 如果单只股票的 `qfq_event_hash` 变化，说明影响 2010 年以来数据的复权事件发生变化，重算并覆盖该股票完整 Parquet。
- 如果 `qfq_event_hash` 未变化，会从当前 Parquet 最后交易日开始重读 `.day` 文件：同日 OHLC、成交额或成交量变化时替换最后一行，存在后续交易日时继续 append。
- 因此支持同一交易日多次刷新；午间快照可在收盘后再次执行增量刷新并替换为收盘数据。
- 如果本地 Parquet 不存在，或是旧版本文件缺少 `qfq_event_hash` 字段，会全量重算一次。
- 需要手动强制全量刷新时使用：

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_incremental.py --force-full
```

## 板块与 ETF 数据

`init_groups.py` 会把通达信本地行业、概念板块和指定 ETF 列表合并成统一 group universe，并只初始化最近 100 个交易日行情：

- 通达信板块来自 `T0002/hq_cache/tdxzs.cfg`，只保留行业类和概念类。
- 补充收录主要宽基指数、`tdxzs3.cfg` 细分行业和已从当前配置移除但仍有本地行情的板块。
- ETF 行情来自本地 `vipdoc/{sh,sz}/lday/*.day`，价格按 ETF 本地文件比例归一后保存。
- 日常增量使用 `refresh_groups.py`，会替换发生变化的最后交易日并追加后续新记录。
- 成分股 mapping 默认保存在 `data/groups/group_members.parquet`。缺失或超过 30 天未更新时自动重建，也可以手动强制：

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_groups.py --update-mapping
```

板块分析数据使用 `refresh_group_analysis.py` 生成，基于 `data/groups/daily/{code}.parquet`
计算 `RPS5/10/15/20/50`，默认只保留最近 30 个交易日：

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_group_analysis.py
```

板块成分主要从通达信本地 `tdxhy.cfg` 和 `block_*.dat` 读取；ETF 成分通过 Akshare 获取最新披露持仓，仅用于 mapping，不作为行情源。

## 市场整体健康与观察报告

市场健康层独立保存主要指数的长期日线，不受板块层约 100 个交易日的保留限制。
默认观察指数共 11 个，日报按以下三组展示：

- 规模行情：沪深300 `000300`、中证500 `000905`、中证1000 `000852`、通达信微盘股 `880823`
- 科创梯队：科创50 `000688`、科创100 `000698`、科创200 `000699`
- 市场与板块：上证指数 `000001`、深证综指 `399106`、创业板指 `399006`、北证50 `899050`

本地通达信 `.day` 是主源。科创50、科创100、科创200和中证1000对应指数文件
必须使用上海市场文件，不得读取深圳同号股票文件。本地文件缺失时腾讯仅作为后备；
通达信微盘股 `880823` 禁止腾讯回退。仍无报告日同日数据的指数会在报告中明确标记缺口。

`outputs/market_health/` 下的日报标题为“A股市场观察（Lean）”，只展示指数当日/20日表现、
B20/B50/B200、涨跌家数、250日新高新低，以及一张深证综指—B50/B200双轴对照图；指数表内附带近60日迷你走势。综合健康评分、
派发压力和背离诊断仍保留在底层 Parquet 数据中，不进入精简日报。

健康度由四部分组成：

- 指数趋势结构 30%：EMA10、MA20、MA50、均线斜率和距阶段高点回撤
- 全市场宽度 30%：上涨家数/成交额、MA20/50/200上方比例、新高新低
- 派发压力 20%：核心指数跌幅不低于 `-0.2%` 且成交活跃度高于前一日，25日滚动统计
- 领导力 20%：强势/改善板块、RPS90+股票和最终信号数量

市场状态按“市场调整 → 反弹尝试 → 跟进日确认 → 确认上涨 → 上涨承压”维护。
跟进日初始口径为反弹尝试第4至第10日，核心指数至少上涨 `1.5%` 并放量，
上涨家数占比不低于55%，且市场宽度改善。阈值应在后续历史回测中继续校准。

日常刷新顺序：

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_incremental.py
& '.venv\Scripts\python.exe' scripts\refresh_groups.py
& '.venv\Scripts\python.exe' scripts\refresh_group_analysis.py
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py
& '.venv\Scripts\python.exe' scripts\generate_market_decision_report.py
& '.venv\Scripts\python.exe' scripts\analyze_final_signal_profile_industries.py
```

## 分析数据集

`refresh_analysis.py` 基于本地前复权单股日线和通达信本地财务文件生成选股分析集：

- 默认读取每只股票最近 760 个交易日用于计算。
- 输出只保留最近 460 个交易日，为 2024-11-01 起始回测额外保留约 60 日买点指标预热期。
- `RPS20/30/50/120/250` 按每日全市场横截面区间涨幅排名，映射到 `1.00-100.00`。
- 换手率用 `vipdoc/cw/gpcw*.zip` 中的最新流通股本计算，当前采用 `col239` 作为流通股本、`col238` 作为总股本。
- `qsxg_final` 的新高事件要求 `RPS50 >= 91 AND (RPS30 > 96 OR RPS20 > 96)`；备选突破要求 `RPS50 >= 84 AND (RPS30 > 91 OR RPS20 > 94)`。
- 信号表已实现强势选股 `qsxg_final` 和每日观察 `mrgc_watch_final` 两个分支，最终 `final_signal = is_base_stock AND (qsxg_final OR mrgc_watch_final)`。

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py
```

Base stock set is an ad-hoc/manual dataset. It is not calculated or rebuilt by
`refresh_analysis.py`. Run the import only when you manually provide an updated
stock list:

```powershell
& '.venv\Scripts\python.exe' scripts\import_base_stock_list.py C:\path\to\manual_base_stock_list.txt
```

After that, `refresh_analysis.py` reads `data/analysis/base_stock_set.parquet` and adds
`is_base_stock` plus `base_reason` to the signal tables. If the base file does not exist,
the signal tables keep `is_base_stock = false`. The importer only extracts 6-digit codes
from your supplied text/CSV export and tags them as `base_reason = MANUAL`.

## Market decision report

Generate the unified A-share market and sector decision HTML report from group
RPS factors, group membership data, and the latest refined stock signals:

```powershell
& '.venv\Scripts\python.exe' scripts\generate_market_decision_report.py
```

The report snapshot and HTML are written under `outputs/market_decision/`.
The main breadth, momentum-state, top-gainer, and trend-confirmation sections use
industry and concept groups only; ETFs are emitted as a separate observation list and
are not counted in the main sector breadth statistics.

`refresh_daily.py` also generates the Final Signal Profile industry report by default
after `refresh_analysis.py` has refreshed the current final-signal external profiles:

```powershell
& '.venv\Scripts\python.exe' scripts\analyze_final_signal_profile_industries.py
& '.venv\Scripts\python.exe' scripts\refresh_daily.py --skip-profile-industry-report
```

After the Activation and Pullback/Base screens are written, `refresh_daily.py` refreshes
external profiles for the newest CSVs in `outputs/activation/` and
`outputs/pullback_base/`. This covers screen stocks that are not in the current
`final_signal` set. Screen profiles reuse cache rows newer than one day by default; use
`--force-screen-profiles` to refetch every screen stock, or
`--skip-screen-profile-refresh` to skip this screen-specific pass.

The profile-industry report HTML, Markdown, and CSV details are written under
`outputs/final_signal_profile_industry_report/`.
The HTML/Markdown report is intentionally compact: it highlights priority industries
with signal expansion plus RPS improvement, cooling industries, and current cold-start
stocks. Full daily trends, latest dashboard rows, and stock flow details remain in the
CSV outputs. Expansion-style industry states require at least three current final-signal
stocks to avoid promoting single-stock moves as industry rotation.

`refresh_analysis.py` defaults to incremental mode:
- if the latest qfq trading date is unchanged but its source parquet was updated, it recalculates
  and replaces that latest date in factors/signals;
- if local qfq daily data has no date later than the current analysis table, it only refreshes
  `is_base_stock`/`base_reason` after a newer manual base list import, otherwise it no-ops;
- if new trading dates exist, it appends only those dates to factors/signals and trims back to
  the latest 460 trading days;
- after signals are ready, it refreshes external company profiles for the current
  `final_signal` set. Existing profiles newer than 30 days are read from cache, so normally
  only newly selected or expired companies make network requests.

External profile options:

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py --skip-external-profiles
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py --external-profile-refresh-days 14
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py --force-external-profiles
& '.venv\Scripts\python.exe' scripts\refresh_analysis.py --strict-external-profiles
```

External source failures are warnings by default and do not invalidate the completed local
factor/signal refresh. Use `--strict-external-profiles` when the whole command should fail
if any current profile cannot be produced.
- use `--full` when formula logic changes and you need to rebuild the whole 460-day window.

## 输出

- `data/daily_qfq/{code}.parquet`：单股日线。
- `data/metadata/stock_universe.parquet`：本地 A 股股票池，包含从通达信 `.tnf` 代码表解析的股票名称。
- `data/metadata/gbbq_events.parquet`：权息事件。
- `data/metadata/build_summary.parquet`：生成结果。
- `data/validation/tencent_validation.parquet`：腾讯财经校验记录。
- `data/groups/group_universe.parquet`：行业、概念和 ETF 的合并标的池。
- `data/groups/daily/{code}.parquet`：每个板块或 ETF 最近 100 个交易日行情。
- `data/groups/group_members.parquet`：板块/ETF 到成分股的 mapping。
- `data/groups/group_refresh_summary.parquet`：板块/ETF 增量刷新记录。
- `data/groups/group_daily_factors.parquet`：板块/ETF 最近 30 个交易日 RPS 分析因子。
- `data/groups/latest_group_factors.parquet`：最新交易日板块/ETF RPS 分析因子。
- `data/groups/group_analysis_summary.parquet`：板块/ETF RPS 分析数据生成摘要。
- `data/metadata/latest_share_capital.parquet`：从本地财务文件解析的最新总股本、流通股本和 `CAPITAL`。
- `data/analysis/stock_daily_factors.parquet`：全市场最近 460 个交易日分析因子。
- `data/analysis/stock_daily_signals.parquet`：全市场最近 460 个交易日选股信号。
- `data/analysis/latest_factors.parquet`：最新交易日分析因子。
- `data/analysis/latest_signals.parquet`：最新交易日选股信号。
- `data/analysis/analysis_build_summary.parquet`：分析集生成摘要。

单股字段包括原始 OHLC、前复权 OHLC、`amount`、`volume`、权息文件时间和更新时间。策略默认使用 `qfq_open/qfq_high/qfq_low/qfq_close`。

股票名称不重复写入单股日线文件，统一保存在 `stock_universe.parquet`：

- `code`
- `market`
- `name`
- `day_file`
- `name_source`

## Company Analysis Template reports

Company moat/rarity analysis reports are stored in `data/company_analysis/reports/`.
The default company pool is `data/company_analysis/company_list.csv`.

Refresh or create due reports:

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_company_analysis.py
```

Force refresh all reports:

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_company_analysis.py --force
```

Print reports that are missing or older than 21 days:

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_company_analysis.py --due-only
```

## External company classification for final signals

`refresh_external_company_profiles.py` builds an external company profile for the current
`final_signal` stock set without using Tongdaxin group classification:

- Eastmoney F10 Core Conception supplies the industry hierarchy, precise concepts, main
  business, industry background, and core-competence text.
- Tonghuashun company operations supplies main business, product types, product names, and
  business scope.
- A deterministic, source-grounded template generates a one-to-two-sentence market
  impression. It does not add products or customers that are absent from the source fields.

```powershell
& '.venv\Scripts\python.exe' scripts\refresh_external_company_profiles.py
& '.venv\Scripts\python.exe' scripts\refresh_external_company_profiles.py --limit 5 --force
```

Outputs:

- `data/company_analysis/external_profiles_cache.parquet`: reusable per-company cache.
- `data/company_analysis/final_signal_external_profiles.parquet`: current final-signal set.
- `data/company_analysis/final_signal_external_profiles.csv`: Excel-friendly current output.
- `data/company_analysis/external_profiles_summary.parquet`: refresh counts and freshness.

The report generator follows the saved Company Analysis Template: business and
revenue mix, domestic/overseas mix, moat/rarity, growth drivers, peer position,
market-share checklist, highlights, risks, and final rarity rating. It uses the
Eastmoney F10 business-analysis endpoint first, Tencent Finance quote data as a
basic fallback, plus local Tongdaxin group and latest signal data. Use
`--refresh-days` to change the freshness threshold; the default is 21 days.
