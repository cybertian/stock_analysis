const params = new URLSearchParams(location.search);
const AVWAP_COLORS = ["#f59e0b", "#c026d3", "#0f172a"];
const MA_LINES = [
  ["MA9", "ma9", "#2f7dff"],
  ["MA21", "ma21", "#36b7a8"],
  ["MA50", "ma50", "#dc2626"],
  ["MA200", "ma200", "#8da2ff"],
  ["EMA9", "ema9", "#1d4ed8"],
  ["EMA21", "ema21", "#0f766e"],
  ["EMA50", "ema50", "#b91c1c"],
];
const RPS_LINES = [
  ["RPS120", "rps_120", "#c026d3"],
  ["RPS250", "rps_250", "#16a34a"],
  ["RPS50", "rps_50", "#2563eb"],
  ["RPS30", "rps_30", "#6b7280"],
];
const DEFAULT_VISIBLE_MAS = new Set(["ema9", "ema21"]);
const MONITOR_LINE_KEYS = ["ema9", "ema21", "avwap"];
const MONITOR_LINE_LABELS = { ema9: "EMA9", ema21: "EMA21", avwap: "AVWAP" };
const VOLUME_COLORS = {
  base: "#F3E7A3",
  up: "#8A8A8A",
  distribution: "#339900",
  support: "#96DD28",
  dry: "#71CC99",
  pivot5: "#F08080",
  pivot10: "#FF3333",
};
const PROFILE_WIDTH_KEY = "stockChartProfileWidth";
const MOBILE_BREAKPOINT = 760;
const DESKTOP_VISIBLE_BARS = 160;
const MOBILE_VISIBLE_BARS = 72;
const DESKTOP_MIN_VISIBLE_BARS = 35;
const MOBILE_MIN_VISIBLE_BARS = 24;
const LONG_PRESS_MS = 560;
const LONG_PRESS_MOVE_TOLERANCE = 12;
const AUTO_REFRESH_INTERVAL_MS = 45_000;
const AUTO_REFRESH_RECHECK_MS = 60_000;
const CHINA_TIME_FORMATTER = new Intl.DateTimeFormat("en-US", {
  timeZone: "Asia/Shanghai",
  weekday: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const state = {
  code: params.get("code") || "603256",
  asset: params.get("asset") === "index" ? "index" : "stock",
  watchlist: params.get("watchlist") || "final",
  returnSort: params.get("sort") || "signal_score",
  returnDirection: params.get("direction") === "asc" ? "asc" : "desc",
  returnPage: Math.max(1, Number(params.get("page")) || 1),
  returnStyle: params.get("returnStyle") === "cards" ? "cards" : "",
  returnRange: [30, 60, 120, 250].includes(Number(params.get("returnRange"))) ? Number(params.get("returnRange")) : 60,
  includeWeakObservation: params.get("include_watch") === "1",
  screenTier: params.get("tier") || "",
  screenSource: params.get("source") || "all",
  setupEvent: params.get("setupEvent") || "",
  setupLabel: params.get("setupLabel") || "",
  returnView: params.get("returnView") || "",
  returnReport: ["market-decision", "profile-industry"].includes(params.get("returnReport"))
    ? params.get("returnReport")
    : "",
  frequency: params.get("freq") === "weekly" ? "weekly" : "daily",
  anchors: [],
  rows: [],
  chart: null,
  viewStart: 0,
  viewEnd: 0,
  pointer: null,
  drag: null,
  touch: {
    pointers: new Map(),
    pinch: null,
    longPress: null,
  },
  responsive: {
    lastMobile: null,
  },
  contextRow: null,
  layout: null,
  visibleMAs: new Set(DEFAULT_VISIBLE_MAS),
  measureMode: false,
  measurement: null,
  trendLineMode: false,
  trendLines: [],
  activeTrendLineId: null,
  selectedTrendLineId: null,
  trendLineSequence: 1,
  watchlists: [],
  sandbox: {
    active: false,
    originalRows: null,
    startDate: "",
    virtualRows: [],
  },
  autoRefreshTimer: null,
  autoRefreshInFlight: false,
};

const $ = (id) => document.getElementById(id);
const fmt = (v, d = 2) => v === null || v === undefined || Number.isNaN(Number(v)) ? "--" : Number(v).toFixed(d);
const fmtMarketCap = (v) => {
  const value = Number(v);
  if (!Number.isFinite(value)) return "--";
  return `${(value / 100000000).toFixed(value >= 100000000000 ? 0 : 1)}亿`;
};
const pctClass = (v) => Number(v) >= 0 ? "up" : "down";
const isIndexChart = () => state.chart?.stock?.asset_type === "index";
const displayPrice = (row) => row.effective_price ?? row.realtime_price ?? row.qfq_close;
const displayChange = (row) => row.effective_change_pct ?? row.realtime_change_pct ?? row.change_pct;

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "request failed");
  return data;
}

async function init() {
  bindEvents();
  applyResponsiveDefaults();
  await loadWatchlistsForContext();
  await loadChart(state.code, true);
  if (!isIndexChart()) loadWatchlist().catch((err) => console.error(err));
  syncAutoRefresh();
}

function bindEvents() {
  $("backBtn").addEventListener("click", returnToStockList);
  $("resetViewBtn").addEventListener("click", resetView);
  $("symbolInput").addEventListener("input", debounce(searchStocks, 180));
  $("toggleAnchorBtn").addEventListener("click", toggleContextAnchor);
  $("chartMonitorBtn").addEventListener("click", () => openChartMonitorDialog());
  $("openContextMonitorBtn").addEventListener("click", () => {
    hideContextMenu();
    openChartMonitorDialog();
  });
  $("startSandboxBtn").addEventListener("click", startSandboxFromContext);
  $("addToWatchlistBtn").addEventListener("click", addContextStockToWatchlist);
  $("saveChartMonitorBtn").addEventListener("click", saveChartMonitorDialog);
  $("chartMonitorEnabledInput").addEventListener("change", syncChartMonitorDialogEnabled);
  $("chartMonitorWatchlistSelect").addEventListener("change", () => {
    const watch = selectedMonitorWatchlist();
    const settings = monitorSettingsForWatchlist(watch);
    $("chartMonitorEnabledInput").checked = settings.enabled;
    const lines = settings.enabled ? normalizedMonitorLines(settings.lines) : MONITOR_LINE_KEYS;
    document.querySelectorAll(".chart-monitor-line-input").forEach((input) => {
      input.checked = lines.includes(input.value);
    });
    $("chartMonitorInvalid").textContent = stockInWatchlist(watch) ? "" : "保存后会先加入所选股票池。";
    syncChartMonitorDialogEnabled();
  });
  $("sandboxForm").addEventListener("submit", submitSandboxDay);
  $("sandboxUndoBtn").addEventListener("click", undoSandboxDay);
  $("sandboxExitBtn").addEventListener("click", () => exitSandbox(true));
  $("measureToolBtn").addEventListener("click", toggleMeasureMode);
  $("trendLineToolBtn").addEventListener("click", toggleTrendLineMode);
  $("clearDrawingsBtn").addEventListener("click", clearAllDrawings);
  bindTimeframeControls();
  bindMovingAverageControls();
  bindSidebarControls();
  $("chartContextMenu").addEventListener("click", (event) => event.stopPropagation());
  document.addEventListener("click", hideContextMenu);
  window.addEventListener("resize", () => {
    applyResponsiveDefaults();
    drawChart();
  });
  document.addEventListener("visibilitychange", syncAutoRefresh);
  window.addEventListener("focus", syncAutoRefresh);
  window.addEventListener("keydown", (event) => {
    hideContextMenu();
    if (event.key === "ArrowDown") selectNeighbor(1);
    if (event.key === "ArrowUp") selectNeighbor(-1);
    if (event.key === "Escape") {
      $("tooltip").classList.add("hidden");
      closeMovingAverageMenu();
      if (state.measureMode || state.measurement) setMeasureMode(false);
      if (state.trendLineMode) setTrendLineMode(false);
    }
    const editingText = event.target.matches?.("input, textarea, [contenteditable='true']");
    if (!editingText && (event.key === "Delete" || event.key === "Backspace") && state.selectedTrendLineId !== null) {
      event.preventDefault();
      deleteSelectedTrendLine();
    }
  });
  const canvas = $("chartCanvas");
  canvas.addEventListener("wheel", onWheel, { passive: false });
  canvas.addEventListener("pointerdown", onPointerDown);
  canvas.addEventListener("pointermove", onPointerMove);
  canvas.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("pointercancel", onPointerCancel);
  canvas.addEventListener("contextmenu", onContextMenu);
  canvas.addEventListener("pointerleave", () => {
    state.pointer = null;
    $("tooltip").classList.add("hidden");
    drawChart();
  });
  canvas.addEventListener("dblclick", () => {
    if (state.measureMode) clearMeasurement();
    else if (!state.trendLineMode) resetView();
  });
}

function isMobileViewport() {
  return window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT}px)`).matches;
}

function preferredVisibleBars() {
  return isMobileViewport() ? MOBILE_VISIBLE_BARS : DESKTOP_VISIBLE_BARS;
}

function minVisibleBars() {
  return isMobileViewport() ? MOBILE_MIN_VISIBLE_BARS : DESKTOP_MIN_VISIBLE_BARS;
}

function applyResponsiveDefaults() {
  const mobile = isMobileViewport();
  document.body.classList.toggle("mobile-chart", mobile);
  if (mobile && state.responsive.lastMobile !== true) {
    document.body.classList.add("profile-collapsed", "watchlist-collapsed");
  }
  state.responsive.lastMobile = mobile;
  updateSidebarButtons();
}

function returnToStockList() {
  const target = new URL("/", location.origin);
  if (state.returnView === "sector-analysis" || state.returnView === "index-strength") {
    target.searchParams.set("view", "sector-analysis");
    if (state.returnView === "index-strength") target.searchParams.set("view", "index-strength");
    if (state.returnView === "sector-analysis" && state.returnReport) target.searchParams.set("report", state.returnReport);
  }
  if (state.returnView !== "index-strength") {
    target.searchParams.set("watchlist", state.watchlist);
    target.searchParams.set("code", state.code);
    target.searchParams.set("sort", state.returnSort);
    target.searchParams.set("direction", state.returnDirection);
    target.searchParams.set("page", String(state.returnPage));
    if (state.returnStyle === "cards") target.searchParams.set("style", "cards");
    if (state.returnStyle === "cards" || state.returnRange !== 60) target.searchParams.set("range", String(state.returnRange));
    if (state.includeWeakObservation) target.searchParams.set("include_watch", "1");
    if (state.screenTier) target.searchParams.set("tier", state.screenTier);
    if (state.screenSource !== "all") target.searchParams.set("source", state.screenSource);
  }
  location.assign(target);
}

function bindTimeframeControls() {
  const control = $("timeframeControl");
  if (!control) return;
  control.querySelectorAll("button[data-frequency]").forEach((button) => {
    button.addEventListener("click", () => {
      const frequency = button.dataset.frequency === "weekly" ? "weekly" : "daily";
      if (frequency === state.frequency) return;
      state.frequency = frequency;
      loadChart(state.code, true);
    });
  });
  syncTimeframeControls();
}

function syncTimeframeControls() {
  const control = $("timeframeControl");
  if (!control) return;
  control.querySelectorAll("button[data-frequency]").forEach((button) => {
    const active = button.dataset.frequency === state.frequency;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
}

async function loadWatchlistsForContext() {
  const data = await api("/api/watchlists");
  state.watchlists = data.rows || [];
  renderContextWatchlistOptions();
  renderChartMonitorWatchlistOptions();
  syncChartMonitorButton();
}

function manualWatchlists() {
  return state.watchlists.filter((item) => !item.system);
}

function activeCustomWatchlistId() {
  return state.watchlist.startsWith("custom:") ? state.watchlist.slice(7) : "";
}

function stockInWatchlist(watch, code = state.code) {
  return (watch?.codes || []).includes(code);
}

function preferredMonitorWatchlistId() {
  const manual = manualWatchlists();
  const activeId = activeCustomWatchlistId();
  if (activeId && manual.some((item) => item.id === activeId)) return activeId;
  const containing = manual.find((item) => stockInWatchlist(item));
  return containing?.id || manual[0]?.id || "";
}

function selectedMonitorWatchlist() {
  const select = $("chartMonitorWatchlistSelect");
  const id = select?.value || preferredMonitorWatchlistId();
  return state.watchlists.find((item) => item.id === id && !item.system) || null;
}

function renderChartMonitorWatchlistOptions() {
  const select = $("chartMonitorWatchlistSelect");
  const wrap = $("chartMonitorWatchlistWrap");
  if (!select || !wrap) return;
  const rows = manualWatchlists();
  select.innerHTML = "";
  rows.forEach((row) => {
    const option = document.createElement("option");
    option.value = row.id;
    option.textContent = `${row.name} (${(row.codes || []).length})`;
    select.appendChild(option);
  });
  const preferred = preferredMonitorWatchlistId();
  select.value = rows.some((row) => row.id === preferred) ? preferred : (rows[0]?.id || "");
  select.disabled = rows.length === 0;
  wrap.classList.toggle("hidden", rows.length === 0 || Boolean(activeCustomWatchlistId()));
}

function renderContextWatchlistOptions() {
  const select = $("contextWatchlistSelect");
  const button = $("addToWatchlistBtn");
  if (!select || !button) return;
  const picker = select.closest(".context-watchlist-picker");
  if (isIndexChart()) {
    if (picker) picker.classList.add("hidden");
    button.classList.add("hidden");
    select.disabled = true;
    button.disabled = true;
    return;
  }
  if (picker) picker.classList.remove("hidden");
  button.classList.remove("hidden");
  const rows = manualWatchlists();
  select.innerHTML = "";
  rows.forEach((row) => {
    const option = document.createElement("option");
    option.value = row.id;
    option.textContent = `${row.name} (${(row.codes || []).length})`;
    select.appendChild(option);
  });
  select.disabled = rows.length === 0;
  button.disabled = rows.length === 0;
  button.textContent = rows.length ? "加入并浏览" : "没有可用股票池";
}

function normalizedMonitorLines(lines) {
  const raw = Array.isArray(lines) ? lines : MONITOR_LINE_KEYS;
  return raw.filter((line, index) => MONITOR_LINE_KEYS.includes(line) && raw.indexOf(line) === index);
}

function monitorSettingsForWatchlist(watch, code = state.code) {
  if (!watch || !stockInWatchlist(watch, code)) return { enabled: false, lines: [] };
  const enabled = (watch.monitor_enabled_codes || []).includes(code);
  if (!enabled) return { enabled: false, lines: [] };
  const rawSettings = watch.monitor_line_settings || {};
  return { enabled: true, lines: normalizedMonitorLines(rawSettings[code]) };
}

function currentMonitorSettings() {
  const row = state.rows.find((item) => item.code === state.code);
  if (activeCustomWatchlistId() && row) {
    return { enabled: !!row.monitor_enabled, lines: row.monitor_enabled ? normalizedMonitorLines(row.monitor_lines) : [] };
  }
  return monitorSettingsForWatchlist(selectedMonitorWatchlist());
}

function monitorButtonLabel(settings = currentMonitorSettings()) {
  if (isIndexChart()) return "监控";
  if (!settings.enabled) return "监控";
  const lines = normalizedMonitorLines(settings.lines);
  return lines.length === MONITOR_LINE_KEYS.length ? "监控 3" : lines.length ? `监控 ${lines.length}` : "监控";
}

function monitorSummary(settings = currentMonitorSettings()) {
  if (isIndexChart()) return "指数暂不支持监控";
  if (!settings.enabled) return "未启用";
  const lines = normalizedMonitorLines(settings.lines);
  return lines.length ? lines.map((line) => MONITOR_LINE_LABELS[line]).join(" + ") : "未选择";
}

function syncChartMonitorButton() {
  const button = $("chartMonitorBtn");
  if (!button) return;
  const settings = currentMonitorSettings();
  button.textContent = monitorButtonLabel(settings);
  button.title = monitorSummary(settings);
  button.classList.toggle("active", !!settings.enabled);
  button.disabled = isIndexChart() || manualWatchlists().length === 0;
}

function openChartMonitorDialog() {
  if (isIndexChart()) return;
  renderChartMonitorWatchlistOptions();
  const select = $("chartMonitorWatchlistSelect");
  if (!select.value) {
    $("chartMonitorInvalid").textContent = "没有可用的自定义股票池。";
    return;
  }
  const watch = selectedMonitorWatchlist();
  const settings = monitorSettingsForWatchlist(watch);
  $("chartMonitorDialogTitle").textContent = `${state.code} ${state.chart?.stock?.name || ""}`;
  $("chartMonitorEnabledInput").checked = settings.enabled;
  const lines = settings.enabled ? normalizedMonitorLines(settings.lines) : MONITOR_LINE_KEYS;
  document.querySelectorAll(".chart-monitor-line-input").forEach((input) => {
    input.checked = lines.includes(input.value);
  });
  $("chartMonitorInvalid").textContent = stockInWatchlist(watch)
    ? ""
    : "保存后会先加入所选股票池。";
  syncChartMonitorDialogEnabled();
  $("chartMonitorDialog").showModal();
}

function syncChartMonitorDialogEnabled() {
  const enabled = $("chartMonitorEnabledInput").checked;
  const inputs = Array.from(document.querySelectorAll(".chart-monitor-line-input"));
  if (enabled && !inputs.some((input) => input.checked)) {
    inputs.forEach((input) => {
      input.checked = true;
    });
  }
  inputs.forEach((input) => {
    input.disabled = !enabled;
  });
}

async function saveChartMonitorDialog() {
  const select = $("chartMonitorWatchlistSelect");
  const watchlistId = select?.value;
  if (!watchlistId) return;
  const enabled = $("chartMonitorEnabledInput").checked;
  const lines = Array.from(document.querySelectorAll(".chart-monitor-line-input:checked")).map((input) => input.value);
  if (enabled && !lines.length) {
    $("chartMonitorInvalid").textContent = "至少选择一条监控线，或关闭该股票监控。";
    return;
  }
  try {
    const watch = state.watchlists.find((item) => item.id === watchlistId && !item.system);
    if (!stockInWatchlist(watch)) {
      const addResult = await api(`/api/watchlists/${encodeURIComponent(watchlistId)}/stocks`, {
        method: "POST",
        body: { codes: [state.code] },
      });
      state.watchlists = addResult.rows || state.watchlists;
    }
    const result = await api(`/api/watchlists/${encodeURIComponent(watchlistId)}/stocks/${encodeURIComponent(state.code)}/monitor`, {
      method: "POST",
      body: { enabled, lines },
    });
    state.watchlists = result.rows || state.watchlists;
    state.watchlist = `custom:${watchlistId}`;
    updateUrl();
    renderContextWatchlistOptions();
    renderChartMonitorWatchlistOptions();
    $("chartMonitorDialog").close();
    await loadWatchlist();
    syncChartMonitorButton();
  } catch (err) {
    $("chartMonitorInvalid").textContent = err.message;
  }
}

function toggleMeasureMode() {
  setMeasureMode(!state.measureMode);
}

function setMeasureMode(enabled) {
  state.measureMode = enabled;
  if (enabled) {
    state.trendLineMode = false;
    state.activeTrendLineId = null;
  }
  if (!enabled) state.measurement = null;
  $("measureReadout").classList.add("hidden");
  syncDrawingToolState();
  drawChart();
}

function clearMeasurement() {
  state.measurement = null;
  $("measureReadout").classList.add("hidden");
  syncDrawingToolState();
  drawChart();
}

function toggleTrendLineMode() {
  setTrendLineMode(!state.trendLineMode);
}

function setTrendLineMode(enabled) {
  state.trendLineMode = enabled;
  state.activeTrendLineId = null;
  if (enabled) {
    state.measureMode = false;
    state.measurement = null;
    $("measureReadout").classList.add("hidden");
  }
  syncDrawingToolState();
  drawChart();
}

function clearAllDrawings() {
  state.measureMode = false;
  state.measurement = null;
  state.trendLineMode = false;
  state.trendLines = [];
  state.activeTrendLineId = null;
  state.selectedTrendLineId = null;
  $("measureReadout").classList.add("hidden");
  syncDrawingToolState();
  drawChart();
}

function deleteSelectedTrendLine() {
  state.trendLines = state.trendLines.filter((line) => line.id !== state.selectedTrendLineId);
  state.selectedTrendLineId = null;
  syncDrawingToolState();
  drawChart();
}

function syncDrawingToolState() {
  const measureButton = $("measureToolBtn");
  const trendButton = $("trendLineToolBtn");
  const clearButton = $("clearDrawingsBtn");
  const shell = document.querySelector(".tv-chart-shell");
  measureButton.setAttribute("aria-pressed", String(state.measureMode));
  measureButton.classList.toggle("active", state.measureMode);
  trendButton.setAttribute("aria-pressed", String(state.trendLineMode));
  trendButton.classList.toggle("active", state.trendLineMode);
  clearButton.classList.toggle("hidden", !state.measurement && !state.trendLines.length);
  shell.classList.toggle("measure-mode", state.measureMode);
  shell.classList.toggle("trend-line-mode", state.trendLineMode);
}

function bindMovingAverageControls() {
  const control = $("maControl");
  const button = $("maMenuBtn");
  const menu = $("maMenu");
  if (!control || !button || !menu) return;

  control.addEventListener("click", (event) => event.stopPropagation());
  button.addEventListener("click", () => {
    const opening = menu.classList.contains("hidden");
    menu.classList.toggle("hidden", !opening);
    button.setAttribute("aria-expanded", String(opening));
  });
  menu.querySelectorAll("input[data-ma-key]").forEach((input) => {
    input.checked = DEFAULT_VISIBLE_MAS.has(input.dataset.maKey);
    input.addEventListener("change", () => {
      if (input.checked) state.visibleMAs.add(input.dataset.maKey);
      else state.visibleMAs.delete(input.dataset.maKey);
      updateMovingAverageButton();
      if (state.chart) renderHeader();
      drawChart();
    });
  });
  document.addEventListener("click", closeMovingAverageMenu);
  updateMovingAverageButton();
}

function closeMovingAverageMenu() {
  const menu = $("maMenu");
  const button = $("maMenuBtn");
  if (!menu || !button) return;
  menu.classList.add("hidden");
  button.setAttribute("aria-expanded", "false");
}

function updateMovingAverageButton() {
  const button = $("maMenuBtn");
  if (!button) return;
  const count = state.visibleMAs.size;
  button.textContent = count ? `均线 ${count}` : "均线";
  button.classList.toggle("active", count > 0);
}

function visibleMaLines() {
  return MA_LINES.filter(([, key]) => state.visibleMAs.has(key));
}

function bindSidebarControls() {
  restoreProfileWidth();
  const pairs = [
    ["profileToggleBtn", "profileCloseBtn", "profile-collapsed"],
    ["watchlistToggleBtn", "watchlistCloseBtn", "watchlist-collapsed"],
  ];
  pairs.forEach(([toggleId, closeId, className]) => {
    const toggle = $(toggleId);
    const close = $(closeId);
    if (toggle) toggle.addEventListener("click", () => toggleSidebar(className));
    if (close) close.addEventListener("click", () => setSidebarCollapsed(className, true));
  });
  bindProfileResize();
  updateSidebarButtons();
}

function restoreProfileWidth() {
  const width = Number(localStorage.getItem(PROFILE_WIDTH_KEY));
  if (Number.isFinite(width)) setProfileWidth(width);
}

function bindProfileResize() {
  const handle = $("profileResizeHandle");
  const layout = document.querySelector(".tv-chart-layout");
  if (!handle || !layout) return;
  let dragging = false;
  let activePointerId = null;

  const resizeToPointer = (event) => {
    const rect = layout.getBoundingClientRect();
    setProfileWidth(event.clientX - rect.left);
    requestAnimationFrame(drawChart);
  };

  const finishResize = () => {
    if (!dragging) return;
    dragging = false;
    activePointerId = null;
    document.body.classList.remove("resizing-profile");
    localStorage.setItem(PROFILE_WIDTH_KEY, String(getProfileWidth()));
    drawChart();
  };

  handle.addEventListener("pointerdown", (event) => {
    if (document.body.classList.contains("profile-collapsed")) return;
    dragging = true;
    activePointerId = event.pointerId;
    handle.setPointerCapture(activePointerId);
    document.body.classList.add("resizing-profile");
    event.preventDefault();
  });

  handle.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    resizeToPointer(event);
  });

  handle.addEventListener("pointerup", (event) => {
    if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
    finishResize();
  });

  handle.addEventListener("pointercancel", () => {
    finishResize();
  });

  window.addEventListener("pointermove", (event) => {
    if (!dragging || event.pointerId !== activePointerId) return;
    resizeToPointer(event);
  });

  window.addEventListener("pointerup", (event) => {
    if (!dragging || event.pointerId !== activePointerId) return;
    if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
    finishResize();
  });
}

function setProfileWidth(width) {
  const next = Math.max(220, Math.min(520, Math.round(width)));
  document.body.style.setProperty("--profile-width", `${next}px`);
  document.querySelector(".tv-chart-layout")?.style.setProperty("--profile-width", `${next}px`);
}

function getProfileWidth() {
  const layout = document.querySelector(".tv-chart-layout");
  const raw = getComputedStyle(layout || document.body).getPropertyValue("--profile-width");
  return Number.parseInt(raw, 10) || 280;
}

function toggleSidebar(className) {
  setSidebarCollapsed(className, !document.body.classList.contains(className));
}

function setSidebarCollapsed(className, collapsed) {
  document.body.classList.toggle(className, collapsed);
  updateSidebarButtons();
  requestAnimationFrame(drawChart);
  window.setTimeout(drawChart, 220);
}

function updateSidebarButtons() {
  const profileCollapsed = document.body.classList.contains("profile-collapsed");
  const watchlistCollapsed = document.body.classList.contains("watchlist-collapsed");
  const profileBtn = $("profileToggleBtn");
  const watchlistBtn = $("watchlistToggleBtn");
  if (profileBtn) profileBtn.textContent = profileCollapsed ? "Profile +" : "Profile";
  if (watchlistBtn) watchlistBtn.textContent = watchlistCollapsed ? "Watchlist +" : "Watchlist";
}

async function loadWatchlist() {
  const query = new URLSearchParams({ watchlist: state.watchlist, sort: "signal_score", direction: "desc" });
  if (state.includeWeakObservation) query.set("include_watch", "1");
  if (state.screenTier) query.set("tier", state.screenTier);
  if (state.screenSource !== "all") query.set("source", state.screenSource);
  const data = await api(`/api/signals/latest?${query}`);
  state.rows = data.rows;
  syncSetupContext(state.code);
  syncChartMonitorButton();
  $("watchlistTitle").textContent = `${watchlistName()} · ${data.count}`;
  const live = data.realtime?.active && data.realtime?.quote_count
    ? ` · 盘中 ${data.realtime.quote_count}/${data.realtime.universe_count}`
    : "";
  $("watchlistTitle").textContent = `${watchlistName()} · ${data.count}${live}`;
  renderMiniRows();
  if (state.chart) {
    renderHeader();
    drawChart();
  }
}

function syncSetupContext(code) {
  const row = state.rows.find((item) => item.code === code);
  if (!row) return;
  state.setupEvent = row.setup_event_date || row.event_date || "";
  state.setupLabel = row.setup_status || row.setup_tags || row.activation_tags || "";
}

function renderMiniRows() {
  const wrap = $("miniRows");
  wrap.innerHTML = "";
  for (const row of state.rows.slice(0, 500)) {
    const btn = document.createElement("button");
    btn.className = `mini-row ${row.code === state.code ? "active" : ""}`;
    const change = displayChange(row);
    const live = row.realtime_available ? `<em class="live-pill">盘中</em>` : "";
    btn.innerHTML = `<span><b>${row.code}</b>${row.name}${live}</span><strong class="${pctClass(change)}">${fmt(change)}%</strong>`;
    btn.addEventListener("click", () => loadChart(row.code, true, "stock"));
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
  if (state.asset !== "stock" || state.sandbox.active) return;
  scheduleAutoRefresh(isChinaMarketOpen() ? AUTO_REFRESH_INTERVAL_MS : AUTO_REFRESH_RECHECK_MS);
}

async function refreshCurrentChart() {
  const oldTotal = state.chart?.rows?.length || 0;
  const wasAtRightEdge = !oldTotal || state.viewEnd >= oldTotal - 1;
  const visibleBars = Math.max(minVisibleBars(), state.viewEnd - state.viewStart || preferredVisibleBars());
  const query = new URLSearchParams();
  query.set("limit", "0");
  query.set("freq", state.frequency);
  state.chart = await api(`/api/chart/${state.code}?${query}`);
  state.asset = state.chart.stock?.asset_type === "index" ? "index" : "stock";
  state.frequency = state.chart.frequency === "weekly" ? "weekly" : "daily";
  fillChartChangePct(state.chart.rows);
  state.anchors = state.chart.anchors || [];
  const total = state.chart.rows.length;
  if (wasAtRightEdge) {
    state.viewEnd = total;
    state.viewStart = Math.max(0, total - visibleBars);
  } else {
    state.viewEnd = Math.min(total, state.viewEnd);
    state.viewStart = Math.max(0, Math.min(state.viewStart, state.viewEnd - minVisibleBars()));
  }
  renderHeader();
  syncTimeframeControls();
  renderMiniRows();
  drawChart();
}

async function runAutoRefresh() {
  if (document.visibilityState !== "visible" || state.asset !== "stock" || state.sandbox.active) {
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
    await Promise.all([refreshCurrentChart(), loadWatchlist()]);
  } catch (error) {
    console.error(error);
  } finally {
    state.autoRefreshInFlight = false;
    syncAutoRefresh();
  }
}

async function loadChart(code, reset = false, asset = state.asset) {
  clearSandboxState();
  state.code = code;
  syncSetupContext(code);
  state.asset = asset === "index" ? "index" : "stock";
  state.measurement = null;
  state.trendLines = [];
  state.activeTrendLineId = null;
  state.selectedTrendLineId = null;
  syncDrawingToolState();
  updateUrl();
  const query = new URLSearchParams();
  query.set("limit", "0");
  query.set("freq", state.frequency);
  if (state.asset === "index") query.set("asset", "index");
  state.chart = await api(`/api/chart/${code}?${query}`);
  state.asset = state.chart.stock?.asset_type === "index" ? "index" : "stock";
  document.body.classList.toggle("index-chart", state.asset === "index");
  state.frequency = state.chart.frequency === "weekly" ? "weekly" : "daily";
  fillChartChangePct(state.chart.rows);
  state.anchors = state.chart.anchors || [];
  loadProfile(code);
  const total = state.chart.rows.length;
  if (reset || state.viewEnd <= state.viewStart) {
    state.viewEnd = total;
    state.viewStart = Math.max(0, total - preferredVisibleBars());
  } else {
    state.viewEnd = Math.min(total, state.viewEnd);
    state.viewStart = Math.max(0, Math.min(state.viewStart, state.viewEnd - minVisibleBars()));
  }
  renderHeader();
  syncTimeframeControls();
  if (isIndexChart()) {
    state.rows = [];
    $("miniRows").innerHTML = "";
    $("watchlistTitle").textContent = "指数K线";
    setSidebarCollapsed("watchlist-collapsed", true);
  } else {
    if (!state.rows.length) loadWatchlist().catch((err) => console.error(err));
    else renderMiniRows();
  }
  hideContextMenu();
  drawChart();
  syncAutoRefresh();
}

function fillChartChangePct(rows) {
  rows.forEach((row, index) => {
    if (isNum(row.change_pct)) return;
    const prevClose = index > 0 ? Number(rows[index - 1].qfq_close) : NaN;
    const close = Number(row.qfq_close);
    row.change_pct = Number.isFinite(prevClose) && prevClose !== 0 && Number.isFinite(close)
      ? (close / prevClose - 1) * 100
      : null;
  });
}

async function loadProfile(code) {
  const targetCode = code;
  const content = $("profileContent");
  content.innerHTML = "";
  if (isIndexChart()) {
    renderIndexProfile(state.chart.stock || {});
    return;
  }
  try {
    const data = await api(`/api/profile/${encodeURIComponent(code)}`);
    if (state.code !== targetCode) return;
    renderProfile(data.profile || {});
  } catch (err) {
    console.error(err);
    if (state.code === targetCode) content.innerHTML = "";
  }
}

function renderIndexProfile(stock) {
  const content = $("profileContent");
  content.innerHTML = "";
  const title = document.createElement("div");
  title.className = "profile-title";
  title.innerHTML = `<strong>${escapeHtml(stock.name || stock.code || "指数")}</strong>`;
  content.appendChild(title);

  const grid = document.createElement("div");
  grid.className = "profile-kv";
  [
    ["代码", stock.code],
    ["市场", stock.market],
    ["角色", stock.role],
    ["来源", stock.source],
    ["20日", isNum(stock.ret20_pct) ? `${fmt(stock.ret20_pct)}%` : ""],
    ["基准", stock.base20_date],
  ].filter((item) => item[1]).forEach(([label, value]) => {
    grid.insertAdjacentHTML("beforeend", `<span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong>`);
  });
  content.appendChild(grid);
}

function renderProfile(profile) {
  const content = $("profileContent");
  content.innerHTML = "";
  if (!profile || !Object.keys(profile).length) return;

  const title = document.createElement("div");
  title.className = "profile-title";
  title.innerHTML = `<strong>${escapeHtml(profile.name || state.chart.stock.name || state.code)}</strong>`;
  content.appendChild(title);

  const meta = [
    ["行业", profile.external_industry],
    ["层级", profile.eastmoney_industry_hierarchy],
    ["产品", profile.product_names || profile.product_types],
  ].filter((item) => item[1]);
  if (meta.length) {
    const grid = document.createElement("div");
    grid.className = "profile-kv";
    meta.forEach(([label, value]) => {
      grid.insertAdjacentHTML("beforeend", `<span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong>`);
    });
    content.appendChild(grid);
  }

  const blocks = [
    ["主营", profile.main_business],
    ["题材", profile.concepts],
    ["标签", profile.other_tags],
    ["印象", profile.market_impression],
    ["核心竞争力", profile.core_competence],
    ["行业背景", profile.industry_background],
  ].filter((item) => item[1]);
  blocks.forEach(([label, value]) => {
    const block = document.createElement("div");
    block.className = "profile-block";
    block.innerHTML = `<span>${escapeHtml(label)}</span><p>${escapeHtml(value)}</p>`;
    content.appendChild(block);
  });
}

function renderHeader() {
  const stock = state.chart.stock;
  $("chartCode").textContent = stock.code;
  $("chartName").textContent = stock.name || "";
  const price = displayPrice(stock);
  const change = displayChange(stock);
  $("chartChange").textContent = `${fmt(price)}  ${fmt(change)}%${stock.realtime_available ? " 盘中" : ""}`;
  $("chartChange").className = `change ${pctClass(change)}`;
  syncChartMonitorButton();
  const last = state.chart.rows[state.chart.rows.length - 1] || {};
  renderAnchorChips();
  const avwapLegend = state.anchors.map((anchor, i) => `AVWAP${i + 1} ${anchor.slice(5)} ${fmt(last[`avwap_${i + 1}`])}`);
  if (isIndexChart()) {
    $("chartLegend").textContent = [
      ...visibleMaLines().map(([label, key]) => `${label} ${fmt(last[key])}`),
      `20日 ${fmt(stock.ret20_pct)}%`,
      stock.source || "",
      ...avwapLegend,
    ].filter(Boolean).join(" / ");
    $("chartMeta").textContent = `${stock.date || ""} / 指数K线 / 双指缩放 / 长按K线菜单`;
    return;
  }
  if (state.frequency !== "daily" || state.sandbox.active) {
    $("chartLegend").textContent = [
      ...visibleMaLines().map(([label, key]) => `${label} ${fmt(last[key])}`),
      state.sandbox.active ? `MACD ${fmt(last.macd_dif)} / ${fmt(last.macd_dea)} / ${fmt(last.macd_hist)}` : "",
      ...avwapLegend,
    ].filter(Boolean).join(" / ");
    $("chartMeta").textContent = `${stock.date || ""} / ${stock.signal_source || "无信号"} / Score ${fmt(stock.signal_score)}`;
    return;
  }
  const liveMeta = stock.realtime_available ? ` / 腾讯 ${stock.realtime_snapshot || ""}` : "";
  $("chartMeta").textContent = `${stock.date || ""} / ${stock.signal_source || "无信号"} / Score ${fmt(stock.signal_score)}${liveMeta}`;
  if (state.setupEvent) {
    $("chartMeta").textContent += ` / Setup ${state.setupEvent}${state.setupLabel ? ` ${state.setupLabel}` : ""}`;
  }
  $("chartLegend").textContent = [
    ...visibleMaLines().map(([label, key]) => `${label} ${fmt(last[key])}`),
    `RPS30 ${fmt(last.rps_30, 2)}`,
    `RPS50 ${fmt(last.rps_50, 2)}`,
    `RPS120 ${fmt(last.rps_120, 2)}`,
    `RPS250 ${fmt(last.rps_250, 2)}`,
    ...avwapLegend,
  ].join(" · ");
}

function renderAnchorChips() {
  const wrap = $("anchorChips");
  wrap.innerHTML = "";
  if (isIndexChart()) {
    const empty = document.createElement("span");
    empty.textContent = "指数K线";
    wrap.appendChild(empty);
    return;
  }
  if (!state.anchors.length) {
    const empty = document.createElement("span");
    empty.textContent = "右键K线设置";
    wrap.appendChild(empty);
    return;
  }
  state.anchors.forEach((anchor, i) => {
    const chip = document.createElement("span");
    chip.className = "anchor-chip";
    chip.style.borderColor = AVWAP_COLORS[i];
    chip.textContent = `A${i + 1} ${anchor}`;
    wrap.appendChild(chip);
  });
}

function drawChart() {
  if (!state.chart) return;
  const canvas = $("chartCanvas");
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(900, Math.floor(rect.width * dpr));
  canvas.height = Math.max(620, Math.floor(rect.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = canvas.width / dpr;
  const height = canvas.height / dpr;
  ctx.clearRect(0, 0, width, height);

  const rows = state.chart.rows.slice(state.viewStart, state.viewEnd);
  if (!rows.length) return;
  const hasRps = state.frequency === "daily" && !state.sandbox.active;
  const hasMacd = state.sandbox.active;
  const panels = hasRps
    ? {
        price: { y: 0, h: height * 0.62, fill: "#ffffff" },
        volume: { y: height * 0.62, h: height * 0.18, fill: "#ffffff" },
        rps: { y: height * 0.80, h: height * 0.20, fill: "#ffffff" },
      }
    : hasMacd
      ? {
          price: { y: 0, h: height * 0.58, fill: "#ffffff" },
          volume: { y: height * 0.58, h: height * 0.18, fill: "#ffffff" },
          macd: { y: height * 0.76, h: height * 0.24, fill: "#ffffff" },
        }
    : {
        price: { y: 0, h: height * 0.76, fill: "#ffffff" },
        volume: { y: height * 0.76, h: height * 0.24, fill: "#ffffff" },
      };
  Object.values(panels).forEach((panel) => drawPanel(ctx, width, panel));
  const pad = { l: 58, r: 70 };
  const step = (width - pad.l - pad.r) / rows.length;
  const candleW = Math.max(2, Math.min(13, step * 0.62));
  const x = (i) => pad.l + i * step + step / 2;
  state.layout = { rows, pad, step, width, height };
  drawMonthGridLines(ctx, rows, x, height);
  const activeMaLines = visibleMaLines();
  const prices = rows.flatMap((r) => [
    r.qfq_high,
    r.qfq_low,
    isNum(r.hhv200_drawdown_pct) ? r.qfq_low : null,
    isNum(r.low44_surge_pct) ? Number(r.qfq_high) * 1.05 : null,
    ...activeMaLines.map(([, key]) => r[key]),
    ...state.anchors.map((_, i) => r[`avwap_${i + 1}`]),
  ].filter(isNum));
  const pMin = Math.min(...prices) * 0.985;
  const pMax = Math.max(...prices) * 1.015;
  const priceTop = panels.price.y + 14;
  const priceHeight = panels.price.h - 28;
  const priceBottom = priceTop + priceHeight;
  const py = (v) => priceTop + (pMax - v) / (pMax - pMin) * priceHeight;
  const priceFromY = (y) => {
    const clampedY = Math.max(priceTop, Math.min(priceBottom, y));
    return pMax - (clampedY - priceTop) / priceHeight * (pMax - pMin);
  };
  Object.assign(state.layout, { priceFromY, py, priceTop, priceBottom });

  drawAnchorMarkers(ctx, rows, x, height);
  drawSetupMarker(ctx, rows, x, height);
  rows.forEach((r, i) => drawCandle(ctx, r, x(i), candleW, py));
  drawHighDrawdownMarkers(ctx, rows, x, py, priceTop, priceBottom);
  drawLow44SurgeMarkers(ctx, rows, x, py, priceTop, priceBottom);
  activeMaLines.forEach((line) => drawLine(ctx, rows, x, (r) => r[line[1]], py, line[2], [], 0.95));
  state.anchors.forEach((_, i) => drawLine(ctx, rows, x, (r) => r[`avwap_${i + 1}`], py, AVWAP_COLORS[i], [5, 4]));
  drawVolume(ctx, rows, panels.volume, x, candleW, pad, step);
  if (hasRps) drawRps(ctx, rows, panels.rps, x);
  if (hasMacd) drawMacd(ctx, rows, panels.macd, x, candleW);
  drawPriceAxis(ctx, width, panels.price, pMin, pMax);
  drawDateAxis(ctx, rows, width, height, pad, step);
  drawTrendLines(ctx, pad, step, py, priceTop, priceBottom, width);
  drawMeasurement(ctx, pad, step, py, priceTop, priceBottom, width);
  if (state.pointer) drawCrosshair(ctx, rows, width, height, pad, step, priceFromY, priceTop, priceBottom);
  drawMovingAverageLegend(ctx, state.pointer ? rowFromPointer(rows, pad, step) : rows[rows.length - 1], pad.l + 10, panels.price.y + 18);
  drawMarketCapLegend(ctx, state.chart.stock, pad.l + 10, panels.price.y + 40);
  if (hasRps) drawRpsLegend(ctx, state.pointer ? rowFromPointer(rows, pad, step) : rows[rows.length - 1], pad.l + 10, panels.rps.y + 14);
  if (hasMacd) drawMacdLegend(ctx, state.pointer ? rowFromPointer(rows, pad, step) : rows[rows.length - 1], pad.l + 10, panels.macd.y + 14);
}

function drawTrendLines(ctx, pad, step, py, priceTop, priceBottom, width) {
  if (!state.trendLines.length) return;
  ctx.save();
  ctx.beginPath();
  ctx.rect(pad.l, priceTop, width - pad.l - pad.r, priceBottom - priceTop);
  ctx.clip();
  state.trendLines.forEach((line) => {
    const x1 = pad.l + (line.start.index - state.viewStart) * step + step / 2;
    const x2 = pad.l + (line.end.index - state.viewStart) * step + step / 2;
    const y1 = py(line.start.price);
    const y2 = py(line.end.price);
    const selected = line.id === state.selectedTrendLineId;
    ctx.strokeStyle = "#2962ff";
    ctx.lineWidth = selected ? 2 : 1.5;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    if (selected) {
      [[x1, y1], [x2, y2]].forEach(([x, y]) => {
        ctx.beginPath();
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "#2962ff";
        ctx.lineWidth = 1.5;
        ctx.arc(x, y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
    }
  });
  ctx.restore();
}

function drawMeasurement(ctx, pad, step, py, priceTop, priceBottom, width) {
  const measurement = state.measurement;
  const readout = $("measureReadout");
  if (!measurement) {
    readout.classList.add("hidden");
    return;
  }

  const startVisibleIndex = measurement.start.index - state.viewStart;
  const endVisibleIndex = measurement.end.index - state.viewStart;
  const x1 = pad.l + startVisibleIndex * step + step / 2;
  const x2 = pad.l + endVisibleIndex * step + step / 2;
  const y1 = py(measurement.start.price);
  const y2 = py(measurement.end.price);

  ctx.save();
  ctx.beginPath();
  ctx.rect(pad.l, priceTop, width - pad.l - pad.r, priceBottom - priceTop);
  ctx.clip();
  ctx.fillStyle = "rgba(41,98,255,.10)";
  ctx.strokeStyle = "rgba(41,98,255,.88)";
  ctx.lineWidth = 1;
  ctx.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
  ctx.strokeRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
  ctx.setLineDash([]);
  [ [x1, y1], [x2, y2] ].forEach(([x, y]) => {
    ctx.beginPath();
    ctx.fillStyle = "#ffffff";
    ctx.strokeStyle = "#2962ff";
    ctx.arc(x, y, 3.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  });
  ctx.restore();

  const delta = measurement.end.price - measurement.start.price;
  const pct = measurement.start.price ? delta / measurement.start.price * 100 : null;
  const bars = Math.abs(measurement.end.index - measurement.start.index);
  const startDate = new Date(`${measurement.start.date}T00:00:00`);
  const endDate = new Date(`${measurement.end.date}T00:00:00`);
  const days = Math.round(Math.abs(endDate - startDate) / 86400000);
  const sign = delta > 0 ? "+" : "";
  readout.innerHTML = `<strong>${sign}${fmt(delta)} (${sign}${fmt(pct)}%)</strong><span>${bars} 根K线 · ${days} 天</span><small>${measurement.start.date} → ${measurement.end.date}</small>`;
  const labelWidth = 188;
  const labelX = x2 > width * 0.72 ? x2 - labelWidth - 12 : x2 + 12;
  const labelY = y2 > priceTop + 82 ? y2 - 70 : y2 + 12;
  readout.style.left = `${Math.max(46, Math.min(width - labelWidth - 8, labelX))}px`;
  readout.style.top = `${Math.max(priceTop + 6, Math.min(priceBottom - 68, labelY))}px`;
  readout.classList.remove("hidden");
}

function drawAnchorMarkers(ctx, rows, x, height) {
  if (!state.anchors.length) return;
  rows.forEach((r, i) => {
    const anchorIndex = state.anchors.indexOf(r.date);
    if (anchorIndex < 0) return;
    const cx = x(i);
    ctx.strokeStyle = AVWAP_COLORS[anchorIndex];
    ctx.fillStyle = AVWAP_COLORS[anchorIndex];
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 5]);
    ctx.beginPath();
    ctx.moveTo(cx, 0);
    ctx.lineTo(cx, height);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.font = "11px Consolas, monospace";
    ctx.textAlign = "center";
    ctx.fillText(`A${anchorIndex + 1}`, cx, 14);
  });
}

function drawSetupMarker(ctx, rows, x, height) {
  if (!state.setupEvent) return;
  const index = rows.findIndex((row) => row.date === state.setupEvent);
  if (index < 0) return;
  const cx = x(index);
  ctx.save();
  ctx.strokeStyle = "#f59e0b";
  ctx.fillStyle = "#f59e0b";
  ctx.lineWidth = 1.4;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(cx, 0);
  ctx.lineTo(cx, height);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.font = "11px sans-serif";
  ctx.textAlign = "left";
  ctx.fillText(`SETUP ${state.setupLabel || ""}`.trim(), Math.min(cx + 4, ctx.canvas.width - 110), 28);
  ctx.restore();
}

function drawPanel(ctx, width, panel) {
  ctx.fillStyle = panel.fill;
  ctx.fillRect(0, panel.y, width, panel.h);
  ctx.strokeStyle = "#e6e8ef";
  for (let i = 1; i < 5; i++) {
    const y = panel.y + panel.h * i / 5;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }
}

function drawMonthGridLines(ctx, rows, x, height) {
  ctx.save();
  ctx.strokeStyle = "rgba(100,116,139,.18)";
  ctx.lineWidth = 1;
  rows.forEach((row, index) => {
    if (index === 0) return;
    const prevMonth = String(rows[index - 1].date || "").slice(0, 7);
    const month = String(row.date || "").slice(0, 7);
    if (!month || month === prevMonth) return;
    const gx = x(index) - (x(index) - x(index - 1)) / 2;
    ctx.beginPath();
    ctx.moveTo(gx, 0);
    ctx.lineTo(gx, height);
    ctx.stroke();
  });
  ctx.restore();
}

function drawCandle(ctx, r, cx, w, py) {
  const up = r.qfq_close >= r.qfq_open;
  ctx.strokeStyle = up ? "#CC6F47" : "#71B436";
  ctx.fillStyle = ctx.strokeStyle;
  ctx.beginPath();
  ctx.moveTo(cx, py(r.qfq_high));
  ctx.lineTo(cx, py(r.qfq_low));
  ctx.stroke();
  const y1 = py(Math.max(r.qfq_open, r.qfq_close));
  const y2 = py(Math.min(r.qfq_open, r.qfq_close));
  ctx.fillRect(cx - w / 2, y1, w, Math.max(1, y2 - y1));
  if (r.synthetic) {
    ctx.save();
    ctx.strokeStyle = "#111827";
    ctx.setLineDash([3, 3]);
    ctx.strokeRect(cx - w / 2 - 1, y1 - 1, w + 2, Math.max(3, y2 - y1 + 2));
    ctx.restore();
  }
}

function drawHighDrawdownMarkers(ctx, rows, x, py, priceTop, priceBottom) {
  const markers = rows
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => isNum(row.hhv200_drawdown_pct) && isNum(row.qfq_low));
  if (!markers.length) return;

  ctx.save();
  ctx.font = "10px Consolas, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  markers.forEach(({ row, index }) => {
    const label = `${fmt(row.hhv200_drawdown_pct, 2)}%`;
    const cx = x(index);
    const recentMarker = index >= rows.length - 7;
    const offset = recentMarker ? 36 : 18;
    const cy = Math.min(priceBottom - 9, Math.max(priceTop + 9, py(Number(row.qfq_low)) + offset));
    const width = ctx.measureText(label).width + 6;
    ctx.fillStyle = "rgba(255,255,255,.72)";
    ctx.fillRect(cx - width / 2, cy - 7, width, 14);
    ctx.fillStyle = "rgba(207,45,52,.78)";
    ctx.fillText(label, cx, cy + 1);
  });
  ctx.restore();
}

function drawLow44SurgeMarkers(ctx, rows, x, py, priceTop, priceBottom) {
  const markers = rows
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => isNum(row.low44_surge_pct) && isNum(row.qfq_low));
  if (!markers.length) return;

  ctx.save();
  ctx.lineWidth = 1.2;
  markers.forEach(({ row, index }) => {
    const cx = x(index);
    const cy = Math.min(priceBottom - 10, Math.max(priceTop + 10, py(Number(row.qfq_high) * 1.05)));
    ctx.fillStyle = "#dc2626";
    ctx.strokeStyle = "#991b1b";
    ctx.beginPath();
    ctx.moveTo(cx - 1, cy + 8);
    ctx.lineTo(cx - 1, cy - 8);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(cx, cy - 8);
    ctx.lineTo(cx + 11, cy - 4);
    ctx.lineTo(cx, cy);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "rgba(255,255,255,.9)";
    ctx.beginPath();
    ctx.arc(cx - 1, cy + 8, 2.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  });
  ctx.restore();
}

function drawLine(ctx, rows, x, get, y, color, dash = [], width = 1.2) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.beginPath();
  let started = false;
  rows.forEach((r, i) => {
    const v = get(r);
    if (!isNum(v)) return;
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

function drawMovingAverageLegend(ctx, row, left, top) {
  if (!row) return;
  const items = visibleMaLines().map(([label, key, color]) => ({ label, value: row[key], color }));
  state.anchors.forEach((anchor, i) => {
    items.push({ label: `AVWAP${i + 1}`, value: row[`avwap_${i + 1}`], color: AVWAP_COLORS[i] });
  });

  ctx.save();
  ctx.font = "12px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  let x = left;
  items.forEach((item) => {
    const text = `${item.label} ${fmt(item.value)}`;
    ctx.fillStyle = "rgba(255,255,255,.82)";
    ctx.fillRect(x - 4, top - 10, ctx.measureText(text).width + 8, 20);
    ctx.fillStyle = item.color;
    ctx.fillText(text, x, top);
    x += ctx.measureText(text).width + 18;
  });
  ctx.restore();
}

function drawMarketCapLegend(ctx, stock, left, top) {
  if (!stock || (!isNum(stock.total_market_cap) && !isNum(stock.float_market_cap))) return;
  const items = [
    ["总市值", stock.total_market_cap],
    ["流通", stock.float_market_cap],
  ].filter(([, value]) => isNum(value));
  if (!items.length) return;

  const text = items.map(([label, value]) => `${label} ${fmtMarketCap(value)}`).join(" / ");
  ctx.save();
  ctx.font = "12px Consolas, 'Microsoft YaHei', monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  const width = ctx.measureText(text).width + 10;
  ctx.fillStyle = "rgba(255,255,255,.84)";
  ctx.fillRect(left - 4, top - 10, width, 20);
  ctx.fillStyle = "#334155";
  ctx.fillText(text, left, top);
  ctx.restore();
}

function drawVolume(ctx, rows, panel, x, w, pad, step) {
  const maxVol = Math.max(1, ...rows.flatMap((r) => [r.volume, r.mavol50].filter(isNum)));
  const y = (v) => panel.y + panel.h - 4 - (v || 0) / maxVol * (panel.h - 18);
  rows.forEach((r, i) => {
    const h = (r.volume || 0) / maxVol * (panel.h - 18);
    ctx.fillStyle = r.volume_color || (r.qfq_close >= r.qfq_open ? "#8A8A8A" : "#F3E7A3");
    ctx.globalAlpha = 0.72;
    ctx.fillRect(x(i) - w / 2, panel.y + panel.h - h - 4, w, h);
    ctx.globalAlpha = 1;
  });
  drawLine(ctx, rows, x, (r) => r.mavol50, y, "#f59e0b");
  drawVolumeLegend(ctx, state.pointer ? rowFromPointer(rows, pad, step) : rows[rows.length - 1], pad.l + 10, panel.y + 13);
}

function drawRps(ctx, rows, panel, x) {
  const scale = rpsScale(rows);
  const y = (v) => panel.y + 10 + (scale.max - v) / (scale.max - scale.min) * (panel.h - 24);
  drawRpsAxis(ctx, panel, scale, y);
  RPS_LINES.forEach((line) => {
    drawLine(ctx, rows, x, (r) => r[line[1]], y, line[2]);
    drawThresholdSegments(ctx, rows, x, (r) => r[line[1]], y, 90, "#ef4444");
  });
  if (scale.min <= 90 && scale.max >= 90) {
    ctx.strokeStyle = "#ef4444";
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(0, y(90));
    ctx.lineTo(ctx.canvas.width, y(90));
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

function rpsScale(rows) {
  const values = rows.flatMap((row) => RPS_LINES.map(([, key]) => row[key]).filter(isNum)).map(Number);
  if (!values.length) return { min: 0, max: 100, ticks: [0, 20, 40, 60, 80, 100] };
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const interval = rawMin >= 85 ? 2 : rawMin >= 70 ? 5 : 10;
  let min = Math.max(0, Math.floor((rawMin - interval) / interval) * interval);
  let max = Math.min(100, Math.ceil((rawMax + interval) / interval) * interval);
  if (max - min < interval * 4) {
    const center = (rawMin + rawMax) / 2;
    min = Math.max(0, Math.floor((center - interval * 2) / interval) * interval);
    max = Math.min(100, min + interval * 4);
    if (max === 100) min = Math.max(0, max - interval * 4);
  }
  const ticks = [];
  for (let v = min; v <= max + 0.0001; v += interval) ticks.push(v);
  return { min, max, ticks };
}

function drawRpsAxis(ctx, panel, scale, y) {
  ctx.save();
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  scale.ticks.forEach((tick) => {
    const ty = y(tick);
    ctx.strokeStyle = tick === 90 ? "rgba(239,68,68,.35)" : "rgba(148,163,184,.22)";
    ctx.setLineDash(tick === 90 ? [4, 4] : []);
    ctx.beginPath();
    ctx.moveTo(0, ty);
    ctx.lineTo(ctx.canvas.width, ty);
    ctx.stroke();
    ctx.fillStyle = tick === 90 ? "#ef4444" : "#64748b";
    ctx.fillText(String(tick), ctx.canvas.width - 8, ty);
  });
  ctx.setLineDash([]);
  ctx.fillStyle = "#64748b";
  ctx.textAlign = "left";
  ctx.fillText(`RPS ${scale.min}-${scale.max}`, 10, panel.y + 13);
  ctx.restore();
}

function drawThresholdSegments(ctx, rows, x, get, y, threshold, color) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  let started = false;
  rows.forEach((r, i) => {
    const v = get(r);
    if (!isNum(v) || Number(v) <= threshold) {
      started = false;
      return;
    }
    if (!started) {
      ctx.moveTo(x(i), y(v));
      started = true;
    } else {
      ctx.lineTo(x(i), y(v));
    }
  });
  ctx.stroke();
  ctx.restore();
}

function drawRpsLegend(ctx, row, left, top) {
  if (!row) return;
  ctx.save();
  ctx.font = "12px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  let x = left;
  RPS_LINES.forEach(([label, key, color]) => {
    const value = row[key];
    const text = `${label} ${fmt(value, 2)}`;
    ctx.fillStyle = "rgba(255,255,255,.84)";
    ctx.fillRect(x - 4, top - 10, ctx.measureText(text).width + 8, 20);
    ctx.fillStyle = Number(value) > 90 ? "#ef4444" : color;
    ctx.fillText(text, x, top);
    x += ctx.measureText(text).width + 16;
  });
  ctx.restore();
}

function drawMacd(ctx, rows, panel, x, candleW) {
  const values = rows.flatMap((row) => [row.macd_dif, row.macd_dea, row.macd_hist].filter(isNum).map(Number));
  const maxAbs = Math.max(0.01, ...values.map((value) => Math.abs(value)));
  const top = panel.y + 12;
  const bottom = panel.y + panel.h - 12;
  const zeroY = top + (bottom - top) / 2;
  const y = (value) => zeroY - Number(value || 0) / maxAbs * (bottom - top) * 0.45;

  ctx.save();
  ctx.strokeStyle = "rgba(148,163,184,.35)";
  ctx.beginPath();
  ctx.moveTo(0, zeroY);
  ctx.lineTo(ctx.canvas.width, zeroY);
  ctx.stroke();
  rows.forEach((row, i) => {
    if (!isNum(row.macd_hist)) return;
    const value = Number(row.macd_hist);
    ctx.fillStyle = value >= 0 ? "#CC6F47" : "#71B436";
    const barTop = Math.min(zeroY, y(value));
    const barHeight = Math.max(1, Math.abs(y(value) - zeroY));
    ctx.globalAlpha = 0.72;
    ctx.fillRect(x(i) - candleW / 2, barTop, candleW, barHeight);
    ctx.globalAlpha = 1;
  });
  drawLine(ctx, rows, x, (row) => row.macd_dif, y, "#2563eb", [], 1);
  drawLine(ctx, rows, x, (row) => row.macd_dea, y, "#f59e0b", [], 1);
  ctx.fillStyle = "#64748b";
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.fillText("MACD", 10, panel.y + 13);
  ctx.restore();
}

function drawMacdLegend(ctx, row, left, top) {
  if (!row) return;
  const items = [
    { label: "DIF", value: row.macd_dif, color: "#2563eb" },
    { label: "DEA", value: row.macd_dea, color: "#f59e0b" },
    { label: "HIST", value: row.macd_hist, color: Number(row.macd_hist) >= 0 ? "#CC6F47" : "#71B436" },
  ];
  ctx.save();
  ctx.font = "12px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  let x = left;
  items.forEach((item) => {
    const text = `${item.label} ${fmt(item.value)}`;
    ctx.fillStyle = "rgba(255,255,255,.84)";
    ctx.fillRect(x - 4, top - 10, ctx.measureText(text).width + 8, 20);
    ctx.fillStyle = item.color;
    ctx.fillText(text, x, top);
    x += ctx.measureText(text).width + 16;
  });
  ctx.restore();
}

function drawVolumeLegend(ctx, row, left, top) {
  if (!row) return;
  const items = [
    { label: "VOL", value: row.volume, color: row.volume_color || "#6b7280" },
    { label: "MAVOL50", value: row.mavol50, color: "#f59e0b" },
    { label: "换手", value: row.turnover_rate, color: "#475569", digits: 2, suffix: "%" },
  ];
  ctx.save();
  ctx.font = "12px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  let x = left;
  items.forEach((item) => {
    const text = `${item.label} ${fmt(item.value, item.digits ?? 0)}${item.suffix || ""}`;
    ctx.fillStyle = "rgba(255,255,255,.84)";
    ctx.fillRect(x - 4, top - 10, ctx.measureText(text).width + 8, 20);
    ctx.fillStyle = item.color;
    ctx.fillText(text, x, top);
    x += ctx.measureText(text).width + 16;
  });
  ctx.restore();
}

function drawPriceAxis(ctx, width, panel, min, max) {
  ctx.fillStyle = "#4b5563";
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "right";
  for (let i = 0; i <= 4; i++) {
    const v = max - (max - min) * i / 4;
    ctx.fillText(v.toFixed(2), width - 8, panel.y + 14 + (panel.h - 28) * i / 4);
  }
}

function drawDateAxis(ctx, rows, width, height, pad, step) {
  ctx.fillStyle = "#6b7280";
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "center";
  const stride = Math.max(12, Math.floor(rows.length / 7));
  rows.forEach((r, i) => {
    if (i % stride === 0 || i === rows.length - 1) ctx.fillText(r.date.slice(5), pad.l + i * step + step / 2, height - 6);
  });
}

function drawCrosshair(ctx, rows, width, height, pad, step, priceFromY, priceTop, priceBottom) {
  const idx = indexFromX(state.pointer.x, rows.length, pad, step);
  const r = rows[idx];
  const cx = pad.l + idx * step + step / 2;
  const priceLabelY = Math.max(priceTop, Math.min(priceBottom, state.pointer.y));
  const pointerPrice = priceFromY(state.pointer.y);
  ctx.strokeStyle = "rgba(107,114,128,.65)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(cx, 0);
  ctx.lineTo(cx, height);
  ctx.moveTo(0, state.pointer.y);
  ctx.lineTo(width, state.pointer.y);
  ctx.stroke();
  ctx.setLineDash([]);
  showTooltipAt(r, state.pointer.x, state.pointer.y);
  drawDateCrosshairLabel(ctx, r.date, cx, width, height);
  if (state.pointer.y >= priceTop && state.pointer.y <= priceBottom) {
    ctx.fillStyle = "#ef4444";
    ctx.fillRect(width - 68, priceLabelY - 10, 60, 20);
    ctx.fillStyle = "#fff";
    ctx.font = "11px Consolas, monospace";
    ctx.textAlign = "center";
    ctx.fillText(fmt(pointerPrice), width - 38, priceLabelY + 4);
  }
}

function drawDateCrosshairLabel(ctx, date, cx, width, height) {
  const text = String(date || "--");
  ctx.save();
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const labelW = Math.max(86, ctx.measureText(text).width + 14);
  const x = Math.max(4, Math.min(width - labelW - 4, cx - labelW / 2));
  const y = height - 25;
  ctx.fillStyle = "#111827";
  ctx.fillRect(x, y, labelW, 19);
  ctx.fillStyle = "#fff";
  ctx.fillText(text, x + labelW / 2, y + 10);
  ctx.restore();
}

function onWheel(event) {
  event.preventDefault();
  hideContextMenu();
  const total = state.chart.rows.length;
  const rect = $("chartCanvas").getBoundingClientRect();
  const pad = { l: 58, r: 70 };
  const visible = state.viewEnd - state.viewStart;
  const cursorRatio = Math.min(1, Math.max(0, (event.clientX - rect.left - pad.l) / (rect.width - pad.l - pad.r)));
  const center = state.viewStart + visible * cursorRatio;
  const factor = event.deltaY > 0 ? 1.14 : 0.86;
  const nextVisible = Math.max(minVisibleBars(), Math.min(total, Math.round(visible * factor)));
  state.viewStart = Math.round(center - nextVisible * cursorRatio);
  state.viewEnd = state.viewStart + nextVisible;
  clampView();
  drawChart();
}

function onPointerDown(event) {
  if (event.button !== 0) return;
  hideContextMenu();
  const canvas = $("chartCanvas");
  canvas.setPointerCapture(event.pointerId);
  if (event.pointerType === "touch") {
    rememberTouchPointer(event);
    if (!state.measureMode && !state.trendLineMode && state.touch.pointers.size === 1) {
      scheduleLongPress(event);
    }
    if (state.touch.pointers.size >= 2) {
      clearLongPress();
      startPinchGesture();
      state.drag = null;
      event.preventDefault();
      return;
    }
  }
  if (state.measureMode) {
    const point = measurePointFromEvent(event);
    if (!point) return;
    state.drag = null;
    state.measurement = { start: point, end: point, dragging: true };
    state.pointer = { x: point.x, y: point.y };
    drawChart();
    return;
  }
  if (state.trendLineMode) {
    const point = measurePointFromEvent(event);
    if (!point) return;
    const line = {
      id: state.trendLineSequence++,
      start: point,
      end: point,
      dragging: true,
    };
    state.trendLines.push(line);
    state.activeTrendLineId = line.id;
    state.selectedTrendLineId = line.id;
    state.drag = null;
    state.pointer = { x: point.x, y: point.y };
    syncDrawingToolState();
    drawChart();
    return;
  }
  state.drag = { x: event.clientX, start: state.viewStart, end: state.viewEnd };
}

function onPointerMove(event) {
  if (event.pointerType === "touch") {
    rememberTouchPointer(event);
    if (state.touch.pinch && state.touch.pointers.size >= 2) {
      clearLongPress();
      updatePinchGesture();
      drawChart();
      event.preventDefault();
      return;
    }
    if (touchMovedBeyondTolerance(event)) clearLongPress();
  }
  const rect = $("chartCanvas").getBoundingClientRect();
  state.pointer = { x: event.clientX - rect.left, y: event.clientY - rect.top };
  if (state.measurement?.dragging) {
    const point = measurePointFromEvent(event);
    if (point) state.measurement.end = point;
  } else if (state.activeTrendLineId !== null) {
    const point = measurePointFromEvent(event);
    const line = state.trendLines.find((item) => item.id === state.activeTrendLineId);
    if (point && line) line.end = point;
  } else if (state.drag) {
    const visible = state.drag.end - state.drag.start;
    const barsPerPx = visible / Math.max(1, rect.width - 128);
    const delta = Math.round((state.drag.x - event.clientX) * barsPerPx);
    state.viewStart = state.drag.start + delta;
    state.viewEnd = state.drag.end + delta;
    clampView();
  }
  drawChart();
}

function onPointerUp(event) {
  if (event.pointerType === "touch") {
    clearLongPress();
    state.touch.pointers.delete(event.pointerId);
    if (state.touch.pointers.size < 2) state.touch.pinch = null;
  }
  if (state.measurement?.dragging) {
    const point = measurePointFromEvent(event);
    if (point) state.measurement.end = point;
    state.measurement.dragging = false;
  }
  if (state.activeTrendLineId !== null) {
    const point = measurePointFromEvent(event);
    const line = state.trendLines.find((item) => item.id === state.activeTrendLineId);
    if (point && line) line.end = point;
    if (line) {
      line.dragging = false;
      const tooShort = Math.hypot(line.end.x - line.start.x, line.end.y - line.start.y) < 4;
      if (tooShort) {
        state.trendLines = state.trendLines.filter((item) => item.id !== line.id);
        state.selectedTrendLineId = null;
      }
    }
    state.activeTrendLineId = null;
    syncDrawingToolState();
  }
  state.drag = null;
  drawChart();
}

function onPointerCancel(event) {
  if (event.pointerType === "touch") {
    clearLongPress();
    state.touch.pointers.delete(event.pointerId);
    state.touch.pinch = null;
  }
  state.drag = null;
  drawChart();
}

function rememberTouchPointer(event) {
  const previous = state.touch.pointers.get(event.pointerId);
  state.touch.pointers.set(event.pointerId, {
    clientX: event.clientX,
    clientY: event.clientY,
    startX: previous?.startX ?? event.clientX,
    startY: previous?.startY ?? event.clientY,
  });
}

function touchMovedBeyondTolerance(event) {
  const point = state.touch.pointers.get(event.pointerId);
  if (!point) return false;
  return Math.hypot(event.clientX - point.startX, event.clientY - point.startY) > LONG_PRESS_MOVE_TOLERANCE;
}

function scheduleLongPress(event) {
  clearLongPress();
  const start = { pointerId: event.pointerId, clientX: event.clientX, clientY: event.clientY };
  state.touch.longPress = {
    ...start,
    timer: window.setTimeout(() => {
      const active = state.touch.pointers.get(start.pointerId);
      if (!active) return;
      state.drag = null;
      state.pointer = null;
      showChartContextMenuAt(start.clientX, start.clientY);
      state.touch.longPress = null;
      drawChart();
    }, LONG_PRESS_MS),
  };
}

function clearLongPress() {
  if (!state.touch.longPress) return;
  window.clearTimeout(state.touch.longPress.timer);
  state.touch.longPress = null;
}

function startPinchGesture() {
  const points = [...state.touch.pointers.values()].slice(0, 2);
  const distance = pointerDistance(points);
  if (!distance || !state.chart?.rows.length) return;
  const rect = $("chartCanvas").getBoundingClientRect();
  const pad = state.layout?.pad || { l: 58, r: 70 };
  const visible = state.viewEnd - state.viewStart;
  const centerX = (points[0].clientX + points[1].clientX) / 2;
  const cursorRatio = Math.min(1, Math.max(0, (centerX - rect.left - pad.l) / (rect.width - pad.l - pad.r)));
  state.touch.pinch = {
    distance,
    visible,
    cursorRatio,
    center: state.viewStart + visible * cursorRatio,
  };
}

function updatePinchGesture() {
  const pinch = state.touch.pinch;
  const points = [...state.touch.pointers.values()].slice(0, 2);
  if (!pinch || points.length < 2 || !state.chart?.rows.length) return;
  const nextDistance = pointerDistance(points);
  if (!nextDistance) return;
  const total = state.chart.rows.length;
  const nextVisible = Math.max(
    minVisibleBars(),
    Math.min(total, Math.round(pinch.visible * (pinch.distance / nextDistance)))
  );
  state.viewStart = Math.round(pinch.center - nextVisible * pinch.cursorRatio);
  state.viewEnd = state.viewStart + nextVisible;
  clampView();
}

function pointerDistance(points) {
  if (points.length < 2) return 0;
  return Math.hypot(points[0].clientX - points[1].clientX, points[0].clientY - points[1].clientY);
}

function measurePointFromEvent(event) {
  if (!state.layout || !state.chart) return null;
  const rect = $("chartCanvas").getBoundingClientRect();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top;
  const { rows, pad, step, priceTop, priceBottom, priceFromY } = state.layout;
  if (y < priceTop || y > priceBottom) return null;
  const visibleIndex = indexFromX(x, rows.length, pad, step);
  const index = state.viewStart + visibleIndex;
  const row = state.chart.rows[index];
  if (!row) return null;
  return {
    index,
    date: row.date,
    price: priceFromY(y),
    x: pad.l + visibleIndex * step + step / 2,
    y,
  };
}

function onContextMenu(event) {
  event.preventDefault();
  event.stopPropagation();
  showChartContextMenuAt(event.clientX, event.clientY);
}

function showChartContextMenuAt(clientX, clientY) {
  const row = rowFromClientX(clientX);
  if (!row) return;
  state.contextRow = row;
  const exists = state.anchors.includes(row.date);
  const button = $("toggleAnchorBtn");
  const sandboxButton = $("startSandboxBtn");
  const monitorButton = $("openContextMonitorBtn");
  $("contextDate").textContent = `${state.code} · ${row.date}`;
  if (isIndexChart()) {
    button.disabled = true;
    button.textContent = "指数暂不设置 anchor";
    sandboxButton.disabled = true;
    monitorButton.disabled = true;
    monitorButton.textContent = "指数暂不监控";
    sandboxButton.textContent = "指数暂不沙盘推演";
  } else {
    button.disabled = !exists && state.anchors.length >= 3;
    button.textContent = exists ? "取消这天 anchor day" : (button.disabled ? "最多 3 个 anchor day" : "设为 anchor day");
    sandboxButton.disabled = state.frequency !== "daily" || state.sandbox.active;
    monitorButton.disabled = manualWatchlists().length === 0;
    monitorButton.textContent = monitorButton.disabled ? "没有可用股票池" : "监控设置";
    sandboxButton.textContent = state.sandbox.active ? "沙盘进行中" : "沙盘推演";
  }
  renderContextWatchlistOptions();

  const shellRect = document.querySelector(".tv-chart-shell").getBoundingClientRect();
  const menu = $("chartContextMenu");
  menu.classList.remove("hidden");
  const x = clientX - shellRect.left;
  const y = clientY - shellRect.top;
  const menuWidth = menu.offsetWidth || 210;
  const menuHeight = menu.offsetHeight || 184;
  menu.style.left = `${Math.max(8, Math.min(shellRect.width - menuWidth - 8, x))}px`;
  menu.style.top = `${Math.max(8, Math.min(shellRect.height - menuHeight - 8, y))}px`;
  return true;
}

function startSandboxFromContext() {
  const row = state.contextRow;
  if (isIndexChart()) return;
  if (!row || !state.chart || state.frequency !== "daily" || state.sandbox.active) return;
  const sourceRows = state.chart.rows;
  const index = sourceRows.findIndex((item) => item.date === row.date);
  if (index < 0) return;

  state.sandbox.active = true;
  state.sandbox.originalRows = sourceRows.map((item) => ({ ...item }));
  state.sandbox.startDate = row.date;
  state.sandbox.virtualRows = [];
  state.chart.rows = sourceRows.slice(0, index + 1).map((item) => ({ ...item }));
  state.viewEnd = state.chart.rows.length;
  state.viewStart = Math.max(0, state.viewEnd - preferredVisibleBars());
  syncAutoRefresh();
  hideContextMenu();
  updateSandboxPanel();
  renderHeader();
  drawChart();
}

function clearSandboxState() {
  state.sandbox.active = false;
  state.sandbox.originalRows = null;
  state.sandbox.startDate = "";
  state.sandbox.virtualRows = [];
  const panel = $("sandboxPanel");
  if (panel) panel.classList.add("hidden");
}

function exitSandbox(restoreRows = true) {
  if (!state.sandbox.active) return;
  if (restoreRows && state.chart && state.sandbox.originalRows) {
    state.chart.rows = state.sandbox.originalRows.map((item) => ({ ...item }));
    state.viewEnd = state.chart.rows.length;
    state.viewStart = Math.max(0, state.viewEnd - preferredVisibleBars());
  }
  clearSandboxState();
  renderHeader();
  drawChart();
  syncAutoRefresh();
}

function updateSandboxPanel() {
  const panel = $("sandboxPanel");
  if (!panel || !state.sandbox.active || !state.chart?.rows.length) {
    if (panel) panel.classList.add("hidden");
    return;
  }
  const last = state.chart.rows[state.chart.rows.length - 1];
  panel.classList.remove("hidden");
  $("sandboxStatus").textContent = `${state.sandbox.startDate} -> ${last.date} / 虚拟 ${state.sandbox.virtualRows.length} 天`;
  $("sandboxDate").value = nextTradingDate(last.date);
  $("sandboxOpen").value = inputNumber(last.qfq_open);
  $("sandboxHigh").value = inputNumber(last.qfq_high);
  $("sandboxLow").value = inputNumber(last.qfq_low);
  $("sandboxClose").value = inputNumber(last.qfq_close);
  $("sandboxVolume").value = Number.isFinite(Number(last.volume)) ? String(Math.round(Number(last.volume))) : "";
  $("sandboxAmount").value = Number.isFinite(Number(last.amount)) ? String(Math.round(Number(last.amount))) : "";
  $("sandboxUndoBtn").disabled = state.sandbox.virtualRows.length === 0;
}

function inputNumber(value) {
  return Number.isFinite(Number(value)) ? Number(value).toFixed(2) : "";
}

function nextTradingDate(dateText) {
  const date = new Date(`${dateText}T00:00:00`);
  do {
    date.setDate(date.getDate() + 1);
  } while (date.getDay() === 0 || date.getDay() === 6);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function submitSandboxDay(event) {
  event.preventDefault();
  if (!state.sandbox.active || !state.chart?.rows.length) return;
  const open = readPositiveInput("sandboxOpen", "开盘价");
  const high = readPositiveInput("sandboxHigh", "最高价");
  const low = readPositiveInput("sandboxLow", "最低价");
  const close = readPositiveInput("sandboxClose", "收盘价");
  const volume = readNonNegativeInput("sandboxVolume", "成交量");
  let amount = readOptionalNonNegativeInput("sandboxAmount");
  if ([open, high, low, close, volume].some((value) => value === null) || amount === null) return;
  if (high < Math.max(open, close, low) || low > Math.min(open, close, high)) {
    alert("价格关系不合法：最高价需要不低于开盘/收盘/最低价，最低价需要不高于开盘/收盘/最高价。");
    return;
  }
  if (!Number.isFinite(amount)) amount = ((high + low + close) / 3) * volume * 100;

  const prev = state.chart.rows[state.chart.rows.length - 1];
  const row = {
    date: $("sandboxDate").value,
    raw_close: close,
    qfq_open: open,
    qfq_high: high,
    qfq_low: low,
    qfq_close: close,
    amount,
    volume,
    turnover_rate: prev.turnover_rate ?? null,
    rps_30: null,
    rps_50: null,
    rps_120: null,
    rps_250: null,
    synthetic: true,
  };
  state.sandbox.virtualRows.push(row);
  state.chart.rows.push(row);
  recalculateSandboxIndicators();
  state.viewEnd = state.chart.rows.length;
  state.viewStart = Math.max(0, state.viewEnd - preferredVisibleBars());
  updateSandboxPanel();
  renderHeader();
  drawChart();
}

function undoSandboxDay() {
  if (!state.sandbox.active || !state.sandbox.virtualRows.length) return;
  state.sandbox.virtualRows.pop();
  state.chart.rows.pop();
  recalculateSandboxIndicators();
  state.viewEnd = state.chart.rows.length;
  state.viewStart = Math.max(0, state.viewEnd - preferredVisibleBars());
  updateSandboxPanel();
  renderHeader();
  drawChart();
}

function readPositiveInput(id, label) {
  const value = Number($(id).value);
  if (!Number.isFinite(value) || value <= 0) {
    alert(`${label}需要大于 0`);
    return null;
  }
  return value;
}

function readNonNegativeInput(id, label) {
  const value = Number($(id).value);
  if (!Number.isFinite(value) || value < 0) {
    alert(`${label}不能小于 0`);
    return null;
  }
  return value;
}

function readOptionalNonNegativeInput(id) {
  const raw = $(id).value.trim();
  if (!raw) return Number.NaN;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) {
    alert("成交额不能小于 0");
    return null;
  }
  return value;
}

function recalculateSandboxIndicators() {
  const rows = state.chart?.rows || [];
  const closes = rows.map((row) => Number(row.qfq_close));
  const volumes = rows.map((row) => Number(row.volume || 0));
  const ema9 = emaSeries(closes, 9);
  const ema21 = emaSeries(closes, 21);
  const ema50 = emaSeries(closes, 50);
  const ema12 = emaSeries(closes, 12);
  const ema26 = emaSeries(closes, 26);
  const dif = ema12.map((value, index) => value - ema26[index]);
  const dea = emaSeries(dif, 9);
  rows.forEach((row, index) => {
    row.ma9 = rollingMean(closes, index, 9, 1);
    row.ma21 = rollingMean(closes, index, 21, 1);
    row.ma50 = rollingMean(closes, index, 50, 1);
    row.ma200 = rollingMean(closes, index, 200, 1);
    row.ema9 = ema9[index];
    row.ema21 = ema21[index];
    row.ema50 = ema50[index];
    row.macd_dif = dif[index];
    row.macd_dea = dea[index];
    row.macd_hist = 2 * (dif[index] - dea[index]);
    row.mavol50 = rollingMean(volumes, index, 50, 50);
    row.change_pct = index > 0 && closes[index - 1] ? (closes[index] / closes[index - 1] - 1) * 100 : row.change_pct ?? null;
  });
  recalculateVolumePatterns(rows);
  recalculateAvwap(rows);
  recalculateHighDrawdownMarker(rows);
  recalculateLow44SurgeMarkers(rows);
}

function rollingMean(values, index, windowSize, minPeriods) {
  const start = Math.max(0, index - windowSize + 1);
  const chunk = values.slice(start, index + 1).filter((value) => Number.isFinite(value));
  if (chunk.length < minPeriods) return null;
  return chunk.reduce((sum, value) => sum + value, 0) / chunk.length;
}

function emaSeries(values, span) {
  const alpha = 2 / (span + 1);
  let previous = null;
  return values.map((raw) => {
    const value = Number(raw);
    if (!Number.isFinite(value)) return previous;
    previous = previous === null ? value : alpha * value + (1 - alpha) * previous;
    return previous;
  });
}

function recalculateVolumePatterns(rows) {
  rows.forEach((row, index) => {
    const prevClose = index > 0 ? Number(rows[index - 1].qfq_close) : NaN;
    const close = Number(row.qfq_close);
    const high = Number(row.qfq_high);
    const low = Number(row.qfq_low);
    const volume = Number(row.volume || 0);
    const range = high - low;
    const closeLocation = range !== 0 ? (close - low) / range : 0.5;
    const downDay = Number.isFinite(prevClose) && close < prevClose;
    const upDay = Number.isFinite(prevClose) && close > prevClose;
    const aboveMavol = isNum(row.mavol50) && volume > Number(row.mavol50);
    const priorDown5 = priorDownVolume(rows, index, 5);
    const priorDown10 = priorDownVolume(rows, index, 10);
    row.volume_pattern = "base";
    row.volume_color = VOLUME_COLORS.base;
    if (upDay) {
      row.volume_pattern = "up";
      row.volume_color = VOLUME_COLORS.up;
    }
    if (downDay && closeLocation < 0.4 && aboveMavol) {
      row.volume_pattern = "distribution";
      row.volume_color = VOLUME_COLORS.distribution;
    }
    if (downDay && closeLocation >= 0.4 && aboveMavol) {
      row.volume_pattern = "support";
      row.volume_color = VOLUME_COLORS.support;
    }
    if (isNum(row.mavol50) && volume < Number(row.mavol50) * 0.6) {
      row.volume_pattern = "dry";
      row.volume_color = VOLUME_COLORS.dry;
    }
    if (upDay && closeLocation >= 0.5 && volume > priorDown5) {
      row.volume_pattern = "PIVOT5";
      row.volume_color = VOLUME_COLORS.pivot5;
    }
    if (upDay && closeLocation >= 0.5 && volume > priorDown10) {
      row.volume_pattern = "PIVOT10";
      row.volume_color = VOLUME_COLORS.pivot10;
    }
  });
}

function priorDownVolume(rows, index, windowSize) {
  let maxVolume = 0;
  for (let i = Math.max(0, index - windowSize); i < index; i += 1) {
    const prev = i > 0 ? Number(rows[i - 1].qfq_close) : NaN;
    const close = Number(rows[i].qfq_close);
    if (Number.isFinite(prev) && close < prev) maxVolume = Math.max(maxVolume, Number(rows[i].volume || 0));
  }
  return maxVolume;
}

function recalculateAvwap(rows) {
  state.anchors.forEach((anchor, anchorIndex) => {
    let numerator = 0;
    let denominator = 0;
    rows.forEach((row) => {
      const key = `avwap_${anchorIndex + 1}`;
      if (row.date < anchor) {
        row[key] = null;
        return;
      }
      const rawClose = Number(row.raw_close || row.qfq_close);
      const qfqClose = Number(row.qfq_close);
      const amount = Number(row.amount || 0);
      const volume = Number(row.volume || 0);
      numerator += rawClose ? amount * qfqClose / rawClose : amount;
      denominator += volume * 100;
      row[key] = denominator ? numerator / denominator : null;
    });
  });
}

function recalculateHighDrawdownMarker(rows) {
  rows.forEach((row) => {
    row.hhv200_drawdown_pct = null;
  });
  if (!rows.length) return;

  const start = Math.max(0, rows.length - 200);
  let highIndex = -1;
  let highValue = Number.NEGATIVE_INFINITY;
  for (let i = start; i < rows.length; i += 1) {
    const high = Number(rows[i].qfq_high);
    if (Number.isFinite(high) && high > highValue) {
      highValue = high;
      highIndex = i;
    }
  }
  if (highIndex < 0 || highValue === 0) return;

  let lowIndex = -1;
  let lowValue = Number.POSITIVE_INFINITY;
  for (let i = highIndex; i < rows.length; i += 1) {
    const low = Number(rows[i].qfq_low);
    if (Number.isFinite(low) && low <= lowValue) {
      lowValue = low;
      lowIndex = i;
    }
  }
  if (lowIndex < 0) return;
  rows[lowIndex].hhv200_drawdown_pct = lowValue / highValue * 100 - 100;
}

function recalculateLow44SurgeMarkers(rows) {
  rows.forEach((row) => {
    row.low44_surge_pct = null;
  });
  const trigger = rows.map((row, index) => {
    const lows = rows
      .slice(Math.max(0, index - 43), index + 1)
      .map((item) => Number(item.qfq_low))
      .filter((value) => Number.isFinite(value));
    if (!lows.length) return { hit: false, pct: null };
    const lowPrice = Math.min(...lows);
    const close = Number(row.qfq_close);
    if (!Number.isFinite(close) || lowPrice <= 0) return { hit: false, pct: null };
    const surgePct = (close - lowPrice) / lowPrice * 100;
    return { hit: surgePct > 95, pct: surgePct };
  });
  trigger.forEach((item, index) => {
    if (!item.hit) return;
    const recentTriggered = trigger
      .slice(Math.max(0, index - 7), index)
      .some((previous) => previous.hit);
    if (!recentTriggered) rows[index].low44_surge_pct = item.pct;
  });
}

async function toggleContextAnchor() {
  const row = state.contextRow;
  if (isIndexChart()) return;
  if (!row) return;
  const action = state.anchors.includes(row.date) ? "remove" : "add";
  try {
    const data = await api(`/api/anchors/${state.code}`, {
      method: "POST",
      body: { date: row.date, action },
    });
    state.anchors = data.anchors || [];
    hideContextMenu();
    await loadChart(state.code, false);
  } catch (err) {
    alert(err.message);
  }
}

async function addContextStockToWatchlist() {
  if (isIndexChart()) return;
  const select = $("contextWatchlistSelect");
  const watchlistId = select?.value;
  if (!watchlistId) return;
  try {
    const result = await api(`/api/watchlists/${encodeURIComponent(watchlistId)}/stocks`, {
      method: "POST",
      body: { codes: [state.code] },
    });
    state.watchlists = result.rows || state.watchlists;
    state.watchlist = `custom:${watchlistId}`;
    updateUrl();
    renderContextWatchlistOptions();
    renderChartMonitorWatchlistOptions();
    hideContextMenu();
    await loadWatchlist();
    syncChartMonitorButton();
    setSidebarCollapsed("watchlist-collapsed", false);
  } catch (err) {
    alert(err.message);
  }
}

function rowFromClientX(clientX) {
  if (!state.layout || !state.layout.rows.length) return null;
  const rect = $("chartCanvas").getBoundingClientRect();
  const px = clientX - rect.left;
  const idx = indexFromX(px, state.layout.rows.length, state.layout.pad, state.layout.step);
  return state.layout.rows[idx];
}

function hideContextMenu() {
  const menu = $("chartContextMenu");
  if (menu) menu.classList.add("hidden");
}

function resetView() {
  if (!state.chart) return;
  state.viewEnd = state.chart.rows.length;
  state.viewStart = Math.max(0, state.viewEnd - preferredVisibleBars());
  drawChart();
}

function clampView() {
  const total = state.chart.rows.length;
  const visible = state.viewEnd - state.viewStart;
  if (state.viewStart < 0) {
    state.viewStart = 0;
    state.viewEnd = visible;
  }
  if (state.viewEnd > total) {
    state.viewEnd = total;
    state.viewStart = Math.max(0, total - visible);
  }
}

function indexFromX(px, length, pad, step) {
  return Math.max(0, Math.min(length - 1, Math.floor((px - pad.l) / step)));
}

function rowFromPointer(rows, pad, step) {
  if (!state.pointer) return rows[rows.length - 1];
  return rows[indexFromX(state.pointer.x, rows.length, pad, step)];
}

function showTooltipAt(r, x, y) {
  const tip = $("tooltip");
  const rect = $("chartCanvas").getBoundingClientRect();
  tip.innerHTML = [
    r.date,
    `开盘 ${fmt(r.qfq_open)} 最高 ${fmt(r.qfq_high)}`,
    `最低 ${fmt(r.qfq_low)} 收盘 ${fmt(r.qfq_close)}`,
    `涨跌幅 ${fmt(r.change_pct)}%`,
    `换手率 ${fmt(r.turnover_rate)}%`,
  ].join("<br>");
  tip.style.left = `${Math.min(rect.width - 210, x + 14)}px`;
  tip.style.top = `${Math.min(rect.height - 90, Math.max(8, y + 14))}px`;
  tip.classList.remove("hidden");
}

function selectNeighbor(delta) {
  const idx = state.rows.findIndex((row) => row.code === state.code);
  const next = Math.max(0, Math.min(state.rows.length - 1, idx + delta));
  if (next !== idx && state.rows[next]) loadChart(state.rows[next].code, true);
}

async function searchStocks() {
  const q = $("symbolInput").value.trim();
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
      box.style.display = "none";
      $("symbolInput").value = "";
      loadChart(row.code, true, "stock");
    });
    box.appendChild(btn);
  });
  box.style.display = "block";
}

function updateUrl() {
  const next = new URL(location.href);
  next.searchParams.set("code", state.code);
  if (state.asset === "index") next.searchParams.set("asset", "index");
  else next.searchParams.delete("asset");
  next.searchParams.set("watchlist", state.watchlist);
  next.searchParams.set("sort", state.returnSort);
  next.searchParams.set("direction", state.returnDirection);
  next.searchParams.set("page", String(state.returnPage));
  if (state.returnStyle === "cards") next.searchParams.set("returnStyle", "cards");
  else next.searchParams.delete("returnStyle");
  if (state.returnStyle === "cards" || state.returnRange !== 60) next.searchParams.set("returnRange", String(state.returnRange));
  else next.searchParams.delete("returnRange");
  if (state.includeWeakObservation) next.searchParams.set("include_watch", "1");
  else next.searchParams.delete("include_watch");
  if (state.screenTier) next.searchParams.set("tier", state.screenTier);
  else next.searchParams.delete("tier");
  if (state.screenSource !== "all") next.searchParams.set("source", state.screenSource);
  else next.searchParams.delete("source");
  if (state.returnView) next.searchParams.set("returnView", state.returnView);
  else next.searchParams.delete("returnView");
  if (state.returnReport) next.searchParams.set("returnReport", state.returnReport);
  else next.searchParams.delete("returnReport");
  if (state.setupEvent) next.searchParams.set("setupEvent", state.setupEvent);
  else next.searchParams.delete("setupEvent");
  if (state.setupLabel) next.searchParams.set("setupLabel", state.setupLabel);
  else next.searchParams.delete("setupLabel");
  if (state.frequency === "weekly") next.searchParams.set("freq", "weekly");
  else next.searchParams.delete("freq");
  next.searchParams.delete("anchors");
  history.replaceState(null, "", next);
}

function watchlistName() {
  if (state.watchlist === "final") return "最终信号";
  if (state.watchlist === "all") return "全市场";
  if (state.watchlist === "screener") return "筛选结果";
  if (state.watchlist === "vcp") return "VCP选股";
  if (state.watchlist === "cold-start") return "Cold Start选股";
  if (state.watchlist === "gap-up") return "Gap Up选股";
  if (state.watchlist === "ma-pullback") return "EMA Pullback选股";
  if (state.watchlist === "persistent-ma-pullback") return "Persistent Signal MA Pullback";
  if (state.watchlist.startsWith("custom:")) {
    const id = state.watchlist.slice(7);
    return state.watchlists.find((item) => item.id === id)?.name || id;
  }
  return state.watchlist;
}

function parseList(text) {
  return text.split(/[\s,，;；]+/).map((x) => x.trim()).filter(Boolean);
}

function isNum(v) {
  return v !== null && v !== undefined && !Number.isNaN(Number(v));
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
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
