# A股日K分析终端

本地 Web app，直接读取 `stock_agent/data` 下的 Parquet 数据，用于股票池浏览、技术筛选和日 K 线分析。

## 启动

```powershell
cd C:\Users\cyber\Documents\stock_agent
& '.venv\Scripts\python.exe' stock_analysis_app\app.py 8765
```

打开：

```text
http://127.0.0.1:8765
```

## 当前功能

- 股票池看板：最终信号、全市场、自定义股票池。
- 股票池管理：新建、改名、批量导入 6 位代码、删除。
- 技术筛选：RPS 阈值、最终信号、信号来源、MA50/MA200 过滤。
- K 线详情：qfq 日 K、MA9/21/50/200、1-3 个 AVWAP、成交量模式、MACD、RPS30/50/120/250。
- 独立图表页：点击表格股票后进入 `/chart.html` 全屏图表。
- 图表交互：鼠标滚轮缩放日期区间，拖拽横向平移，悬停显示十字光标和数据框，双击复位，上下方向键在当前股票池内切换股票。

## 数据口径

- 日线来源：`data/daily_qfq/{code}.parquet`
- 最新信号：`data/analysis/latest_signals.parquet`
- 历史 RPS：`data/analysis/stock_daily_factors.parquet`
- 市场决策报告：`outputs/market_decision/*_report/*.html`

价格、均线、MACD 和 K 线使用前复权 `qfq_*` 字段。AVWAP 使用：

```text
cumsum(amount * qfq_close / raw_close) / cumsum(volume * 100)
```
