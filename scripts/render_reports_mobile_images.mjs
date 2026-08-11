import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { spawn } from "node:child_process";
import net from "node:net";

const ROOT = process.cwd();
const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";
const OUT_ROOT = path.join(ROOT, "outputs", "wechat_publish", "mobile_images");
const MOBILE_HTML_ROOT = path.join(OUT_ROOT, "mobile_html");

const REPORT_SPECS = [
  {
    slugPrefix: "market_decision",
    titlePrefix: "A股市场与板块决策报告",
    root: path.join(ROOT, "outputs", "market_decision"),
    fileIncludes: "A股市场与板块决策报告",
  },
  {
    slugPrefix: "final_signal_profile_industry",
    titlePrefix: "Final Signal Profile 行业变化报告",
    root: path.join(ROOT, "outputs", "final_signal_profile_industry_report"),
    fileIncludes: "final_signal_profile_industry_report",
  },
];

const CSS_WIDTH = 393;
const CSS_HEIGHT = 852;
const DEVICE_SCALE_FACTOR = 3;
const IMAGE_WIDTH = CSS_WIDTH * DEVICE_SCALE_FACTOR;
const IMAGE_MAX_HEIGHT = CSS_HEIGHT * DEVICE_SCALE_FACTOR;
const OVERLAP_CSS = 36;
const STEP_CSS = CSS_HEIGHT - OVERLAP_CSS;

const MOBILE_CSS = `
  html, body {
    width: ${CSS_WIDTH}px !important;
    margin: 0 !important;
    background: #ffffff !important;
    overflow-x: hidden !important;
  }
  *, *::before, *::after {
    box-sizing: border-box !important;
  }
  main {
    width: 100% !important;
    max-width: none !important;
    padding: 20px 16px 30px !important;
  }
  h1 {
    font-size: 25px !important;
    line-height: 1.22 !important;
    margin-bottom: 8px !important;
    letter-spacing: 0 !important;
  }
  h2 {
    font-size: 19px !important;
    line-height: 1.32 !important;
    margin-top: 24px !important;
    margin-bottom: 8px !important;
    letter-spacing: 0 !important;
  }
  h3 {
    font-size: 16px !important;
    line-height: 1.35 !important;
    margin-top: 16px !important;
    letter-spacing: 0 !important;
  }
  p, li {
    font-size: 14px !important;
    line-height: 1.72 !important;
    letter-spacing: 0 !important;
  }
  .meta, .small, .section-note {
    font-size: 12px !important;
    line-height: 1.55 !important;
  }
  .summary {
    margin-left: 0 !important;
    margin-right: 0 !important;
    border-left-width: 4px !important;
    padding: 12px 13px !important;
  }
  .metrics {
    display: grid !important;
    grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
    gap: 8px !important;
  }
  .metric {
    min-height: 74px !important;
    padding: 10px !important;
  }
  .metric-label {
    font-size: 12px !important;
    line-height: 1.35 !important;
  }
  .metric-value {
    font-size: 23px !important;
    line-height: 1.15 !important;
  }
  .table-scroll {
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    overflow: visible !important;
  }
  table {
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    table-layout: fixed !important;
    font-size: 10px !important;
    line-height: 1.32 !important;
  }
  col {
    width: auto !important;
  }
  th, td {
    min-width: 0 !important;
    max-width: 0 !important;
    padding: 5px 3px !important;
    word-break: break-word !important;
    overflow-wrap: anywhere !important;
    white-space: normal !important;
  }
  th {
    font-size: 10px !important;
    line-height: 1.25 !important;
  }
  td.name {
    font-size: 11px !important;
    line-height: 1.28 !important;
    font-weight: 700 !important;
  }
  td.state {
    font-size: 9px !important;
    line-height: 1.25 !important;
  }
  td.num, th.num, .num {
    white-space: nowrap !important;
    font-size: 9px !important;
  }
  .stocks {
    word-break: break-word !important;
    overflow-wrap: anywhere !important;
  }
  .mobile-stock-row td {
    background: #fbfcff !important;
    border-top: 0 !important;
    padding: 7px 8px 9px !important;
    max-width: none !important;
  }
  .mobile-stock-label {
    display: block !important;
    margin-bottom: 4px !important;
    color: #64748b !important;
    font-size: 10px !important;
    font-weight: 700 !important;
  }
  .mobile-stock-list {
    display: block !important;
    font-size: 11px !important;
    line-height: 1.55 !important;
    color: #0f172a !important;
    white-space: normal !important;
    word-break: break-all !important;
    overflow-wrap: anywhere !important;
  }
  .mobile-stock-list a {
    color: inherit !important;
    text-decoration: none !important;
  }
  img, .chart {
    max-width: 100% !important;
    height: auto !important;
  }
`;

function mobileTransformExpression(css, baseHref) {
  return `
    (() => {
      const baseHref = ${JSON.stringify(baseHref)};
      let base = document.querySelector('base[data-mobile-base]');
      if (!base) {
        base = document.createElement('base');
        base.dataset.mobileBase = '1';
        document.head.prepend(base);
      }
      base.href = baseHref;

      document.querySelectorAll('section').forEach((section) => {
        const heading = section.querySelector('h2');
        if (heading && heading.textContent.includes('口径与限制')) section.remove();
      });

      const headerLabels = new Map([
        ['profile 行业', '行业'],
        ['全行业中位RPS', '中位RPS'],
        ['中位RPS 5日变化', 'RPS变化'],
        ['5日变化', '5日变'],
        ['较21日均值', '较均值'],
        ['动量分', '动量'],
      ]);

      document.querySelectorAll('table').forEach((table) => {
        const removeCellAt = (row, index) => {
          const cells = Array.from(row.children).filter((cell) => /^(TD|TH)$/i.test(cell.tagName));
          const cell = cells[index];
          if (cell) cell.remove();
          return cells.length - (cell ? 1 : 0);
        };

        const headers = Array.from(table.querySelectorAll('thead th'));
        const removeIndexes = headers
          .map((th, index) => ({ index, text: th.textContent.trim() }))
          .filter(({ text }) => text === '信号股数' || text === '信号数' || text === '状态')
          .map(({ index }) => index)
          .sort((a, b) => b - a);

        for (const index of removeIndexes) {
          table.querySelectorAll('colgroup').forEach((colgroup) => {
            const cols = Array.from(colgroup.children).filter((col) => col.tagName === 'COL');
            if (cols[index]) cols[index].remove();
          });
          table.querySelectorAll('tr').forEach((row) => removeCellAt(row, index));
        }
      });

      document.querySelectorAll('th').forEach((th) => {
        const text = th.textContent.trim();
        if (headerLabels.has(text)) th.textContent = headerLabels.get(text);
      });

      document.querySelectorAll('table').forEach((table) => {
        const headers = Array.from(table.querySelectorAll('thead th'));
        const stockIndex = headers.findIndex((th) => th.textContent.trim().includes('代表个股'));
        if (stockIndex < 0) return;

        const removeCellAt = (row, index) => {
          const cells = Array.from(row.children).filter((cell) => /^(TD|TH)$/i.test(cell.tagName));
          const cell = cells[index];
          if (cell) cell.remove();
          return cells.length - (cell ? 1 : 0);
        };

        table.querySelectorAll('colgroup').forEach((colgroup) => {
          const cols = Array.from(colgroup.children).filter((col) => col.tagName === 'COL');
          if (cols[stockIndex]) cols[stockIndex].remove();
        });

        table.querySelectorAll('thead tr').forEach((row) => removeCellAt(row, stockIndex));

        table.querySelectorAll('tbody tr').forEach((row) => {
          if (row.classList.contains('mobile-stock-row')) return;
          const cells = Array.from(row.children).filter((cell) => cell.tagName === 'TD');
          const stockCell = cells[stockIndex];
          if (!stockCell) return;

          const stockContent = stockCell.innerHTML.trim();
          const stockText = stockCell.textContent.trim();
          const remainingCols = removeCellAt(row, stockIndex);
          if (!stockText || stockText === '-') return;

          const stockRow = document.createElement('tr');
          stockRow.className = 'mobile-stock-row';
          const td = document.createElement('td');
          td.colSpan = Math.max(1, remainingCols);
          td.innerHTML = '<span class="mobile-stock-label">代表个股</span><span class="mobile-stock-list">' + stockContent + '</span>';
          stockRow.appendChild(td);
          row.after(stockRow);
        });
      });

      const style = document.createElement('style');
      style.dataset.mobileScreenshot = '1';
      style.textContent = ${JSON.stringify(css)};
      document.head.appendChild(style);
      return document.fonts && document.fonts.ready ? document.fonts.ready.then(() => document.documentElement.outerHTML) : document.documentElement.outerHTML;
    })()
  `;
}

class CDP {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.events = new Map();
    this.ws.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(JSON.stringify(message.error)));
        else resolve(message.result);
        return;
      }
      if (message.method && this.events.has(message.method)) {
        for (const resolve of this.events.get(message.method)) resolve(message.params);
        this.events.delete(message.method);
      }
    });
  }

  async open() {
    if (this.ws.readyState === WebSocket.OPEN) return;
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
  }

  send(method, params = {}) {
    const id = this.nextId++;
    const payload = JSON.stringify({ id, method, params });
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(payload);
    });
  }

  waitFor(method, timeoutMs = 30000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Timed out waiting for ${method}`)), timeoutMs);
      const wrapped = (params) => {
        clearTimeout(timer);
        resolve(params);
      };
      const list = this.events.get(method) ?? [];
      list.push(wrapped);
      this.events.set(method, list);
    });
  }

  close() {
    this.ws.close();
  }
}

async function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" ? address.port : 0;
      server.close(() => resolve(port));
    });
    server.on("error", reject);
  });
}

async function waitForJson(port) {
  const url = `http://127.0.0.1:${port}/json/version`;
  for (let i = 0; i < 80; i += 1) {
    try {
      const response = await fetch(url);
      if (response.ok) return response.json();
    } catch {
      // Chrome is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("Chrome DevTools endpoint did not start");
}

async function listHtmlFiles(dir) {
  const files = [];
  for (const entry of await fs.readdir(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...await listHtmlFiles(fullPath));
    } else if (entry.isFile() && entry.name.toLowerCase().endsWith(".html")) {
      files.push(fullPath);
    }
  }
  return files;
}

async function findLatestReport(spec) {
  const files = await listHtmlFiles(spec.root);
  const candidates = files
    .map((file) => {
      const name = path.basename(file);
      const dates = [...name.matchAll(/\d{4}-\d{2}-\d{2}/g)].map((match) => match[0]);
      return {
        file,
        name,
        date: dates.at(-1),
      };
    })
    .filter((item) => item.date && item.name.includes(spec.fileIncludes))
    .sort((a, b) => b.date.localeCompare(a.date));

  if (!candidates.length) {
    throw new Error(`No report found under ${spec.root} matching ${spec.fileIncludes}`);
  }

  const latest = candidates[0];
  return {
    slug: `${spec.slugPrefix}_${latest.date}`,
    title: `${spec.titlePrefix}_${latest.date}`,
    html: latest.file,
  };
}

async function newPageTarget(port) {
  const url = `http://127.0.0.1:${port}/json/new?${encodeURIComponent("about:blank")}`;
  let response = await fetch(url, { method: "PUT" });
  if (!response.ok) response = await fetch(url);
  if (!response.ok) throw new Error(`Unable to create Chrome target: ${response.status}`);
  return response.json();
}

async function launchChrome() {
  const port = await getFreePort();
  const profile = path.join(OUT_ROOT, `.chrome-profile-${Date.now()}`);
  await fs.mkdir(profile, { recursive: true });
  const chrome = spawn(CHROME, [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    "--disable-gpu",
    "--disable-extensions",
    "--no-first-run",
    "--no-default-browser-check",
    "about:blank",
  ], { stdio: "ignore" });
  await waitForJson(port);
  return { chrome, port, profile };
}

async function renderReport(cdp, report) {
  const outDir = path.join(OUT_ROOT, report.slug);
  const mobileHtml = path.join(MOBILE_HTML_ROOT, `${report.slug}.mobile.html`);
  await fs.mkdir(outDir, { recursive: true });
  await fs.mkdir(MOBILE_HTML_ROOT, { recursive: true });
  for (const entry of await fs.readdir(outDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.toLowerCase().endsWith(".png")) {
      await fs.unlink(path.join(outDir, entry.name));
    }
  }

  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: CSS_WIDTH,
    height: CSS_HEIGHT,
    deviceScaleFactor: DEVICE_SCALE_FACTOR,
    mobile: true,
    screenWidth: CSS_WIDTH,
    screenHeight: CSS_HEIGHT,
  });
  await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: true });

  const load = cdp.waitFor("Page.loadEventFired", 30000);
  await cdp.send("Page.navigate", { url: pathToFileURL(report.html).href });
  await load;

  const baseHref = pathToFileURL(path.dirname(report.html) + path.sep).href;
  const transformed = await cdp.send("Runtime.evaluate", {
    expression: mobileTransformExpression(MOBILE_CSS, baseHref),
    awaitPromise: true,
    returnByValue: true,
  });
  await fs.writeFile(mobileHtml, `<!doctype html>\n${transformed.result.value}`, "utf8");

  const mobileLoad = cdp.waitFor("Page.loadEventFired", 30000);
  await cdp.send("Page.navigate", { url: pathToFileURL(mobileHtml).href });
  await mobileLoad;
  await new Promise((resolve) => setTimeout(resolve, 500));

  const metrics = await cdp.send("Runtime.evaluate", {
    expression: `
      Math.ceil(Math.max(
        document.body.scrollHeight,
        document.body.offsetHeight,
        document.documentElement.clientHeight,
        document.documentElement.scrollHeight,
        document.documentElement.offsetHeight
      ))
    `,
    returnByValue: true,
  });
  const fullCssHeight = metrics.result.value;
  const slices = [];

  for (let top = 0, index = 1; top < fullCssHeight; top += STEP_CSS, index += 1) {
    const height = Math.min(CSS_HEIGHT, fullCssHeight - top);
    const shot = await cdp.send("Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: true,
      fromSurface: true,
      clip: { x: 0, y: top, width: CSS_WIDTH, height, scale: 1 },
    });
    const file = path.join(outDir, `${report.slug}_${String(index).padStart(2, "0")}.png`);
    await fs.writeFile(file, Buffer.from(shot.data, "base64"));
    slices.push({
      file,
      width: IMAGE_WIDTH,
      height: Math.round(height * DEVICE_SCALE_FACTOR),
    });
  }

  return {
    title: report.title,
    source: report.html,
    mobileHtml,
    outDir,
    cssViewport: `${CSS_WIDTH}x${CSS_HEIGHT}`,
    imageWidth: IMAGE_WIDTH,
    imageMaxHeight: IMAGE_MAX_HEIGHT,
    sliceCount: slices.length,
    slices,
  };
}

async function main() {
  await fs.mkdir(OUT_ROOT, { recursive: true });
  const reports = [];
  for (const spec of REPORT_SPECS) {
    reports.push(await findLatestReport(spec));
  }
  const { chrome, port } = await launchChrome();
  let cdp;
  try {
    const target = await newPageTarget(port);
    cdp = new CDP(target.webSocketDebuggerUrl);
    await cdp.open();
    const results = [];
    for (const report of reports) {
      results.push(await renderReport(cdp, report));
    }
    const manifest = path.join(OUT_ROOT, "manifest.json");
    await fs.writeFile(manifest, JSON.stringify(results, null, 2), "utf8");
    console.log(JSON.stringify({ manifest, results }, null, 2));
  } finally {
    cdp?.close();
    chrome.kill();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
