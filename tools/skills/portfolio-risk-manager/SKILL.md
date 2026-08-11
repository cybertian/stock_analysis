---
name: portfolio-risk-manager
description: Use when managing the user's local portfolio workflow in C:/Users/cyber/Documents/stock_agent, including recording buys/sells/clear-outs/cash syncs, reading current portfolio state, running intraday risk snapshots, sending WeCom alerts, checking the Windows scheduled monitor, analyzing behavior and drawdowns, producing rebalance suggestions, and generating portfolio review reports.
---

# Portfolio Risk Manager

Use this skill for the user's local portfolio management, intraday risk monitoring,
trade journal, rebalance, and review workflow in:

`C:/Users/cyber/Documents/stock_agent`

This skill is a workflow guide. The implementation lives in the repository. Do not
recreate separate portfolio state elsewhere.

## Core Files

- Portfolio state and trade journal:
  `data/portfolio/portfolio_state.json`
- Alert dedupe/cooldown state:
  `data/portfolio/portfolio_alert_state.json`
- Risk monitor module:
  `src/portfolio_monitor.py`
- CLI entrypoint:
  `scripts/portfolio_risk_monitor.py`
- Scheduled-task runner:
  `scripts/run_portfolio_risk_monitor_task.ps1`
- Scheduled-task installer:
  `scripts/install_portfolio_risk_monitor_task.ps1`
- Scheduled-task uninstaller:
  `scripts/uninstall_portfolio_risk_monitor_task.ps1`
- Task logs:
  `data/portfolio/portfolio_monitor_task.out.log`
  `data/portfolio/portfolio_monitor_task.err.log`

Use the workspace Python:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py ...
```

## Safety Boundaries

- Never place trades automatically. This system only records, analyzes, alerts, and
  suggests actions.
- Never overwrite or delete historical transactions. Append correction/sync records
  instead.
- Never print or expose the WeCom webhook key. It is read from `.env` as
  `WECOM_WEBHOOK`.
- Do not infer a missing transaction when a position mismatch is found. Ask the user
  or create an explicit `position_sync`/`cash_sync` only when the user supplied the
  brokerage screenshot or account values.
- Treat advice as risk-management guidance, not an order.

## Start Here

1. Work from `C:/Users/cyber/Documents/stock_agent`.
2. Read `data/portfolio/portfolio_state.json` before making any portfolio update.
3. For any buy/sell/clear-out request, use the CLI unless code changes are needed.
4. After changing portfolio state, run `list --json` to verify.
5. For risk snapshots, run `snapshot --force`; add `--send` only when the user asks
   to send a WeCom message.
6. For code changes, run the relevant unit tests:
   `& '.venv\Scripts\python.exe' -m unittest tests.test_portfolio_monitor tests.test_realtime_quotes`

## Common Commands

List current positions:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json list --json
```

Append a buy or sell:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json trade --date 2026-07-10 --code 000703 --name 恒逸石化 --side sell --price 13.84 --quantity 1700 --amount 23528 --note 今日全部卖出
```

Set/sync cash from a brokerage screenshot:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json cash --cash 24559.65 --note 截图校准
```

Set/sync one position from a brokerage screenshot:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json position --code 688331 --name 荣昌生物 --quantity 800 --cost-price 124.041 --market sh --theme 医药 --note 截图校准
```

Set an explicit stop price used by projected-loss risk sizing:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py stop --code 688331 --stop-price 120 --note 更新交易计划
```

Acknowledge all active critical alerts to suppress reminder messages:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py ack --all-critical
```

Run one local risk snapshot without sending:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json snapshot --force
```

Run one risk snapshot and send due WeCom alerts:

```powershell
& '.venv\Scripts\python.exe' scripts\portfolio_risk_monitor.py --state data\portfolio\portfolio_state.json snapshot --force --send
```

Install/start Windows scheduled monitor:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_portfolio_risk_monitor_task.ps1 -IntervalSeconds 60 -StartNow
```

Uninstall/stop Windows scheduled monitor:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_portfolio_risk_monitor_task.ps1 -StopRunningProcess
```

## Trade Update Protocol

When the user says they bought, sold, or cleared a holding:

1. Read current state with `list --json`.
2. Normalize the date:
   - If the user says "today", use the current Asia/Shanghai date.
   - If the user gives only month/day, infer the current year and state the date used.
3. Normalize the side:
   - `买入` => `buy`
   - `卖出`/`清仓`/`全部卖出` => `sell`
4. For "全部卖出", sell the current `quantity` from state unless the user supplies a
   different quantity.
5. Amount defaults to `price * quantity` when not supplied.
6. Fees default to `0` unless the user gives actual fees.
7. Append the trade via CLI; do not edit transaction history by hand.
8. Verify with `list --json`.
9. Summarize updated cash, remaining quantity, and approximate realized P/L when cost
   is available.

If the update comes from a brokerage screenshot:

- Use the screenshot values as the account source of truth.
- Sync cash and position quantities/costs explicitly.
- Preserve historical trades; add sync events instead of rewriting old records.

## Risk Definitions

The monitor uses:

- Tencent realtime quote data for current price, open, high, low, previous close,
  amount, and turnover when available.
- Local Tongdaxin qfq daily data under `data/daily_qfq/{code}.parquet` for historical
  short-term return and volatility calculations.
- Current portfolio state from `data/portfolio/portfolio_state.json`.

Definitions:

- Current asset = cash + current market value of active positions.
- Exposure = active position market value / current asset.
- Previous-close asset = baseline stored in `risk_context.prev_close_asset` or cash
  plus previous-close values when initialized.
- Account intraday high = max stored/current asset during the current baseline date.
- Account high pullback = `(intraday_high_asset - current_asset) / prev_close_asset`.
- Single-position day loss contribution = `max(0, -day_pnl) / prev_close_asset`.
- Cost P/L = `current_price / cost_price - 1`.
- Short-term return uses realtime current price adjusted to local qfq scale against
  the close N trading days ago.
- Theme exposure sums `theme` values from active positions.
- During trading hours, every active position must have a complete quote no older
  than `120` seconds. Otherwise the monitor freezes all portfolio risk state and
  sends only a quote-chain error.
- Projected stop loss is `(cost price - stop price) * quantity`. An explicit
  `stop_price` is preferred; otherwise the cost-loss sell line (`-7%`) is used.
- Rapid rise requires a `5`-minute return near `3%` or a `10`-minute return near
  `5%`, plus recent five-minute traded amount at least `1.5x` the prior five minutes.

Known limitation:

- The scheduled task currently uses weekday triggers. It does not have a formal A-share
  holiday calendar. On exchange holidays that fall on weekdays, the process may run
  but realtime quote data may be stale or unavailable.

## Default Risk Rules

Account-level:

- Profit watch: account > previous close by `2.5%`.
- Profit reduce check: account > previous close by `3.5%`.
- Must reduce check: account > previous close by `4.0%`.
- Intraday high pullback watch: `1.2%` of previous-close asset.
- Intraday high pullback critical: `2.0%` of previous-close asset.
- Account loss watch: `-1.2%`.
- Account loss reduce: `-2.0%`.
- Account hard stop: `-3.0%`.
- Full-position watch: exposure > `90%`.
- Full-position critical: exposure > `97%`.

Position-level:

- Cost loss watch: `-4%`.
- Cost loss decision line: `-5%`.
- Cost loss sell line: `-7%`.
- Single-stock day loss contribution watch: `0.7%` of account.
- Single-stock day loss contribution critical: `1.0%` of account.
- Single-stock weight watch: `30%`.
- Single-stock weight critical: `35%`.
- Short-term return watch: `20%` over 6 trading days.
- Short-term return critical: `30%` over 6 trading days.
- Projected stop-loss risk watch: `1.5%` of account.
- Projected stop-loss risk critical: `2.0%` of account.
- Rapid rise: `5m +3%` or `10m +5%`, with `1.5x` amount acceleration.
- Pullback from intraday high: `3%`.
- High-volatility position: ADR20 >= `6%`, weight `20%` watch and `25%` critical.

Theme-level:

- Theme exposure watch: `60%`.
- Theme exposure critical: `70%`.

Alert lifecycle:

- Send when a risk first enters or escalates.
- Send one recovery message when the risk condition disappears.
- Send ordinary static risks at most once per trading date.
- Repeat unacknowledged critical alerts every `15` minutes.
- Acknowledged critical alerts remain active but do not repeat unless they escalate.

## Rebalance Workflow

When asked for rebalance suggestions:

1. Read current positions and run a fresh snapshot.
2. Calculate current weights, theme weights, cash ratio, cost P/L, day P/L
   contribution, short-term return, ADR20, and pullback from intraday high.
3. Classify each position:
   - Protect profit: large short-term gain or intraday account profit trigger.
   - Cut risk: cost stop, large day loss contribution, or weak behavior.
   - Concentration risk: single-name or theme weight above threshold.
   - Hold/core: no hard trigger and acceptable weight.
4. Suggest actions in this order:
   - Stop new buys when account is in loss-control or high-exposure state.
   - Reduce positions violating hard risk thresholds first.
   - Reduce high-volatility or over-concentrated names next.
   - Preserve cash buffer, normally at least `10%-20%`, unless the user specifies a
     different target.
5. Be explicit that these are suggested actions only.

## Report Workflow

For a daily or intraday portfolio report, include:

- Account summary: current asset, cash, exposure, account return, intraday high
  pullback.
- Position table: code/name, quantity, price, cost, market value, weight, cost P/L,
  day P/L, day loss contribution, short-term return.
- Triggered alerts grouped by severity.
- Rebalance/defense suggestions.
- Behavior notes:
  - missed profit protection,
  - delayed stop loss,
  - chasing strength,
  - over-concentration,
  - failure to keep cash buffer.
- Data caveats: realtime quote source, local qfq source, holiday limitation, no
  automatic order execution.

For a weekly review, also summarize:

- realized trades from `transactions`,
- largest positive and negative contributors,
- repeated rule violations,
- whether alerts were acted on,
- what rule should be tightened or relaxed.

## WeCom Notifications

- Use `.env` key `WECOM_WEBHOOK`.
- Never display the webhook URL or key.
- Use `snapshot --force --send` for a one-off manual test.
- Alert lifecycle, active state, acknowledgement, and send history are stored in
  `data/portfolio/portfolio_alert_state.json`.
- If the user asks why no alert arrived:
  1. Check task state.
  2. Check task logs.
  3. Check whether current time is inside the trading window.
  4. Check alert cooldown state.
  5. Run `snapshot --force` without send to inspect current triggers.
  6. Run `snapshot --force --send` only when the user wants a test message.

## Scheduled Monitor Operations

The Windows task name is:

`StockAgentPortfolioRiskMonitor`

It starts at logon and on weekdays at `09:25` and `12:55`. The runner prevents
duplicate monitor instances. The monitor itself only fetches quotes and sends alerts
inside:

- `09:30-11:30`
- `13:00-15:00`

Check task status:

```powershell
Get-ScheduledTask -TaskName StockAgentPortfolioRiskMonitor
```

If normal permissions cannot see the task, query from an elevated PowerShell. The
install script may require UAC/admin approval.

## Troubleshooting

If realtime quotes fail:

- Check network availability.
- Check `src/realtime_quotes.py` behavior.
- Run a one-off snapshot with `--force`.
- Disclose when current prices are fallback/stale.

If account values look wrong:

- Read the latest transactions.
- Verify current positions with `list --json`.
- Compare against the latest brokerage screenshot.
- Use `cash` and `position` sync commands; do not rewrite history.

If scheduled monitor is not running:

- Check `data/portfolio/portfolio_monitor_task.out.log`.
- Check `data/portfolio/portfolio_monitor_task.err.log`.
- Reinstall with `scripts/install_portfolio_risk_monitor_task.ps1`.
- If access is denied, rerun from elevated PowerShell/UAC.

## Response Style

Be direct and operational. For updates, state exactly what changed in the state file:

- trade date,
- code/name,
- side,
- price,
- quantity,
- amount,
- updated cash,
- remaining quantity,
- approximate realized P/L when possible.

For risk/rebalance/report answers, lead with the highest-priority risk or action,
then show the calculation basis. Keep psychological notes tied to concrete rule
violations instead of vague commentary.
