const pageParams = new URLSearchParams(location.search);
const CARD_RANGES = new Set([30, 60, 120, 250]);
const initialActiveWatchlist = pageParams.get("watchlist") || "final";
const initialCardRange = CARD_RANGES.has(Number(pageParams.get("range"))) ? Number(pageParams.get("range")) : 60;
const initialSectorReport = ["market-decision", "profile-industry"].includes(pageParams.get("report"))
  ? pageParams.get("report")
  : "market-decision";
const initialView = ["watchlists", "sector-analysis", "index-strength"].includes(pageParams.get("view"))
  ? pageParams.get("view")
  : "watchlists";
const state = {
  watchlists: [],
  activeWatchlist: initialActiveWatchlist,
  stockPoolStyle: initialActiveWatchlist === "all" ? "table" : pageParams.get("style") === "cards" ? "cards" : "table",
  stockCardRange: initialCardRange,
  rows: [],
  selectedCode: pageParams.get("code"),
  sort: pageParams.get("sort") || "signal_score",
  direction: pageParams.get("direction") === "asc" ? "asc" : "desc",
  includeWeakObservation: pageParams.get("include_watch") === "1",
  screenTier: pageParams.get("tier") || ((pageParams.get("watchlist") || "final") === "pullback-base" ? "primary" : ""),
  screenSource: pageParams.get("source") || "all",
  page: Math.max(1, Number(pageParams.get("page")) || 1),
  pageSize: 200,
  anchors: [],
  chart: null,
  activeView: initialView,
  sectorReports: {
    "market-decision": null,
    "profile-industry": null,
  },
  sectorReportsLoaded: false,
  activeSectorReport: initialSectorReport,
  indexStrengthReport: null,
  indexStrengthLoaded: false,
  contextStock: null,
  monitorStock: null,
  rowLongPress: null,
  suppressNextRowClick: false,
  autoRefreshTimer: null,
  autoRefreshInFlight: false,
};

const sectorReportConfig = {
  "market-decision": {
    api: "/api/reports/market-decision",
    empty: "暂无可用的A股市场与板块决策报告",
    loading: "正在读取最新A股市场与板块决策报告...",
    title: "A股市场与板块决策报告",
  },
  "profile-industry": {
    api: "/api/reports/profile-industry",
    empty: "暂无可用的Final Signal行业变化报告",
    loading: "正在读取最新Final Signal行业变化报告...",
    title: "Final Signal Profile 行业变化报告",
  },
};

const SORT_FIELDS = new Set(["change_pct", "industry", "setup_score", "setup_event_date", "setup_age_days", "adr5", "adr10", "adr20", "rps_20", "rps_30", "rps_50", "rps_120", "rps_250"]);
const MONITOR_LINE_KEYS = ["ema9", "ema21", "avwap"];
const MONITOR_LINE_LABELS = { ema9: "EMA9", ema21: "EMA21", avwap: "AVWAP" };
const AUTO_REFRESH_INTERVAL_MS = 45_000;
const AUTO_REFRESH_RECHECK_MS = 60_000;
const CHINA_TIME_FORMATTER = new Intl.DateTimeFormat("en-US", {
  timeZone: "Asia/Shanghai",
  weekday: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const $ = (id) => document.getElementById(id);
const fmt = (v, d = 2) => v === null || v === undefined || Number.isNaN(Number(v)) ? "--" : Number(v).toFixed(d);
const fmtAdr = (v) => {
  const value = fmt(v);
  return value === "--" ? "--" : `${value}%`;
};
const fmtPct = (v, d = 2) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(d)}%`;
};
const pctClass = (v) => Number(v) >= 0 ? "up" : "down";
const displayPrice = (row) => row.effective_price ?? row.realtime_price ?? row.qfq_close;
const displayChange = (row) => row.effective_change_pct ?? row.realtime_change_pct ?? row.change_pct;
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[char]));

function sparklineHtml(rawValues) {
  const values = Array.isArray(rawValues)
    ? rawValues.map(Number).filter(Number.isFinite).slice(-60)
    : [];
  if (values.length < 2) {
    return '<span class="sparkline-empty" aria-label="暂无60日走势">--</span>';
  }

  const width = 116;
  const height = 34;
  const padding = 2;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const spread = max - min || Math.max(Math.abs(max) * 0.02, 1);
  const x = (index) => padding + index * (width - padding * 2) / (values.length - 1);
  const y = (value) => padding + (max - value) * (height - padding * 2) / spread;
  const points = values.map((value, index) => `${x(index).toFixed(2)},${y(value).toFixed(2)}`).join(" ");
  const returnPct = values[0] ? (values.at(-1) / values[0] - 1) * 100 : 0;
  const trendClass = returnPct > 0.05 ? "up" : returnPct < -0.05 ? "down" : "flat";
  const label = `60日走势 ${fmt(values[0])} 至 ${fmt(values.at(-1))}，区间涨跌 ${fmtPct(returnPct)}`;
  const startY = y(values[0]).toFixed(2);
  const endX = x(values.length - 1).toFixed(2);
  const endY = y(values.at(-1)).toFixed(2);
  return `
    <svg class="sparkline sparkline-${trendClass}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${label}">
      <title>${label}</title>
      <line class="sparkline-baseline" x1="${padding}" y1="${startY}" x2="${width - padding}" y2="${startY}"></line>
      <polyline class="sparkline-line" points="${points}"></polyline>
      <circle class="sparkline-end" cx="${endX}" cy="${endY}" r="1.8"></circle>
    </svg>`;
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求失败");
  return data;
}

async function init() {
  bindEvents();
  await Promise.all([loadStatus(), loadWatchlists()]);
  await activateView(state.activeView);
  syncAutoRefresh();
}

function bindEvents() {
  document.querySelectorAll(".nav-btn[data-view]").forEach((button) => {
    button.addEventListener("click", () => activateView(button.dataset.view));
  });
  $("refreshBtn").addEventListener("click", loadSignals);
  $("refreshIndexStrengthBtn").addEventListener("click", () => loadIndexStrength(true));
  $("weakObservationToggle").addEventListener("change", () => {
    state.includeWeakObservation = $("weakObservationToggle").checked;
    state.page = 1;
    syncListUrl();
    loadSignals();
  });
  $("screenTierFilter").addEventListener("change", () => {
    state.screenTier = $("screenTierFilter").value;
    state.page = 1;
    state.selectedCode = null;
    loadSignals();
  });
  $("screenSourceFilter").addEventListener("change", () => {
    state.screenSource = $("screenSourceFilter").value;
    state.page = 1;
    state.selectedCode = null;
    loadSignals();
  });
  $("tableStyleBtn").addEventListener("click", () => setStockPoolStyle("table"));
  $("cardStyleBtn").addEventListener("click", () => setStockPoolStyle("cards"));
  document.querySelectorAll("#cardRangeControl button[data-card-range]").forEach((button) => {
    button.addEventListener("click", () => setStockCardRange(Number(button.dataset.cardRange)));
  });
  $("openSortBtn").addEventListener("click", openSortDialog);
  $("newWatchlistBtn").addEventListener("click", newWatchlist);
  $("manageWatchlistBtn").addEventListener("click", openWatchlistDialog);
  $("saveWatchlistBtn").addEventListener("click", saveWatchlist);
  $("deleteWatchlistBtn").addEventListener("click", deleteWatchlist);
  $("saveMonitorBtn").addEventListener("click", saveMonitorDialog);
  $("monitorEnabledInput").addEventListener("change", syncMonitorDialogEnabled);
  $("removeFromWatchlistBtn").addEventListener("click", removeContextStockFromWatchlist);
  $("stockContextMenu").addEventListener("click", (event) => event.stopPropagation());
  $("firstPageBtn").addEventListener("click", () => setPage(1));
  $("prevPageBtn").addEventListener("click", () => setPage(state.page - 1));
  $("nextPageBtn").addEventListener("click", () => setPage(state.page + 1));
  $("lastPageBtn").addEventListener("click", () => setPage(totalPages()));
  $("applySortBtn").addEventListener("click", applySortFromDialog);
  document.querySelectorAll(".report-tab[data-report]").forEach((button) => {
    button.addEventListener("click", () => {
      state.activeSectorReport = button.dataset.report;
      renderSectorReport();
    });
  });
  $("applyAnchorsBtn").addEventListener("click", () => {
    state.anchors = parseCodesOrDates($("anchorInput").value);
    if (state.selectedCode) loadChart(state.selectedCode);
  });
  $("searchInput").addEventListener("input", debounce(searchStocks, 180));
  document.addEventListener("click", hideStockContextMenu);
  document.querySelectorAll("th[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      const sort = th.dataset.sort;
      const direction = state.sort === sort && state.direction === "desc" ? "asc" : "desc";
      setSort(sort, direction);
    });
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hideStockContextMenu();
    if (event.key === "ArrowDown") selectNeighbor(1);
    if (event.key === "ArrowUp") selectNeighbor(-1);
  });
  document.addEventListener("visibilitychange", syncAutoRefresh);
  window.addEventListener("focus", syncAutoRefresh);
  $("chartCanvas").addEventListener("wheel", (event) => {
    event.preventDefault();
    selectNeighbor(event.deltaY > 0 ? 1 : -1);
  }, { passive: false });
  $("chartCanvas").addEventListener("mousemove", showTooltip);
  $("chartCanvas").addEventListener("mouseleave", () => $("tooltip").classList.add("hidden"));
  window.addEventListener("resize", () => drawChart());
}

async function activateView(view) {
  if (view === "settings") return;
  if (!["watchlists", "sector-analysis", "index-strength"].includes(view)) view = "watchlists";

  state.activeView = view;
  $("stockPoolView").classList.toggle("hidden", view !== "watchlists");
  $("sectorAnalysisView").classList.toggle("hidden", view !== "sector-analysis");
  $("indexStrengthView").classList.toggle("hidden", view !== "index-strength");
  document.body.classList.toggle("sector-view-active", view === "sector-analysis");
  document.body.classList.toggle("index-view-active", view === "index-strength");
  document.querySelectorAll(".nav-btn[data-view]").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === view);
  });
  syncViewUrl();
  if (view === "watchlists") await loadSignals();
  if (view === "sector-analysis") await loadSectorReports();
  if (view === "index-strength") await loadIndexStrength();
  syncAutoRefresh();
}

function syncViewUrl() {
  const next = new URL(location.href);
  if (state.activeView === "watchlists") next.searchParams.delete("view");
  else next.searchParams.set("view", state.activeView);
  history.replaceState(null, "", next);
}

async function loadSectorReports() {
  if (state.sectorReportsLoaded) {
    renderSectorReport();
    return;
  }
  $("sectorReportLoading").classList.remove("hidden");
  $("sectorReportLoading").textContent = "正在读取板块分析报告...";
  $("sectorReportEmpty").classList.add("hidden");
  $("sectorReportFrame").classList.add("hidden");
  try {
    const entries = await Promise.all(
      Object.entries(sectorReportConfig).map(async ([key, config]) => {
        const data = await api(config.api);
        return [key, data.report];
      })
    );
    state.sectorReports = Object.fromEntries(entries);
    state.sectorReportsLoaded = true;
    renderSectorReport();
  } catch (error) {
    $("sectorReportLoading").classList.add("hidden");
    $("sectorReportEmpty").textContent = error.message;
    $("sectorReportEmpty").classList.remove("hidden");
  }
}

function renderSectorReport() {
  const key = state.activeSectorReport;
  const config = sectorReportConfig[key];
  const report = state.sectorReports[key];
  document.querySelectorAll(".report-tab[data-report]").forEach((button) => {
    const active = button.dataset.report === key;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  });
  if (!state.sectorReportsLoaded) {
    $("sectorReportLoading").textContent = config.loading;
    $("sectorReportLoading").classList.remove("hidden");
    $("sectorReportEmpty").classList.add("hidden");
    $("sectorReportFrame").classList.add("hidden");
    return;
  }
  $("sectorReportLoading").classList.add("hidden");
  $("sectorReportDate").textContent = report ? `报告日期 ${report.date}` : "报告日期 --";
  $("sectorReportFrame").title = config.title;
  if (!report) {
    $("sectorReportFrame").classList.add("hidden");
    $("sectorReportEmpty").textContent = config.empty;
    $("sectorReportEmpty").classList.remove("hidden");
    return;
  }
  $("sectorReportEmpty").classList.add("hidden");
  $("sectorReportFrame").src = report.url;
  $("sectorReportFrame").classList.remove("hidden");
}

async function loadIndexStrength(force = false) {
  if (state.indexStrengthLoaded && !force) {
    renderIndexStrength();
    return;
  }
  $("indexStrengthLoading").classList.remove("hidden");
  $("indexStrengthLoading").textContent = "正在读取最新市场观察报告...";
  $("indexStrengthEmpty").classList.add("hidden");
  $("indexStrengthFrame").classList.add("hidden");
  try {
    const data = await api("/api/reports/market-health");
    state.indexStrengthReport = data.report || null;
    state.indexStrengthLoaded = true;
    $("indexStrengthDate").textContent = state.indexStrengthReport ? `报告日期 ${state.indexStrengthReport.date}` : "报告日期 --";
    renderIndexStrength();
  } catch (error) {
    $("indexStrengthLoading").classList.add("hidden");
    $("indexStrengthDate").textContent = "报告日期 --";
    $("indexStrengthEmpty").textContent = error.message;
    $("indexStrengthEmpty").classList.remove("hidden");
  }
}

function renderIndexStrength() {
  $("indexStrengthLoading").classList.add("hidden");
  const report = state.indexStrengthReport;
  const frame = $("indexStrengthFrame");
  if (!report) {
    frame.classList.add("hidden");
    $("indexStrengthEmpty").textContent = "暂无可用市场观察报告";
    $("indexStrengthEmpty").classList.remove("hidden");
    return;
  }
  $("indexStrengthEmpty").classList.add("hidden");
  const version = encodeURIComponent(report.modified_at || report.date || "latest");
  frame.src = `${report.url}?v=${version}`;
  frame.classList.remove("hidden");
}

async function loadStatus() {
  const data = await api("/api/meta/status");
  $("latestDate").textContent = `交易日 ${data.latest_date}`;
  $("stockCount").textContent = `股票 ${data.stock_count}`;
  $("finalCount").textContent = `最终信号 ${data.final_signal_count}`;
}

async function loadWatchlists() {
  const data = await api("/api/watchlists");
  state.watchlists = data.rows;
  renderWatchlists();
}

function renderWatchlists() {
  const wrap = $("watchlistList");
  wrap.innerHTML = "";
  const items = [
    { id: "final", name: "最终信号", system: true, count: "" },
    { id: "activation", name: "启动触发", system: true, count: "" },
    { id: "pullback-base", name: "回踩整理", system: true, count: "" },
    { id: "vcp", name: "VCP选股", system: true, count: "" },
    { id: "all", name: "全市场", system: true, count: "" },
    ...state.watchlists.filter((item) => item.id !== "final").map((item) => ({ ...item, id: `custom:${item.id}` })),
  ];
  for (const item of items) {
    const btn = document.createElement("button");
    btn.className = `watch-item ${state.activeWatchlist === item.id ? "active" : ""}`;
    const monitorCount = item.monitor_enabled_codes?.length;
    const countText = monitorCount !== undefined ? `${item.codes?.length || 0}/${monitorCount}` : (item.codes?.length || "");
    btn.innerHTML = `<strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(countText)}</small>`;
    btn.addEventListener("click", () => {
      state.activeWatchlist = item.id;
      state.selectedCode = null;
      state.page = 1;
      state.screenTier = item.id === "pullback-base" ? "primary" : "";
      state.screenSource = "all";
      const nextSort = defaultSortForWatchlist(item.id);
      state.sort = nextSort.sort;
      state.direction = nextSort.direction;
      renderWatchlists();
      loadSignals();
    });
    wrap.appendChild(btn);
  }
}

function chinaTimeParts(date = new Date()) {
  return Object.fromEntries(CHINA_TIME_FORMATTER.formatToParts(date).map((part) => [part.type, part.value]));
}

function isChinaMarketOpen(date = new Date()) {
  const parts = chinaTimeParts(date);
  if (["Sat", "Sun"].includes(parts.weekday)) return false;
  const hour = Number(parts.hour) % 24;
  const minute = Number(parts.minute);
  const marketMinute = hour * 60 + minute;
  const morning = marketMinute >= 9 * 60 + 15 && marketMinute <= 11 * 60 + 30;
  const afternoon = marketMinute >= 13 * 60 && marketMinute <= 15 * 60 + 5;
  return morning || afternoon;
}

function stopAutoRefresh() {
  if (state.autoRefreshTimer) {
    window.clearTimeout(state.autoRefreshTimer);
    state.autoRefreshTimer = null;
  }
}

function scheduleAutoRefresh(delayMs) {
  stopAutoRefresh();
  state.autoRefreshTimer = window.setTimeout(runAutoRefresh, delayMs);
}

function syncAutoRefresh() {
  stopAutoRefresh();
  if (document.visibilityState !== "visible") return;
  if (state.activeView !== "watchlists") return;
  scheduleAutoRefresh(isChinaMarketOpen() ? AUTO_REFRESH_INTERVAL_MS : AUTO_REFRESH_RECHECK_MS);
}

async function runAutoRefresh() {
  if (document.visibilityState !== "visible" || state.activeView !== "watchlists") {
    syncAutoRefresh();
    return;
  }
  if (!isChinaMarketOpen()) {
    syncAutoRefresh();
    return;
  }
  if (state.autoRefreshInFlight) {
    scheduleAutoRefresh(AUTO_REFRESH_INTERVAL_MS);
    return;
  }
  state.autoRefreshInFlight = true;
  try {
    await loadSignals({ auto: true });
  } catch (error) {
    console.error(error);
  } finally {
    state.autoRefreshInFlight = false;
    syncAutoRefresh();
  }
}

async function loadSignals(options = {}) {
  if (state.activeWatchlist === "all") {
    state.stockPoolStyle = "table";
    state.selectedCode = null;
  }
  const params = new URLSearchParams({ watchlist: state.activeWatchlist, sort: state.sort, direction: state.direction });
  params.set("sparkline_limit", String(state.stockCardRange));
  if (state.stockPoolStyle === "cards" && state.activeWatchlist !== "all") params.set("include_sparkline", "1");
  if (state.activeWatchlist === "activation" && state.includeWeakObservation) params.set("include_watch", "1");
  if (state.activeWatchlist === "pullback-base" && state.screenTier) params.set("tier", state.screenTier);
  if (["activation", "pullback-base"].includes(state.activeWatchlist) && state.screenSource !== "all") params.set("source", state.screenSource);
  $("weakObservationToggleWrap").classList.toggle("hidden", state.activeWatchlist !== "activation");
  $("screenTierFilterWrap").classList.toggle("hidden", state.activeWatchlist !== "pullback-base");
  $("screenSourceFilterWrap").classList.toggle("hidden", !["activation", "pullback-base"].includes(state.activeWatchlist));
  $("weakObservationToggle").checked = state.includeWeakObservation;
  $("screenTierFilter").value = state.screenTier || "primary";
  syncSourceFilterOptions();
  syncStockPoolStyle();
  const data = await api(`/api/signals/latest?${params}`);
  state.rows = data.rows;
  renderScreenHealth(data.screen);
  const live = data.realtime?.active && data.realtime?.quote_count
    ? ` · 盘中 ${data.realtime.quote_count}/${data.realtime.universe_count}`
    : "";
  $("tableTitle").textContent = `${activeWatchlistName()} · ${data.count}${live}`;
  updateSortButton();
  if (state.activeWatchlist === "all") {
    clampPage();
    state.selectedCode = null;
  } else if (state.selectedCode && state.rows.some((row) => row.code === state.selectedCode)) {
    state.page = pageForCode(state.selectedCode);
  } else {
    clampPage();
    state.selectedCode = currentPageRows()[0]?.code || null;
  }
  renderTable();
  syncListUrl();
  if (state.selectedCode && state.activeWatchlist !== "all") await loadChart(state.selectedCode);
  if (!options?.auto) scrollSelectedRowIntoView();
}

function defaultSortForWatchlist(watchlist = state.activeWatchlist) {
  if (watchlist === "activation") return { sort: "activation_rank", direction: "asc" };
  if (watchlist === "pullback-base") return { sort: "setup_rank", direction: "asc" };
  return { sort: "signal_score", direction: "desc" };
}

function syncSourceFilterOptions() {
  const select = $("screenSourceFilter");
  const options = state.activeWatchlist === "activation"
    ? [["all", "全部"], ["gap_up", "Gap Up"], ["cold_start", "Cold Start"]]
    : state.activeWatchlist === "pullback-base"
    ? [["all", "全部"], ["ema_pullback", "EMA"], ["ma_pullback", "MA"], ["vcp", "VCP"]]
    : [["all", "全部"]];
  select.innerHTML = options.map(([value, label]) => `<option value="${value}">${label}</option>`).join("");
  select.value = options.some(([value]) => value === state.screenSource) ? state.screenSource : "all";
  state.screenSource = select.value;
}

function renderScreenHealth(screen) {
  const banner = $("screenHealthBanner");
  if (!screen || !["activation", "pullback-base", "vcp"].includes(state.activeWatchlist)) {
    banner.className = "screen-health hidden";
    banner.textContent = "";
    return;
  }
  const active = (screen.active_sources || []).join(" / ") || "未记录";
  const disabled = (screen.disabled_sources || []).join(" / ");
  const partial = Object.entries(screen.source_status || {})
    .filter(([, value]) => value?.status === "degraded")
    .map(([key, value]) => `${key}仅${(value.active_engines || []).join("+") || "部分功能"}`)
    .join(" / ");
  const degraded = !["ok", "legacy"].includes(screen.status);
  banner.className = `screen-health${degraded ? " degraded" : ""}`;
  banner.textContent = `Screen v${screen.screen_version || "?"} · 日期 ${screen.as_of_date || "--"} · 运行 ${active}${disabled ? ` · 未运行 ${disabled}` : ""}${partial ? ` · 部分降级 ${partial}` : ""}${degraded ? " · 当前为降级结果" : ""}`;
}

function setStockPoolStyle(style) {
  if (state.activeWatchlist === "all") {
    state.stockPoolStyle = "table";
    syncStockPoolStyle();
    syncListUrl();
    renderTable();
    return;
  }
  state.stockPoolStyle = style === "cards" ? "cards" : "table";
  syncStockPoolStyle();
  syncListUrl();
  if (state.stockPoolStyle === "cards" && currentPageRows().some((row) => (row.mini_ohlc || []).length < Math.min(state.stockCardRange, 2))) {
    loadSignals();
  } else {
    renderStockCards();
  }
}

function setStockCardRange(range) {
  if (!CARD_RANGES.has(range) || range === state.stockCardRange) return;
  state.stockCardRange = range;
  state.page = 1;
  syncStockPoolStyle();
  syncListUrl();
  loadSignals();
}

function syncStockPoolStyle() {
  if (state.activeWatchlist === "all") state.stockPoolStyle = "table";
  const cardMode = state.stockPoolStyle === "cards";
  $("tableStyleBtn").classList.toggle("active", !cardMode);
  $("cardStyleBtn").classList.toggle("active", cardMode);
  $("cardStyleBtn").disabled = state.activeWatchlist === "all";
  $("cardStyleBtn").title = state.activeWatchlist === "all" ? "全市场为轻量列表模式" : "图表";
  $("tableStyleBtn").setAttribute("aria-pressed", cardMode ? "false" : "true");
  $("cardStyleBtn").setAttribute("aria-pressed", cardMode ? "true" : "false");
  $("cardRangeControl").classList.toggle("hidden", !cardMode);
  document.querySelectorAll("#cardRangeControl button[data-card-range]").forEach((button) => {
    const active = Number(button.dataset.cardRange) === state.stockCardRange;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  document.querySelector(".table-wrap")?.classList.toggle("hidden", cardMode);
  $("stockCardGrid").classList.toggle("hidden", !cardMode);
}

function isDefaultSort() {
  const defaults = defaultSortForWatchlist();
  return state.sort === defaults.sort && state.direction === defaults.direction;
}

function openSortDialog() {
  const field = isDefaultSort() || !SORT_FIELDS.has(state.sort) ? "default" : state.sort;
  const fieldInput = document.querySelector(`input[name="sortField"][value="${field}"]`);
  if (fieldInput) fieldInput.checked = true;
  const directionInput = document.querySelector(`input[name="sortDirection"][value="${state.direction}"]`);
  if (directionInput) directionInput.checked = true;
  $("sortDialog").showModal();
}

function applySortFromDialog() {
  const selectedField = document.querySelector('input[name="sortField"]:checked')?.value || "default";
  const selectedDirection = document.querySelector('input[name="sortDirection"]:checked')?.value === "asc" ? "asc" : "desc";
  const next = selectedField === "default"
    ? defaultSortForWatchlist()
    : { sort: selectedField, direction: selectedDirection };
  $("sortDialog").close();
  setSort(next.sort, next.direction);
}

function setSort(sort, direction = "desc") {
  state.sort = sort;
  state.direction = direction === "asc" ? "asc" : "desc";
  state.page = 1;
  state.selectedCode = null;
  hideStockContextMenu();
  syncListUrl();
  loadSignals();
}

function updateSortButton() {
  const button = $("openSortBtn");
  if (!button) return;
  button.textContent = "排序";
  const label = sortLabel();
  button.title = label;
  button.setAttribute("aria-label", label);
  button.classList.toggle("active", !isDefaultSort());
}

function sortLabel() {
  const labels = {
    signal_score: "默认排序",
    activation_rank: "默认排序",
    setup_rank: "默认排序",
    setup_score: "按策略评分",
    setup_event_date: "按事件日",
    setup_age_days: "按事件年龄",
    adr5: "按 ADR5 排序",
    adr10: "按 ADR10 排序",
    adr20: "按 ADR20 排序",
    change_pct: "按涨跌排序",
    industry: "按行业排序",
    rps_20: "按 RPS20 排序",
    rps_30: "按 RPS30 排序",
    rps_50: "按 RPS50 排序",
    rps_120: "按 RPS120 排序",
    rps_250: "按 RPS250 排序",
  };
  const direction = state.direction === "asc" ? "升序" : "降序";
  return `${labels[state.sort] || state.sort} · ${direction}`;
}

function renderTable() {
  const body = $("stockRows");
  body.innerHTML = "";
  clampPage();
  const customWatchlistActive = Boolean(activeCustomWatchlistId());
  const sparklineEnabled = state.activeWatchlist !== "all";
  $("sparklineHeader").classList.toggle("hidden", !sparklineEnabled);
  for (const row of currentPageRows()) {
    const tr = document.createElement("tr");
    tr.className = row.code === state.selectedCode ? "active" : "";
    tr.dataset.code = row.code;
    tr.dataset.customList = customWatchlistActive ? "true" : "false";
    tr.dataset.listKind = state.activeWatchlist === "activation"
      ? "activation"
      : state.activeWatchlist === "pullback-base"
      ? "pullback"
      : "default";
    const eventBase = row.setup_event_date || row.event_date || row.pullback_low_date || row.latest_gap_up_date || row.recent_new_high_dates || "--";
    const eventDate = row.setup_age_days !== undefined && row.setup_age_days !== null ? `${eventBase} · ${row.setup_age_days}日` : eventBase;
    const stateLabel = row.setup_status || row.setup_tier || row.tier || "";
    const scoreLabel = row.setup_score !== undefined && row.setup_score !== null ? ` ${fmt(row.setup_score, 0)}分` : "";
    const reason = row.activation_reason || row.setup_reason || row.matched_signal_window || (
      row.latest_gap_up_pct !== undefined
        ? `Gap ${fmt(row.latest_gap_up_pct)}% · RPS日${row.recent_rps_hit_days || 0}`
        : row.half_year_final_signal_days !== undefined
        ? `半年${row.half_year_final_signal_days} · 近3天${row.latest_offset_final_signal_days || 0}`
        : "--"
    );
    const quality = row.latest_gap_volume_ratio20 !== undefined && row.latest_gap_volume_ratio20 !== null
      ? ` · 量比${fmt(row.latest_gap_volume_ratio20)}`
      : row.volume_ratio20 !== undefined && row.volume_ratio20 !== null
      ? ` · 量比${fmt(row.volume_ratio20)}`
      : "";
    const signalWindow = `${stateLabel ? `<span class="setup-state ${stateLabel}">${stateLabel}${scoreLabel}</span>` : ""}${reason}${quality}`;
    const sourceTags = row.activation_tags || row.setup_tags || row.signal_source || "";
    const tagHtml = sourceTags
      ? sourceTags.split("|").filter(Boolean).map((tag) => `<span class="tag">${tag}</span>`).join(" ")
      : "--";
    const price = displayPrice(row);
    const change = displayChange(row);
    const turnover = row.realtime_available && row.realtime_turnover_rate !== undefined
      ? row.realtime_turnover_rate
      : row.turnover_rate;
    const liveTitle = row.realtime_available
      ? `腾讯盘中 ${row.realtime_snapshot || ""}`
      : "";
    const livePill = row.realtime_available ? `<small class="live-pill" title="${liveTitle}">盘中</small>` : "";
    const monitorButtonHtml = customWatchlistActive
      ? `<button class="monitor-config-btn ${row.monitor_enabled ? "active" : ""}" type="button" title="${monitorSummary(row)}">${monitorButtonLabel(row)}</button>`
      : "";
    const mobileMonitor = monitorButtonHtml ? `<span class="mobile-monitor-slot">${monitorButtonHtml}</span>` : "";
    const monitorCell = customWatchlistActive
      ? `<td class="stock-monitor-cell">${monitorButtonHtml}</td>`
      : `<td class="stock-monitor-cell muted-cell">--</td>`;
    const removeButton = customWatchlistActive
      ? `<td class="stock-remove-cell"><button class="mobile-remove-btn" type="button" title="从当前股票池移除" aria-label="从当前股票池移除">×</button></td>`
      : "";
    const sparklineCell = sparklineEnabled
      ? `<td class="stock-sparkline">${sparklineHtml(row.sparkline_60)}</td>`
      : "";
    const chartHref = chartPageUrl(row.code, row);
    tr.innerHTML = `
      <td class="stock-code num"><a class="stock-table-link" href="${escapeHtml(chartHref)}">${escapeHtml(row.code)}</a></td>
      <td class="stock-name"><a class="stock-table-link" href="${escapeHtml(chartHref)}"><span class="stock-name-text">${escapeHtml(row.name)}</span></a>${mobileMonitor}</td>
      ${sparklineCell}
      <td class="stock-industry">${row.industry || "--"}</td>
      <td class="stock-price num">${fmt(price)}${livePill}</td>
      <td class="stock-change num ${pctClass(change)}">${fmt(change)}%</td>
      <td class="stock-nearby-ema metric-cell" data-label="附近均线">${row.nearby_ema || "--"}</td>
      <td class="stock-ema-deviation metric-cell num ${pctClass(row.ema_deviation_pct)}" data-label="均线偏离">${fmt(row.ema_deviation_pct)}%</td>
      <td class="stock-event metric-cell num" data-label="事件">${eventDate}</td>
      <td class="stock-signal-window">${signalWindow}</td>
      <td class="stock-turnover metric-cell num" data-label="换手">${fmt(turnover)}</td>
      <td class="adr-cell adr-5 metric-cell num" data-label="ADR5" title="True Range口径，含跳空波动">${fmtAdr(row.adr5)}</td>
      <td class="adr-cell adr-10 metric-cell num" data-label="ADR10" title="True Range口径，含跳空波动">${fmtAdr(row.adr10)}</td>
      <td class="adr-cell adr-20 metric-cell num" data-label="ADR20" title="True Range口径，含跳空波动">${fmtAdr(row.adr20)}</td>
      <td class="rps-cell rps-20 num" data-label="RPS20">${rps(row.rps_20)}</td>
      <td class="rps-cell rps-30 num" data-label="RPS30">${rps(row.rps_30)}</td>
      <td class="rps-cell rps-50 num" data-label="RPS50">${rps(row.rps_50)}</td>
      <td class="rps-cell rps-120 num" data-label="RPS120">${rps(row.rps_120)}</td>
      <td class="rps-cell rps-250 num" data-label="RPS250">${rps(row.rps_250)}</td>
      ${monitorCell}
      <td class="stock-source metric-cell" data-label="来源">${tagHtml}</td>
      ${removeButton}`;
    tr.addEventListener("click", (event) => {
      if (tr.dataset.longPressHandled === "true" || state.suppressNextRowClick) {
        tr.dataset.longPressHandled = "false";
        state.suppressNextRowClick = false;
        event.preventDefault();
        return;
      }
      if (event.target.closest("a")) {
        return;
      }
      state.selectedCode = row.code;
      renderTable();
      syncListUrl();
      openChartPage(row.code);
    });
    tr.addEventListener("contextmenu", (event) => showStockContextMenu(event, row));
    attachMobileRowContextMenu(tr, row);
    const removeBtn = tr.querySelector(".mobile-remove-btn");
    if (removeBtn) {
      removeBtn.addEventListener("click", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        await removeStockFromWatchlist(row);
      });
    }
    const monitorButtons = tr.querySelectorAll(".monitor-config-btn");
    monitorButtons.forEach((monitorButton) => {
      monitorButton.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        openMonitorDialog(row);
      });
    });
    body.appendChild(tr);
  }
  renderStockCards();
  syncStockPoolStyle();
  renderPagination();
}

function parseStockCardDate(value) {
  const match = String(value || "").match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
  if (!match) return null;
  return {
    year: Number(match[1]),
    month: Number(match[2]),
  };
}

function stockCardDateLabel(parsed, previousParsed = null, first = false) {
  if (!parsed) return "";
  if (first || !previousParsed || parsed.year !== previousParsed.year) return `${parsed.year}年`;
  return `${parsed.month}月`;
}

function stockCardDateTicks(bars, x) {
  const candidates = [];
  let previous = null;
  bars.forEach((bar, index) => {
    const parsed = parseStockCardDate(bar.date);
    if (!parsed) return;
    const key = `${parsed.year}-${parsed.month}`;
    const previousKey = previous ? `${previous.year}-${previous.month}` : "";
    if (index === 0 || key !== previousKey) {
      candidates.push({
        index,
        parsed,
        label: stockCardDateLabel(parsed, previous, index === 0),
      });
    }
    previous = parsed;
  });

  if (!candidates.length) return [];
  const lastParsed = parseStockCardDate(bars.at(-1)?.date);
  const lastCandidate = candidates.at(-1);
  if (lastParsed && lastCandidate && lastCandidate.index !== bars.length - 1 && candidates.length < 2) {
    candidates.push({
      index: bars.length - 1,
      parsed: lastParsed,
      label: stockCardDateLabel(lastParsed, lastCandidate.parsed),
    });
  }

  const minGap = 44;
  const ticks = [];
  for (const candidate of candidates) {
    const cx = x(candidate.index);
    if (!ticks.length || cx - ticks.at(-1).x >= minGap) {
      ticks.push({ ...candidate, x: cx });
    }
  }
  return ticks;
}

function miniChartHtml(row) {
  const bars = Array.isArray(row.mini_ohlc)
    ? row.mini_ohlc.slice(-state.stockCardRange).filter((bar) => (
        Number.isFinite(Number(bar.qfq_open))
        && Number.isFinite(Number(bar.qfq_high))
        && Number.isFinite(Number(bar.qfq_low))
        && Number.isFinite(Number(bar.qfq_close))
      ))
    : [];
  if (bars.length < 2) {
    return '<div class="stock-card-empty">暂无走势</div>';
  }
  const width = 420;
  const height = 224;
  const pad = { l: 10, r: 58, t: 24, b: 38 };
  const volumeHeight = 34;
  const chartBottom = height - pad.b - volumeHeight - 8;
  const priceTop = pad.t;
  const priceHeight = chartBottom - priceTop;
  const min = Math.min(...bars.map((bar) => Number(bar.qfq_low)));
  const max = Math.max(...bars.map((bar) => Number(bar.qfq_high)));
  const spread = max - min || Math.max(Math.abs(max) * 0.02, 1);
  const pMin = min - spread * 0.08;
  const pMax = max + spread * 0.08;
  const x = (index) => pad.l + index * (width - pad.l - pad.r) / (bars.length - 1);
  const y = (value) => priceTop + (pMax - value) / (pMax - pMin) * priceHeight;
  const candleW = Math.max(0.8, Math.min(5.8, (width - pad.l - pad.r) / bars.length * 0.62));
  const gridY = [0, 1, 2, 3].map((i) => priceTop + priceHeight * i / 3);
  const gridX = [0, 1, 2, 3, 4].map((i) => pad.l + (width - pad.l - pad.r) * i / 4);
  const volMax = Math.max(1, ...bars.flatMap((bar) => [bar.volume, bar.mavol50].map(Number).filter(Number.isFinite)));
  const volY = (value) => height - pad.b - (Number(value) || 0) / volMax * volumeHeight;
  const candles = bars.map((bar, i) => {
    const open = Number(bar.qfq_open);
    const high = Number(bar.qfq_high);
    const low = Number(bar.qfq_low);
    const close = Number(bar.qfq_close);
    const bodyTop = y(Math.max(open, close));
    const bodyBottom = y(Math.min(open, close));
    const cx = x(i);
    const up = close >= open;
    const color = up ? "#CC6F47" : "#71B436";
    const volumeColor = bar.volume_color || (up ? "#8A8A8A" : "#F3E7A3");
    const volH = Math.max(1, (Number(bar.volume) || 0) / volMax * volumeHeight);
    const barVolY = height - pad.b - volH;
    return `
      <line x1="${cx.toFixed(2)}" y1="${y(high).toFixed(2)}" x2="${cx.toFixed(2)}" y2="${y(low).toFixed(2)}" stroke="${color}" stroke-width="1" />
      <rect x="${(cx - candleW / 2).toFixed(2)}" y="${bodyTop.toFixed(2)}" width="${candleW.toFixed(2)}" height="${Math.max(1, bodyBottom - bodyTop).toFixed(2)}" fill="${color}" />
      <rect x="${(cx - candleW / 2).toFixed(2)}" y="${barVolY.toFixed(2)}" width="${candleW.toFixed(2)}" height="${volH.toFixed(2)}" fill="${volumeColor}" opacity="0.72" />`;
  }).join("");
  const mavolLinePoints = bars
    .map((bar, i) => Number.isFinite(Number(bar.mavol50)) ? `${x(i).toFixed(2)},${volY(bar.mavol50).toFixed(2)}` : "")
    .filter(Boolean)
    .join(" ");
  const latest = Number(bars.at(-1).qfq_close);
  const tagColor = Number(displayChange(row)) >= 0 ? "#CC6F47" : "#71B436";
  const tagY = Math.max(priceTop + 10, Math.min(chartBottom - 10, y(latest)));
  const dateTicks = stockCardDateTicks(bars, x);
  return `
    <svg class="stock-card-chart" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(row.code)} ${escapeHtml(row.name)} 走势">
      <rect x="0" y="0" width="${width}" height="${height}" fill="#ffffff" />
      ${gridY.map((gy) => `<line class="stock-card-gridline" x1="${pad.l}" y1="${gy.toFixed(2)}" x2="${width - pad.r}" y2="${gy.toFixed(2)}" />`).join("")}
      ${gridX.map((gx) => `<line class="stock-card-gridline" x1="${gx.toFixed(2)}" y1="${priceTop}" x2="${gx.toFixed(2)}" y2="${height - pad.b}" />`).join("")}
      ${candles}
      ${mavolLinePoints ? `<polyline class="stock-card-mavol" points="${mavolLinePoints}" />` : ""}
      <text class="stock-card-axis" x="${width - 8}" y="${priceTop + 7}" text-anchor="end">${fmt(pMax)}</text>
      <text class="stock-card-axis" x="${width - 8}" y="${chartBottom + 4}" text-anchor="end">${fmt(pMin)}</text>
      <rect x="${width - 54}" y="${(tagY - 10).toFixed(2)}" width="48" height="20" rx="3" fill="${tagColor}" />
      <text class="stock-card-price-label" x="${width - 30}" y="${(tagY + 4).toFixed(2)}" text-anchor="middle">${fmt(latest)}</text>
      ${dateTicks.map((tick, index) => `<text class="stock-card-xlabel" x="${tick.x.toFixed(2)}" y="${height - 11}" text-anchor="${index === 0 ? "start" : "middle"}">${escapeHtml(tick.label)}</text>`).join("")}
    </svg>`;
}

function renderStockCards() {
  const grid = $("stockCardGrid");
  if (!grid) return;
  grid.innerHTML = "";
  const customWatchlistActive = Boolean(activeCustomWatchlistId());
  for (const row of currentPageRows()) {
    const card = document.createElement("article");
    card.className = `stock-card ${row.code === state.selectedCode ? "active" : ""}`;
    card.dataset.code = row.code;
    const change = displayChange(row);
    const price = displayPrice(row);
    const sourceTags = row.activation_tags || row.setup_tags || row.signal_source || "";
    const tagHtml = sourceTags
      ? sourceTags.split("|").filter(Boolean).slice(0, 3).map((tag) => `<span class="stock-card-tag">${escapeHtml(tag)}</span>`).join("")
      : "";
    const monitorButtonHtml = customWatchlistActive
      ? `<button class="monitor-config-btn ${row.monitor_enabled ? "active" : ""}" type="button" title="${escapeHtml(monitorSummary(row))}">${escapeHtml(monitorButtonLabel(row))}</button>`
      : "";
    card.innerHTML = `
      <div class="stock-card-head">
        <span class="stock-card-avatar">${escapeHtml((row.name || row.code || "?").slice(0, 1))}</span>
        <div class="stock-card-title">
          <span><b>${escapeHtml(row.code)}</b> ${escapeHtml(row.name || "")}</span>
          <small>${escapeHtml(row.industry || "--")}</small>
        </div>
        <div class="stock-card-quote">
          <strong class="num">${fmt(price)}</strong>
          <span class="num ${pctClass(change)}">${fmt(change)}%</span>
        </div>
      </div>
      <div class="stock-card-plot">${miniChartHtml(row)}</div>
      <div class="stock-card-foot">
        <span title="RPS30">R30 ${fmt(row.rps_30)}</span>
        <span title="RPS50">R50 ${fmt(row.rps_50)}</span>
        <span title="RPS120">R120 ${fmt(row.rps_120)}</span>
        <span title="ADR20">ADR ${fmtAdr(row.adr20)}</span>
        ${tagHtml}
        ${monitorButtonHtml}
      </div>`;
    card.addEventListener("click", (event) => {
      if (event.target.closest("button")) return;
      if (state.activeWatchlist === "all") return;
      state.selectedCode = row.code;
      syncListUrl();
      openChartPage(row.code);
    });
    card.addEventListener("contextmenu", (event) => showStockContextMenu(event, row));
    const monitorButton = card.querySelector(".monitor-config-btn");
    if (monitorButton) {
      monitorButton.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        openMonitorDialog(row);
      });
    }
    grid.appendChild(card);
  }
}

function totalPages() {
  return Math.max(1, Math.ceil(state.rows.length / state.pageSize));
}

function clampPage() {
  state.page = Math.max(1, Math.min(totalPages(), Number(state.page) || 1));
}

function currentPageRows() {
  const start = (state.page - 1) * state.pageSize;
  return state.rows.slice(start, start + state.pageSize);
}

function pageForCode(code) {
  const index = state.rows.findIndex((row) => row.code === code);
  return index >= 0 ? Math.floor(index / state.pageSize) + 1 : Math.min(state.page, totalPages());
}

function renderPagination() {
  const pages = totalPages();
  const start = state.rows.length ? (state.page - 1) * state.pageSize + 1 : 0;
  const end = Math.min(state.rows.length, state.page * state.pageSize);
  $("paginationInfo").textContent = `${start}-${end} / ${state.rows.length} · 第 ${state.page} / ${pages} 页 · 每页 ${state.pageSize}`;
  $("firstPageBtn").disabled = state.page <= 1;
  $("prevPageBtn").disabled = state.page <= 1;
  $("nextPageBtn").disabled = state.page >= pages;
  $("lastPageBtn").disabled = state.page >= pages;
}

function setPage(page) {
  state.page = page;
  clampPage();
  state.selectedCode = state.activeWatchlist === "all" ? null : currentPageRows()[0]?.code || null;
  hideStockContextMenu();
  renderTable();
  syncListUrl();
  const wrap = state.stockPoolStyle === "cards" ? $("stockCardGrid") : document.querySelector(".table-wrap");
  if (wrap) wrap.scrollTop = 0;
  if (state.selectedCode && state.activeWatchlist !== "all") loadChart(state.selectedCode);
}

function syncListUrl() {
  const next = new URL(location.href);
  next.searchParams.set("watchlist", state.activeWatchlist);
  if (state.selectedCode) next.searchParams.set("code", state.selectedCode);
  else next.searchParams.delete("code");
  next.searchParams.set("sort", state.sort);
  next.searchParams.set("direction", state.direction);
  if (state.activeWatchlist === "activation" && state.includeWeakObservation) next.searchParams.set("include_watch", "1");
  else next.searchParams.delete("include_watch");
  if (state.activeWatchlist === "pullback-base" && state.screenTier) next.searchParams.set("tier", state.screenTier);
  else next.searchParams.delete("tier");
  if (["activation", "pullback-base"].includes(state.activeWatchlist) && state.screenSource !== "all") next.searchParams.set("source", state.screenSource);
  else next.searchParams.delete("source");
  if (state.stockPoolStyle === "cards" && state.activeWatchlist !== "all") next.searchParams.set("style", "cards");
  else next.searchParams.delete("style");
  if (state.activeWatchlist !== "all" && (state.stockPoolStyle === "cards" || state.stockCardRange !== 60)) next.searchParams.set("range", String(state.stockCardRange));
  else next.searchParams.delete("range");
  next.searchParams.set("page", String(state.page));
  history.replaceState(null, "", next);
}

function scrollSelectedRowIntoView() {
  if (!state.selectedCode) return;
  const targetPage = pageForCode(state.selectedCode);
  if (targetPage !== state.page) {
    state.page = targetPage;
    renderTable();
    syncListUrl();
  }
  requestAnimationFrame(() => {
    const target = state.stockPoolStyle === "cards"
      ? document.querySelector(`#stockCardGrid .stock-card[data-code="${state.selectedCode}"]`)
      : document.querySelector(`#stockRows tr[data-code="${state.selectedCode}"]`);
    if (target) target.scrollIntoView({ block: "center", inline: "nearest" });
  });
}

function activeCustomWatchlistId() {
  return state.activeWatchlist.startsWith("custom:") ? state.activeWatchlist.slice(7) : "";
}

function clearRowLongPress() {
  if (state.rowLongPress?.timer) clearTimeout(state.rowLongPress.timer);
  state.rowLongPress = null;
}

function attachMobileRowContextMenu(tr, row) {
  if (!activeCustomWatchlistId()) return;
  tr.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "mouse" || event.target.closest("button")) return;
    clearRowLongPress();
    const startX = event.clientX;
    const startY = event.clientY;
    state.rowLongPress = {
      pointerId: event.pointerId,
      startX,
      startY,
      timer: window.setTimeout(() => {
        tr.dataset.longPressHandled = "true";
        state.suppressNextRowClick = true;
        showStockContextMenu(event, row);
        window.setTimeout(() => {
          state.suppressNextRowClick = false;
        }, 800);
      }, 560),
    };
  });
  tr.addEventListener("pointermove", (event) => {
    const press = state.rowLongPress;
    if (!press || press.pointerId !== event.pointerId) return;
    if (Math.abs(event.clientX - press.startX) > 12 || Math.abs(event.clientY - press.startY) > 12) {
      clearRowLongPress();
    }
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((type) => {
    tr.addEventListener(type, clearRowLongPress);
  });
}

function showStockContextMenu(event, row) {
  const watchlistId = activeCustomWatchlistId();
  if (!watchlistId) return;
  event.preventDefault();
  event.stopPropagation();
  state.contextStock = row;
  state.selectedCode = row.code;
  renderTable();
  const menu = $("stockContextMenu");
  $("stockContextTitle").textContent = `${row.code} ${row.name || ""}`;
  menu.classList.remove("hidden");
  const menuWidth = menu.offsetWidth || 220;
  const menuHeight = menu.offsetHeight || 74;
  menu.style.left = `${Math.max(8, Math.min(window.innerWidth - menuWidth - 8, event.clientX))}px`;
  menu.style.top = `${Math.max(8, Math.min(window.innerHeight - menuHeight - 8, event.clientY))}px`;
}

function hideStockContextMenu() {
  const menu = $("stockContextMenu");
  if (menu) menu.classList.add("hidden");
}

async function removeContextStockFromWatchlist() {
  const row = state.contextStock;
  await removeStockFromWatchlist(row);
}

async function removeStockFromWatchlist(row) {
  const watchlistId = activeCustomWatchlistId();
  if (!row || !watchlistId) return;
  const result = await api(`/api/watchlists/${encodeURIComponent(watchlistId)}/stocks/${encodeURIComponent(row.code)}`, {
    method: "DELETE",
  });
  state.watchlists = result.rows;
  if (state.selectedCode === row.code) state.selectedCode = null;
  hideStockContextMenu();
  renderWatchlists();
  await loadSignals();
}

function normalizedMonitorLines(lines) {
  const raw = Array.isArray(lines) ? lines : MONITOR_LINE_KEYS;
  return raw.filter((line, index) => MONITOR_LINE_KEYS.includes(line) && raw.indexOf(line) === index);
}

function monitorButtonLabel(row) {
  if (!row?.monitor_enabled) return "监控";
  const lines = normalizedMonitorLines(row.monitor_lines);
  if (lines.length === MONITOR_LINE_KEYS.length) return "监控 3";
  return lines.length ? `监控 ${lines.length}` : "监控";
}

function monitorSummary(row) {
  if (!row?.monitor_enabled) return "未启用";
  const lines = normalizedMonitorLines(row.monitor_lines);
  return lines.length ? lines.map((line) => MONITOR_LINE_LABELS[line]).join(" + ") : "未选择";
}

function openMonitorDialog(row) {
  if (!row || !activeCustomWatchlistId()) return;
  state.monitorStock = row;
  $("monitorDialogTitle").textContent = `${row.code} ${row.name || ""}`;
  $("monitorEnabledInput").checked = !!row.monitor_enabled;
  const lines = row.monitor_enabled ? normalizedMonitorLines(row.monitor_lines) : MONITOR_LINE_KEYS;
  document.querySelectorAll(".monitor-line-input").forEach((input) => {
    input.checked = lines.includes(input.value);
  });
  $("monitorInvalid").textContent = "";
  syncMonitorDialogEnabled();
  $("monitorDialog").showModal();
}

function syncMonitorDialogEnabled() {
  const enabled = $("monitorEnabledInput").checked;
  const lineInputs = Array.from(document.querySelectorAll(".monitor-line-input"));
  if (enabled && !lineInputs.some((input) => input.checked)) {
    lineInputs.forEach((input) => {
      input.checked = true;
    });
  }
  lineInputs.forEach((input) => {
    input.disabled = !enabled;
  });
}

async function saveMonitorDialog() {
  const row = state.monitorStock;
  if (!row) return;
  const enabled = $("monitorEnabledInput").checked;
  const lines = Array.from(document.querySelectorAll(".monitor-line-input:checked")).map((input) => input.value);
  if (enabled && !lines.length) {
    $("monitorInvalid").textContent = "至少选择一条监控线，或关闭该股票监控。";
    return;
  }
  await setStockMonitorConfig(row, enabled, lines);
  $("monitorDialog").close();
}

async function setStockMonitorConfig(row, enabled, lines) {
  const watchlistId = activeCustomWatchlistId();
  if (!row || !watchlistId) return;
  const result = await api(`/api/watchlists/${encodeURIComponent(watchlistId)}/stocks/${encodeURIComponent(row.code)}/monitor`, {
    method: "POST",
    body: { enabled, lines },
  });
  state.watchlists = result.rows;
  row.monitor_enabled = result.monitor_enabled;
  row.monitor_lines = result.monitor_lines || [];
  const current = state.rows.find((item) => item.code === row.code);
  if (current) {
    current.monitor_enabled = result.monitor_enabled;
    current.monitor_lines = result.monitor_lines || [];
  }
  renderWatchlists();
  renderTable();
}

function rps(value) {
  const n = Number(value);
  if (Number.isNaN(n)) return "--";
  if (n < 90) return n.toFixed(2);
  const level = n >= 98 ? "max" : n >= 95 ? "high" : n >= 92 ? "mid" : "low";
  return `<span class="rps-badge rps-${level}">${n.toFixed(2)}</span>`;
}


async function loadChart(code) {
  const params = new URLSearchParams();
  if (state.anchors.length) params.set("anchors", state.anchors.join(","));
  const data = await api(`/api/chart/${code}?${params}`);
  state.chart = data;
  $("chartCode").textContent = data.stock.code;
  $("chartName").textContent = data.stock.name || "";
  const price = displayPrice(data.stock);
  const change = displayChange(data.stock);
  $("chartChange").textContent = `${fmt(price)}  ${fmt(change)}%${data.stock.realtime_available ? " 盘中" : ""}`;
  $("chartChange").className = `change ${pctClass(change)}`;
  const liveMeta = data.stock.realtime_available ? ` · 腾讯 ${data.stock.realtime_snapshot || ""}` : "";
  $("chartMeta").textContent = `${data.stock.date || ""} · ${data.stock.signal_source || "无信号"} · Score ${fmt(data.stock.signal_score)}${liveMeta}`;
  const last = data.rows[data.rows.length - 1] || {};
  $("chartLegend").innerHTML = [
    `MA9 ${fmt(last.ma9)}`,
    `MA21 ${fmt(last.ma21)}`,
    `MA50 ${fmt(last.ma50)}`,
    `MA200 ${fmt(last.ma200)}`,
    `RPS30 ${fmt(last.rps_30, 2)}`,
    `RPS50 ${fmt(last.rps_50, 2)}`,
    `RPS120 ${fmt(last.rps_120, 2)}`,
    `RPS250 ${fmt(last.rps_250, 2)}`,
  ].join(" · ");
  drawChart();
}

function drawChart() {
  if (!state.chart) return;
  const canvas = $("chartCanvas");
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(800, Math.floor(rect.width * dpr));
  canvas.height = Math.max(560, Math.floor(rect.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const width = canvas.width / dpr;
  const height = canvas.height / dpr;
  ctx.clearRect(0, 0, width, height);
  const rows = state.chart.rows;
  if (!rows.length) return;
  const panels = {
    price: { y: 0, h: height * 0.56 },
    volume: { y: height * 0.56, h: height * 0.16 },
    macd: { y: height * 0.72, h: height * 0.12 },
    rps: { y: height * 0.84, h: height * 0.16 },
  };
  drawPanel(ctx, width, panels.price);
  drawPanel(ctx, width, panels.volume, "#eef1fb");
  drawPanel(ctx, width, panels.macd, "#eef1fb");
  drawPanel(ctx, width, panels.rps, "#eef1fb");

  const pad = { l: 44, r: 54 };
  const step = (width - pad.l - pad.r) / rows.length;
  const candleW = Math.max(2, Math.min(10, step * 0.58));
  const prices = rows.flatMap((r) => [r.qfq_high, r.qfq_low, r.ma9, r.ma21, r.ma50, r.ma200, r.avwap_1, r.avwap_2, r.avwap_3].filter((v) => v !== null && v !== undefined));
  const pMin = Math.min(...prices) * 0.985;
  const pMax = Math.max(...prices) * 1.015;
  const py = (v) => panels.price.y + 12 + (pMax - v) / (pMax - pMin) * (panels.price.h - 24);
  const x = (i) => pad.l + i * step + step / 2;

  rows.forEach((r, i) => {
    const cx = x(i);
    const up = r.qfq_close >= r.qfq_open;
    ctx.strokeStyle = up ? "#CC6F47" : "#71B436";
    ctx.fillStyle = ctx.strokeStyle;
    ctx.beginPath();
    ctx.moveTo(cx, py(r.qfq_high));
    ctx.lineTo(cx, py(r.qfq_low));
    ctx.stroke();
    const y1 = py(Math.max(r.qfq_open, r.qfq_close));
    const y2 = py(Math.min(r.qfq_open, r.qfq_close));
    ctx.fillRect(cx - candleW / 2, y1, candleW, Math.max(1, y2 - y1));
  });
  drawLine(ctx, rows, x, (r) => r.ma9, py, "#2f7dff");
  drawLine(ctx, rows, x, (r) => r.ma21, py, "#36b7a8");
  drawLine(ctx, rows, x, (r) => r.ma50, py, "#dc2626");
  drawLine(ctx, rows, x, (r) => r.ma200, py, "#8da2ff");
  ["avwap_1", "avwap_2", "avwap_3"].forEach((key, i) => drawLine(ctx, rows, x, (r) => r[key], py, ["#ff9f1c", "#e879f9", "#f8fafc"][i], [5, 4]));

  const maxVol = Math.max(...rows.map((r) => r.volume || 0));
  rows.forEach((r, i) => {
    const h = maxVol ? (r.volume || 0) / maxVol * (panels.volume.h - 20) : 0;
    ctx.fillStyle = r.volume_color || (r.qfq_close >= r.qfq_open ? "#8A8A8A" : "#F3E7A3");
    ctx.globalAlpha = 0.72;
    ctx.fillRect(x(i) - candleW / 2, panels.volume.y + panels.volume.h - h - 4, candleW, h);
    ctx.globalAlpha = 1;
  });

  const macdValues = rows.flatMap((r) => [r.macd_dif, r.macd_dea, r.macd_hist].filter((v) => v !== null && v !== undefined));
  const mAbs = Math.max(0.01, ...macdValues.map((v) => Math.abs(v)));
  const my = (v) => panels.macd.y + panels.macd.h / 2 - v / mAbs * (panels.macd.h * 0.42);
  rows.forEach((r, i) => {
    ctx.fillStyle = r.macd_hist >= 0 ? "#F0986E" : "#A3D576";
    const y0 = my(0), y1 = my(r.macd_hist || 0);
    ctx.fillRect(x(i) - candleW / 2, Math.min(y0, y1), candleW, Math.max(1, Math.abs(y1 - y0)));
  });
  drawLine(ctx, rows, x, (r) => r.macd_dif, my, "#4667ff");
  drawLine(ctx, rows, x, (r) => r.macd_dea, my, "#4cc9c0");

  const ry = (v) => panels.rps.y + 8 + (100 - v) / 100 * (panels.rps.h - 18);
  drawLine(ctx, rows, x, (r) => r.rps_120, ry, "#c026d3");
  drawLine(ctx, rows, x, (r) => r.rps_250, ry, "#16a34a");
  drawLine(ctx, rows, x, (r) => r.rps_50, ry, "#2563eb");
  drawLine(ctx, rows, x, (r) => r.rps_30, ry, "#6b7280");
  ctx.strokeStyle = "#ef4444";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(pad.l, ry(90));
  ctx.lineTo(width - pad.r, ry(90));
  ctx.stroke();
  ctx.setLineDash([]);

  drawAxisLabels(ctx, width, panels.price, pMin, pMax);
}

function drawPanel(ctx, width, panel, fill = "#10141f") {
  ctx.fillStyle = fill;
  ctx.fillRect(0, panel.y, width, panel.h);
  ctx.strokeStyle = fill === "#10141f" ? "#242a37" : "#cfd5e8";
  ctx.lineWidth = 1;
  for (let i = 1; i < 5; i++) {
    const y = panel.y + panel.h * i / 5;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }
}

function drawLine(ctx, rows, x, get, y, color, dash = []) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.4;
  ctx.setLineDash(dash);
  ctx.beginPath();
  let started = false;
  rows.forEach((r, i) => {
    const v = get(r);
    if (v === null || v === undefined || Number.isNaN(Number(v))) return;
    if (!started) {
      ctx.moveTo(x(i), y(v));
      started = true;
    } else {
      ctx.lineTo(x(i), y(v));
    }
  });
  ctx.stroke();
  ctx.setLineDash([]);
}

function drawAxisLabels(ctx, width, panel, min, max) {
  ctx.fillStyle = "#9ca3af";
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "right";
  for (let i = 0; i <= 4; i++) {
    const v = max - (max - min) * i / 4;
    ctx.fillText(v.toFixed(2), width - 8, panel.y + 14 + (panel.h - 26) * i / 4);
  }
}

function showTooltip(event) {
  if (!state.chart) return;
  const rows = state.chart.rows;
  const rect = $("chartCanvas").getBoundingClientRect();
  const x = event.clientX - rect.left;
  const idx = Math.max(0, Math.min(rows.length - 1, Math.floor((x - 44) / ((rect.width - 98) / rows.length))));
  const r = rows[idx];
  const tip = $("tooltip");
  tip.innerHTML = `${r.date}<br>O ${fmt(r.qfq_open)} H ${fmt(r.qfq_high)} L ${fmt(r.qfq_low)} C ${fmt(r.qfq_close)}<br>Vol ${fmt(r.volume, 0)} · ${r.volume_pattern || ""}<br>RPS ${fmt(r.rps_30, 2)} / ${fmt(r.rps_50, 2)} / ${fmt(r.rps_120, 2)} / ${fmt(r.rps_250, 2)}`;
  tip.style.left = `${Math.min(rect.width - 230, event.clientX - rect.left + 14)}px`;
  tip.style.top = `${Math.max(8, event.clientY - rect.top + 14)}px`;
  tip.classList.remove("hidden");
}

function selectNeighbor(delta) {
  if (!state.rows.length || !state.selectedCode) return;
  const idx = state.rows.findIndex((row) => row.code === state.selectedCode);
  const next = Math.max(0, Math.min(state.rows.length - 1, idx + delta));
  if (next !== idx) {
    state.selectedCode = state.rows[next].code;
    renderTable();
    syncListUrl();
    scrollSelectedRowIntoView();
    loadChart(state.selectedCode);
  }
}


function chartPageUrl(code, selectedRow = state.rows.find((row) => row.code === code) || {}) {
  const params = new URLSearchParams({
    code,
    watchlist: state.activeWatchlist,
    sort: state.sort,
    direction: state.direction,
    page: String(state.page),
  });
  if (state.stockPoolStyle === "cards") params.set("returnStyle", "cards");
  if (state.stockCardRange !== 60 || state.stockPoolStyle === "cards") params.set("returnRange", String(state.stockCardRange));
  if (selectedRow.setup_event_date || selectedRow.event_date) params.set("setupEvent", selectedRow.setup_event_date || selectedRow.event_date);
  if (selectedRow.setup_status || selectedRow.setup_tags || selectedRow.activation_tags) {
    params.set("setupLabel", selectedRow.setup_status || selectedRow.setup_tags || selectedRow.activation_tags);
  }
  if (state.activeWatchlist === "activation" && state.includeWeakObservation) params.set("include_watch", "1");
  if (state.activeWatchlist === "pullback-base" && state.screenTier) params.set("tier", state.screenTier);
  if (["activation", "pullback-base"].includes(state.activeWatchlist) && state.screenSource !== "all") params.set("source", state.screenSource);
  return `/chart.html?${params}`;
}

function openChartPage(code) {
  window.location.href = chartPageUrl(code);
}
async function searchStocks() {
  const q = $("searchInput").value.trim();
  const box = $("searchResults");
  if (!q) {
    box.style.display = "none";
    return;
  }
  const data = await api(`/api/stocks/search?q=${encodeURIComponent(q)}`);
  box.innerHTML = "";
  data.rows.forEach((row) => {
    const btn = document.createElement("button");
    btn.innerHTML = `<span>${row.code} ${row.name}</span><strong>${fmt(row.qfq_close)}</strong>`;
    btn.addEventListener("click", () => {
      state.selectedCode = row.code;
      box.style.display = "none";
      $("searchInput").value = "";
      openChartPage(row.code);
    });
    box.appendChild(btn);
  });
  box.style.display = "block";
}

function newWatchlist() {
  const name = prompt("股票池名称");
  if (!name) return;
  api("/api/watchlists", { method: "POST", body: { name } }).then((data) => {
    state.watchlists = data.rows;
    renderWatchlists();
  });
}

function openWatchlistDialog() {
  const rawId = state.activeWatchlist.startsWith("custom:") ? state.activeWatchlist.slice(7) : "manual";
  const watch = state.watchlists.find((item) => item.id === rawId) || { id: "manual", name: "手工观察", codes: [], monitor_enabled_codes: [] };
  $("watchlistNameInput").value = watch.name;
  $("watchlistCodesInput").value = (watch.codes || []).join("\n");
  $("monitorEnabledCodesInput").value = (watch.monitor_enabled_codes || []).join("\n");
  $("watchlistInvalid").textContent = "";
  $("watchlistDialog").dataset.watchlistId = watch.id;
  $("deleteWatchlistBtn").disabled = !!watch.system;
  $("watchlistDialog").showModal();
}

async function saveWatchlist() {
  const id = $("watchlistDialog").dataset.watchlistId;
  const codes = parseCodesOrDates($("watchlistCodesInput").value).filter((x) => /^\d{6}$/.test(x));
  const monitorEnabledCodes = parseCodesOrDates($("monitorEnabledCodesInput").value).filter((x) => /^\d{6}$/.test(x));
  await api(`/api/watchlists/${id}`, { method: "PUT", body: { name: $("watchlistNameInput").value, codes, monitor_enabled_codes: monitorEnabledCodes } });
  const result = await api(`/api/watchlists/${id}/stocks`, { method: "POST", body: { codes } });
  state.watchlists = result.rows;
  $("watchlistInvalid").textContent = result.invalid?.length ? `无效代码: ${result.invalid.join(", ")}` : "";
  renderWatchlists();
  $("watchlistDialog").close();
  loadSignals();
}

async function deleteWatchlist() {
  const id = $("watchlistDialog").dataset.watchlistId;
  await api(`/api/watchlists/${id}`, { method: "DELETE" });
  state.activeWatchlist = "final";
  $("watchlistDialog").close();
  await loadWatchlists();
  await loadSignals();
}

function activeWatchlistName() {
  if (state.activeWatchlist === "final") return "最终信号";
  if (state.activeWatchlist === "activation") return state.includeWeakObservation ? "启动触发 · 含弱观察" : "启动触发";
  if (state.activeWatchlist === "pullback-base") return "回踩整理";
  if (state.activeWatchlist === "vcp") return "VCP选股";
  if (state.activeWatchlist === "cold-start") return "Cold Start选股";
  if (state.activeWatchlist === "gap-up") return "Gap Up选股";
  if (state.activeWatchlist === "ma-pullback") return "EMA Pullback选股";
  if (state.activeWatchlist === "persistent-ma-pullback") return "Persistent Signal MA Pullback";
  if (state.activeWatchlist === "all") return "全市场";
  const id = state.activeWatchlist.replace("custom:", "");
  return state.watchlists.find((item) => item.id === id)?.name || id;
}

function parseCodesOrDates(text) {
  return text.split(/[\s,，;；]+/).map((item) => item.trim()).filter(Boolean);
}

function debounce(fn, wait) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

init().catch((err) => {
  console.error(err);
  alert(err.message);
});

