const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const viewMeta = {
  dashboard: ["总览", "本地公众号文章库与内容研究概况"],
  accounts: ["公众号", "管理已采集的公众号及其内容资产"],
  profile: ["公众号画像", "单账号趋势、发文时间、内容类型、标题风格与对标对比"],
  articles: ["文章库", "检索、预览、批量管理本地文章"],
  collect: ["采集中心", "链接采集、历史文章抓取与任务总进度"],
  analytics: ["数据分析", "爆款倍数、爆款类型、四象限、小号爆款、阅读增长、分享率与选题研究"],
  metrics: ["数据同步", "配置微信会话，刷新文章阅读、赞、推荐与评论数据"],
  tools: ["接口与说明", "官方接口、MCP 服务与工具边界说明"],
};
const legacyViews = { official: "tools", mcp: "tools", about: "tools" };
const SOURCE_LABELS = { url: "链接采集", album: "合集", history: "历史采集", capture: "抓包", official_api: "官方接口" };
const STATUS_LABELS = { queued: "排队中", running: "进行中", done: "已完成", error: "失败", cancelled: "已取消" };

const state = {
  view: "dashboard",
  accounts: [],
  articles: { items: [], ids: [], total: 0, limit: 15, offset: 0, sort: "publish_ts", order: "desc", category: "", tag: "" },
  treeCollapsed: new Set(),
  accMeta: null,
  selected: new Set(),
  current: null,
  mcpLoaded: false,
  capture: null,
  runningTasks: new Set(),
  lastTasks: [],
  pendingAccount: "",
  analytics: { tab: "hot", days: 0, account: "", aiCfg: null },
  profile: { id: 0, data: null, heatMetric: "count" },
  articlesInsightCache: {},
  _pollingTasks: false,
  _captureLoading: false,
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
function fmtNum(n) {
  n = Number(n || 0);
  if (!isFinite(n)) return "0";
  if (Math.abs(n) >= 10000) return (n / 10000).toFixed(n >= 100000 ? 1 : 2) + " 万";
  if (Math.abs(n) >= 100) return Math.round(n).toLocaleString("zh-CN");
  return Math.round(n * 100) / 100 + "";
}
function fmtRate(v) {
  const n = Number(v || 0);
  if (!n) return "0%";
  if (n < 0.01) return "<0.01%";
  return n.toFixed(2).replace(/\.00$/, "").replace(/(\.\d)0$/, "$1") + "%";
}
function fmtDate(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
function fmtDateTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function fmtElapsed(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  if (s < 60) return s + "s";
  return Math.floor(s / 60) + "m" + String(s % 60).padStart(2, "0") + "s";
}

let toastTimer = null;
function toast(message, isError = false, ms = 3000) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = "toast"), ms);
}

async function api(path, options = {}) {
  const opts = { headers: { "Content-Type": "application/json" }, ...options };
  if (opts.body && typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (e) {
    throw new Error("无法连接本地服务，请确认 ./start.sh 仍在运行");
  }
  let data = null;
  try { data = await resp.json(); } catch (e) { /* ignore */ }
  if (!resp.ok) {
    let detail = data && (data.detail || data.message);
    if (Array.isArray(detail)) detail = detail.map((x) => x.msg || JSON.stringify(x)).join("; ");
    throw new Error(detail || `请求失败 (HTTP ${resp.status})`);
  }
  return data;
}

function setLoading(btn, loading, text) {
  if (!btn) return;
  if (loading) {
    if (!btn.dataset.old) btn.dataset.old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span>${esc(text || "处理中…")}`;
  } else {
    btn.disabled = false;
    if (btn.dataset.old) { btn.innerHTML = btn.dataset.old; delete btn.dataset.old; }
  }
}

function triggerDownload(url) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function navigate(view) {
  view = legacyViews[view] || view;
  if (!viewMeta[view]) return;
  state.view = view;
  if (location.hash.slice(1) !== view) history.replaceState(null, "", "#" + view);
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  $("#page-title").textContent = viewMeta[view][0];
  $("#page-sub").textContent = viewMeta[view][1];
  if (view === "dashboard") loadDashboard();
  if (view === "accounts") loadAccountsPage();
  if (view === "profile") { if (state.profile.id) loadProfile(state.profile.id); }
  if (view === "articles") {
    loadAccounts().then(() => {
      if (state.pendingAccount) {
        const sel = $("#f-account");
        if (Array.from(sel.options).some((o) => o.value === state.pendingAccount)) sel.value = state.pendingAccount;
        state.pendingAccount = "";
        state.articles.category = "";
        state.articles.tag = "";
        if ($("#f-tag")) $("#f-tag").value = "";
        clearArticleSelection();
        state.articles.offset = 0;
      }
      renderAccountTree();
      loadArticles();
    });
  }
  if (view === "collect") { loadAccounts(); pollTasks(); }
  if (view === "analytics") loadAnalytics();
  if (view === "metrics") loadCapture();
  if (view === "tools") loadMcp();
}

function sourceTag(source) {
  return `<span class="tag">${esc(SOURCE_LABELS[source] || source || "未知")}</span>`;
}

/* ============================================================
 * Charts (pure SVG / HTML, works offline, adapts to dark mode)
 * ============================================================ */
function niceMaxValue(max) {
  if (!max || max <= 0) return 1;
  const exp = Math.floor(Math.log10(max));
  const base = Math.pow(10, exp);
  const frac = max / base;
  const steps = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  const step = steps.find((s) => s >= frac) || 10;
  return step * base;
}
function svgLineChart(labels, series, opts = {}) {
  const width = opts.width || 680, height = opts.height || 230;
  const pad = { l: 50, r: 16, t: 14, b: 28 };
  const innerW = width - pad.l - pad.r, innerH = height - pad.t - pad.b;
  const format = opts.format || fmtNum;
  const values = [];
  (series || []).forEach((s) => (s.values || []).forEach((v) => { if (v != null && !isNaN(v)) values.push(Number(v)); }));
  if (!labels || !labels.length || !values.length) return `<div class="empty">${esc(opts.empty || "暂无数据")}</div>`;
  let max = Math.max(...values), min = 0;
  if (opts.zero === false) min = Math.min(...values);
  const niceMax = niceMaxValue(max);
  const span = (niceMax - min) || 1;
  const x = (i) => labels.length === 1 ? pad.l + innerW / 2 : pad.l + innerW * i / (labels.length - 1);
  const y = (v) => pad.t + innerH * (1 - (v - min) / span);
  let grid = "";
  for (let k = 0; k <= 4; k++) {
    const val = min + span * k / 4;
    const yy = y(val);
    grid += `<line class="grid-line" x1="${pad.l}" y1="${yy.toFixed(1)}" x2="${width - pad.r}" y2="${yy.toFixed(1)}"/>`;
    grid += `<text class="axis-text" x="${pad.l - 7}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end">${esc(format(val))}</text>`;
  }
  const stepLabel = Math.max(1, Math.ceil(labels.length / 7));
  let xLabels = "";
  labels.forEach((lb, i) => {
    if (i % stepLabel === 0 || i === labels.length - 1) {
      xLabels += `<text class="axis-text" x="${x(i).toFixed(1)}" y="${height - 8}" text-anchor="middle">${esc(lb)}</text>`;
    }
  });
  let paths = "";
  (series || []).forEach((s, si) => {
    const color = `var(--chart-${(si % 5) + 1})`;
    const segs = [];
    let cur = [];
    (s.values || []).forEach((v, i) => {
      if (v == null || isNaN(v)) { if (cur.length) segs.push(cur); cur = []; }
      else cur.push([x(i), y(Number(v))]);
    });
    if (cur.length) segs.push(cur);
    let d = "";
    segs.forEach((seg) => { d += "M" + seg.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" L") + " "; });
    let dots = "";
    if (labels.length <= 45) {
      (s.values || []).forEach((v, i) => {
        if (v == null || isNaN(v)) return;
        dots += `<circle class="series-dot" cx="${x(i).toFixed(1)}" cy="${y(Number(v)).toFixed(1)}" r="3" fill="${color}"><title>${esc(labels[i])} · ${esc(s.name || "")} ${esc(format(Number(v)))}</title></circle>`;
      });
    }
    paths += `<path class="series-line" d="${d.trim()}" stroke="${color}"/>${dots}`;
  });
  return `<svg class="svg-chart" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" role="img">${grid}${xLabels}${paths}</svg>`;
}

function barsH(items, opts = {}) {
  if (!items || !items.length) return `<div class="empty">${esc(opts.empty || "暂无数据")}</div>`;
  const format = opts.format || fmtNum;
  const max = Math.max(1, ...items.map((i) => Number(i.value) || 0));
  return `<div class="bar-list">` + items.map((it, idx) => `
    <div class="bar-row" title="${esc(it.title || it.label)}：${esc(format(it.value))}${it.sub ? " · " + esc(it.sub) : ""}">
      <div class="bar-label">${esc(it.label)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.max(2, Math.round((Number(it.value) || 0) / max * 100))}%;background:var(--chart-${(idx % 5) + 1})"></div></div>
      <div class="bar-val">${esc(format(it.value))}${it.sub ? `<span class="muted">${esc(it.sub)}</span>` : ""}</div>
    </div>`).join("") + `</div>`;
}

function donutChart(items) {
  const list = (items || []).filter((x) => Number(x.value) > 0);
  const total = list.reduce((s, x) => s + Number(x.value), 0);
  if (!total) return `<div class="empty">暂无数据</div>`;
  const r = 52, c = 2 * Math.PI * r;
  let offset = 0;
  let segs = "";
  list.forEach((it, i) => {
    const frac = Number(it.value) / total;
    const len = frac * c;
    segs += `<circle cx="80" cy="80" r="${r}" fill="none" stroke="var(--chart-${(i % 5) + 1})" stroke-width="20" stroke-dasharray="${len.toFixed(2)} ${(c - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 80 80)"></circle>`;
    offset += len;
  });
  const legend = list.map((it, i) => `
    <div class="donut-item"><i class="chart-dot" style="background:var(--chart-${(i % 5) + 1})"></i>
      <span class="donut-name">${esc(it.label)}</span><b>${fmtNum(it.value)}</b>
      <span class="muted small">${((Number(it.value) / total) * 100).toFixed(1)}%</span></div>`).join("");
  return `<div class="donut-wrap">
    <svg class="donut-svg" width="160" height="160" viewBox="0 0 160 160">${segs}
      <circle cx="80" cy="80" r="38" fill="var(--surface)"/>
      <text x="80" y="76" text-anchor="middle" font-size="20" font-weight="700" fill="var(--text)">${esc(fmtNum(total))}</text>
      <text x="80" y="94" text-anchor="middle" font-size="10" fill="var(--muted)">文章</text>
    </svg>
    <div class="donut-legend">${legend}</div>
  </div>`;
}

function kpiRow(cards) {
  return cards.map(([label, value, note]) => `
    <div class="kpi"><div class="kpi-label">${esc(label)}</div>
    <div class="kpi-value">${esc(value)}</div>
    ${note ? `<div class="kpi-note">${esc(note)}</div>` : ""}</div>`).join("");
}

/* ---- extra charts & badges (v0.5.0) ---- */
function svgComboChart(labels, bars, lineValues, opts = {}) {
  const width = opts.width || 680, height = opts.height || 236;
  const pad = { l: 46, r: 46, t: 14, b: 28 };
  const innerW = width - pad.l - pad.r, innerH = height - pad.t - pad.b;
  if (!labels || !labels.length) return `<div class="empty">${esc(opts.empty || "暂无数据")}</div>`;
  const maxBar = niceMaxValue(Math.max(1, ...bars.map((v) => Number(v) || 0)));
  const maxLine = niceMaxValue(Math.max(1, ...lineValues.map((v) => Number(v) || 0)));
  const n = labels.length;
  const bw = Math.max(4, Math.min(26, innerW / n * 0.56));
  const cx = (i) => (n === 1 ? pad.l + innerW / 2 : pad.l + innerW * i / (n - 1));
  const leftY = (v) => pad.t + innerH * (1 - (Number(v) || 0) / maxBar);
  const rightY = (v) => pad.t + innerH * (1 - (Number(v) || 0) / maxLine);
  let grid = "";
  for (let k = 0; k <= 4; k++) {
    const yy = pad.t + innerH * (1 - k / 4);
    grid += `<line class="grid-line" x1="${pad.l}" y1="${yy.toFixed(1)}" x2="${width - pad.r}" y2="${yy.toFixed(1)}"/>`;
    grid += `<text class="axis-text" x="${pad.l - 7}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end">${esc(fmtNum(maxBar * k / 4))}</text>`;
    grid += `<text class="axis-text" x="${width - pad.r + 7}" y="${(yy + 3.5).toFixed(1)}" text-anchor="start">${esc(fmtNum(maxLine * k / 4))}</text>`;
  }
  const stepLabel = Math.max(1, Math.ceil(n / 7));
  let xLabels = "";
  labels.forEach((lb, i) => {
    if (i % stepLabel === 0 || i === n - 1) xLabels += `<text class="axis-text" x="${cx(i).toFixed(1)}" y="${height - 8}" text-anchor="middle">${esc(lb)}</text>`;
  });
  let barHtml = "";
  bars.forEach((v, i) => {
    const h = Math.max(0, pad.t + innerH - leftY(v));
    if (v > 0) barHtml += `<rect x="${(cx(i) - bw / 2).toFixed(1)}" y="${leftY(v).toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2.5" fill="var(--chart-2)" opacity=".55"><title>${esc(labels[i])} · 发文 ${esc(fmtNum(v))} 篇</title></rect>`;
  });
  let d = "", dots = "";
  const segs = [];
  let cur = [];
  lineValues.forEach((v, i) => {
    if (v == null || isNaN(v)) { if (cur.length) segs.push(cur); cur = []; }
    else cur.push([cx(i), rightY(v)]);
  });
  if (cur.length) segs.push(cur);
  segs.forEach((seg) => { d += "M" + seg.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" L") + " "; });
  if (n <= 45) {
    lineValues.forEach((v, i) => {
      if (v == null || isNaN(v)) return;
      dots += `<circle class="series-dot" cx="${cx(i).toFixed(1)}" cy="${rightY(v).toFixed(1)}" r="3" fill="var(--chart-1)"><title>${esc(labels[i])} · 累计阅读 ${esc(fmtNum(v))}</title></circle>`;
    });
  }
  const legend = `<div class="chart-legend"><span class="legend-item"><i class="chart-dot" style="background:var(--chart-2);opacity:.6;border-radius:2px"></i>发文数（左轴）</span><span class="legend-item"><i class="chart-dot" style="background:var(--chart-1)"></i>${esc(opts.lineName || "累计阅读")}（右轴）</span></div>`;
  return `<svg class="svg-chart" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" role="img">${grid}${barHtml}<path class="series-line" d="${d.trim()}" stroke="var(--chart-1)"/>${dots}${xLabels}</svg>${legend}`;
}

function svgScatterChart(data, opts = {}) {
  const pts = (data && data.points) || [];
  if (!pts.length) return `<div class="empty">${esc(opts.empty || "暂无可绘制的数据")}</div>`;
  const width = opts.width || 680, height = opts.height || 360;
  const pad = { l: 54, r: 22, t: 20, b: 42 };
  const innerW = width - pad.l - pad.r, innerH = height - pad.t - pad.b;
  const ax = (data.axes && data.axes.x) || { label: "X", log: false };
  const ay = (data.axes && data.axes.y) || { label: "Y", log: false };
  const xs = pts.map((p) => Number(p.x) || 0);
  const ys = pts.map((p) => Number(p.y) || 0);
  let xMin = 0, xMax = 1;
  if (ax.log) {
    const pos = xs.filter((v) => v > 0);
    const lo = Math.log10(Math.max(1, Math.min(...pos))), hi = Math.log10(Math.max(...pos, 10));
    xMin = lo - Math.max(0.15, (hi - lo) * 0.06); xMax = hi + Math.max(0.1, (hi - lo) * 0.06);
  } else {
    xMax = niceMaxValue(Math.max(...xs, 1) * 1.05 || 1);
  }
  const yMax = niceMaxValue(Math.max(...ys, 1) * 1.08 || 1);
  const sx = (v) => {
    const t = ax.log ? (Math.log10(Math.max(v, Math.pow(10, xMin))) - xMin) / (xMax - xMin) : (v - xMin) / (xMax - xMin);
    return pad.l + innerW * Math.max(0, Math.min(1, t));
  };
  const sy = (v) => pad.t + innerH * (1 - Math.max(0, Math.min(1, v / yMax)));
  const maxSize = Math.max(1, ...pts.map((p) => Number(p.bubble_size) || 0));
  const rad = (p) => 4 + Math.sqrt(Math.max(0, Number(p.bubble_size) || 0) / maxSize) * 13;
  let grid = "";
  const yTicks = 4;
  for (let k = 0; k <= yTicks; k++) {
    const val = yMax * k / yTicks, yy = sy(val);
    grid += `<line class="grid-line" x1="${pad.l}" y1="${yy.toFixed(1)}" x2="${width - pad.r}" y2="${yy.toFixed(1)}"/>`;
    grid += `<text class="axis-text" x="${pad.l - 7}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end">${esc(String(ay.key || "").endsWith("_rate") ? fmtRate(val) : fmtNum(val))}</text>`;
  }
  const xTicks = 5;
  for (let k = 0; k <= xTicks; k++) {
    const t = k / xTicks;
    const val = ax.log ? Math.pow(10, xMin + (xMax - xMin) * t) : xMin + (xMax - xMin) * t;
    const xx = pad.l + innerW * t;
    grid += `<line class="grid-line" x1="${xx.toFixed(1)}" y1="${pad.t}" x2="${xx.toFixed(1)}" y2="${pad.t + innerH}"/>`;
    grid += `<text class="axis-text" x="${xx.toFixed(1)}" y="${height - 24}" text-anchor="middle">${esc(fmtNum(val))}</text>`;
  }
  const med = data.medians || {};
  const mx = med.x != null ? sx(Number(med.x)) : null;
  const my = med.y != null ? sy(Number(med.y)) : null;
  let lines = "";
  if (mx != null) lines += `<line class="scatter-median" x1="${mx.toFixed(1)}" y1="${pad.t}" x2="${mx.toFixed(1)}" y2="${pad.t + innerH}"><title>X 中位数：${esc(fmtNum(med.x))}</title></line>`;
  if (my != null) lines += `<line class="scatter-median" x1="${pad.l}" y1="${my.toFixed(1)}" x2="${width - pad.r}" y2="${my.toFixed(1)}"><title>Y 中位数：${esc(med.y)}</title></line>`;
  const labels = data.quadrant_labels || {};
  const qxL = pad.l + 8, qxR = width - pad.r - 8;
  const qyT = pad.t + 14, qyB = pad.t + innerH - 8;
  const qLabels = `<text class="scatter-quad-label" x="${qxL}" y="${qyT}">${esc(labels.spread || "高传播潜力")}</text>
    <text class="scatter-quad-label" x="${qxR}" y="${qyT}" text-anchor="end">${esc(labels.star || "优质爆款")}</text>
    <text class="scatter-quad-label" x="${qxL}" y="${qyB}">${esc(labels.normal || "普通内容")}</text>
    <text class="scatter-quad-label" x="${qxR}" y="${qyB}" text-anchor="end">${esc(labels.reach || "高阅读低传播")}</text>`;
  let bubbles = "";
  pts.slice().sort((a, b) => rad(b) - rad(a)).forEach((p) => {
    const cxx = sx(Number(p.x)), cyy = sy(Number(p.y)), r = rad(p);
    bubbles += `<circle class="scatter-bubble" data-preview="${p.id}" cx="${cxx.toFixed(1)}" cy="${cyy.toFixed(1)}" r="${r.toFixed(1)}" fill="${esc(p.color || "var(--chart-1)")}" fill-opacity=".62" stroke="${esc(p.color || "var(--chart-1)")}" stroke-width="1.2"><title>${esc(p.title || "")}\n${esc(p.account_name || "")} · 阅读 ${esc(fmtNum(p.read_count))} · 爆款倍数 ${p.multiple == null ? "—" : "×" + p.multiple} · ${esc(p.grade_label || "")}\nX(${esc(ax.label)}): ${esc(fmtNum(p.x))} · Y(${esc(ay.label)}): ${esc(fmtRate(p.y))}\n收藏 ${esc(fmtNum(p.fav_count))} · 点击预览</title></circle>`;
  });
  const axisTitles = `<text class="scatter-axis-label" x="${pad.l + innerW / 2}" y="${height - 6}" text-anchor="middle">${esc(ax.label)}${ax.log ? "（对数坐标）" : ""}</text>
    <text class="scatter-axis-label" x="14" y="${pad.t + innerH / 2}" text-anchor="middle" transform="rotate(-90 14 ${pad.t + innerH / 2})">${esc(ay.label)}</text>`;
  return `<svg class="svg-chart" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" role="img">${grid}${lines}${bubbles}${qLabels}${axisTitles}</svg>`;
}

function gradeBadge(x) {
  if (!x || x.multiple == null) return '<span class="grade-badge na" title="可比样本不足或基线过低">样本不足</span>';
  return `<span class="grade-badge ${esc(x.grade || "na")}">${esc(x.grade_label || "")} ×${esc(x.multiple)}</span>`;
}
function typeTags(x) {
  const labels = (x && x.hot_type_labels) || [];
  return labels.length ? labels.map((l) => `<span class="tag tag-type">${esc(l)}</span>`).join(" ") : '<span class="muted small">—</span>';
}
function confTag(x) {
  if (!x) return "";
  if (x.confidence === "low") return '<span class="tag" title="该账号可比文章不足 10 篇，倍数可信度较低">低可信度</span>';
  if (x.confidence === "low_base") return '<span class="tag" title="账号基线阅读低于 50，不计算倍数">基线过低</span>';
  return "";
}
function signedPct(v) {
  if (v == null) return "—";
  return (v > 0 ? "↑ " : v < 0 ? "↓ " : "") + Math.abs(v).toFixed(1) + "%";
}
function escAttr(s) { return esc(String(s ?? "").replaceAll("\n", " ")); }

function renderMarkdownLite(text) {
  const lines = String(text || "").replaceAll("\r", "").split("\n");
  let html = "", inList = false;
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const closeList = () => { if (inList) { html += "</ul>"; inList = false; } };
  lines.forEach((raw) => {
    const line = raw.trim();
    if (!line) { closeList(); return; }
    if (/^#{1,4}\s+/.test(line)) {
      closeList();
      html += `<h3>${inline(line.replace(/^#{1,4}\s+/, ""))}</h3>`;
      return;
    }
    if (/^([-*+]\s+|\d+[.、]\s*)/.test(line)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${inline(line.replace(/^([-*+]\s+|\d+[.、]\s*)/, ""))}</li>`;
      return;
    }
    closeList();
    html += `<p>${inline(line)}</p>`;
  });
  closeList();
  return html;
}

/* ============================================================
 * Dashboard
 * ============================================================ */
function compassNote(v, invert = false) {
  if (v == null) return '<span class="muted">—</span>';
  const up = v > 0;
  const good = invert ? !up : up;
  return `<span class="${good ? "up" : "down"}">${up ? "↑" : v < 0 ? "↓" : ""} ${Math.abs(v).toFixed(1)}%</span>`;
}

function renderQuadrant(box, legendBox, data, opts = {}) {
  if (!box) return;
  box.innerHTML = svgScatterChart(data, { height: opts.height || 360, empty: opts.empty || "暂无可绘制的文章" });
  if (!legendBox) return;
  const accts = data.accounts || [];
  const labels = data.quadrant_labels || {};
  const q = data.quadrants || {};
  const acctHtml = accts.map((a) => `<span class="legend-item"><i class="chart-dot" style="background:${a.color}"></i>${esc(a.name)}</span>`).join("");
  const quadHtml = ["star", "spread", "reach", "normal"].map((k) => `<span class="legend-item" title="${esc(labels[k] || "")}"><b>${esc((labels[k] || "").split("（")[0])}</b> ${q[k] || 0} 篇</span>`).join("");
  legendBox.innerHTML = acctHtml + quadHtml;
}

async function loadDashQuadrant() {
  const days = Number($("#dash-days").value) || 30;
  const x = $("#dash-quad-x").value || "read";
  const y = $("#dash-quad-y").value || "share_rate";
  try {
    const q = await api(`/api/analytics/quadrant?x=${encodeURIComponent(x)}&y=${encodeURIComponent(y)}&days=${days}&limit=200`);
    renderQuadrant($("#dash-quadrant"), $("#dash-quad-legend"), q, { height: 320 });
  } catch (e) { $("#dash-quadrant").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function loadDashboard() {
  const days = Number($("#dash-days").value) || 30;
  try {
    const data = await api(`/api/stats?days=${days}`);
    const ov = data.overview || {};
    const ins = data.insights || {};
    const cur = ins.current || {};
    const ch = ins.changes || {};
    const verEl = $("#app-ver");
    if (verEl && data.app && data.app.version) verEl.textContent = "v" + data.app.version;
    if ($("#dash-criteria") && ins.criteria) $("#dash-criteria").textContent = ins.criteria;

    const articlesNote = `区间新增 ${fmtNum(cur.articles)} 篇 · 环比 ${signedPct(ch.articles_pct)}`;
    const cards = [
      ["文章总数", fmtNum(ov.articles), articlesNote, ""],
      ["有效公众号", `${fmtNum(ov.accounts_with_articles)} / ${fmtNum(ov.accounts)}`, `有文章 / 已添加 · 空账号 ${fmtNum(ov.empty_accounts)}`, ""],
      ["区间总阅读", fmtNum(cur.read_sum), `环比 ${signedPct(ch.read_pct)} · 阅读中位数 ${fmtNum(cur.median_read)}`, ""],
      ["发现爆款", fmtNum(cur.hot_count), `爆款倍数 ≥ 3 · 较上期 ${Number(ch.hot_delta || 0) >= 0 ? "+" : ""}${fmtNum(ch.hot_delta || 0)} 篇`, "danger"],
      ["平均分享率", fmtRate(cur.share_rate), `全库分享率 ${fmtRate(ov.share_rate)} · 收藏率 ${fmtRate(ov.fav_rate)}`, "warn"],
    ];
    $("#stats-grid").innerHTML = cards.map(([label, val, note, cls]) => `
      <div class="stat ${cls || ""}"><div class="stat-label">${esc(label)}</div>
      <div class="stat-value">${esc(val)}</div><div class="stat-note">${esc(note)}</div></div>`).join("");

    const daily = data.daily || [];
    const labels = daily.map((d) => (d.day || "").slice(5));
    const reads = daily.map((d) => d.read_sum || 0);
    const counts = daily.map((d) => d.count || 0);
    const totalRead = reads.reduce((a, b) => a + b, 0);
    const totalCount = counts.reduce((a, b) => a + b, 0);
    if (totalRead || totalCount) {
      $("#trend-line").innerHTML = svgComboChart(labels, counts, reads, { lineName: "累计阅读", empty: "暂无阅读数据" });
      const bestIdx = reads.indexOf(Math.max(...reads, 0));
      $("#trend-note").textContent = `近 ${days} 天发布 ${totalCount} 篇，按发文日累计阅读 ${fmtNum(totalRead)}` + (reads[bestIdx] ? `；单日发布文章累计阅读最高 ${fmtNum(reads[bestIdx])}（${daily[bestIdx].day}）` : "") + "。注意：这是发文日累计阅读，不是当天新增阅读。";
    } else {
      $("#trend-line").innerHTML = '<div class="empty">所选时间范围内还没有文章</div>';
      $("#trend-note").textContent = "";
    }

    const accounts = (data.top_accounts || []).slice().filter((a) => Number(a.article_count || 0) > 0).sort((a, b) => (b.read_sum || 0) - (a.read_sum || 0));
    $("#dash-acc-bars").innerHTML = accounts.length
      ? barsH(accounts.slice(0, 8).map((a) => ({ label: a.name, value: a.read_sum || 0, sub: `${a.article_count} 篇 · 中位 ${fmtNum(a.median_read)}` })), { format: fmtNum })
      : '<div class="empty">还没有公众号数据，去「采集中心」添加第一篇链接吧。</div>';
    if ($("#dash-acc-note")) $("#dash-acc-note").textContent = `有效账号 ${fmtNum(ov.accounts_with_articles)} 个，空账号 ${fmtNum(ov.empty_accounts)} 个；点击公众号页的「画像」可看单号趋势与对标。`;

    const src = ov.by_source || {};
    const srcItems = Object.keys(src).map((k) => ({ label: SOURCE_LABELS[k] || k, value: src[k] }));
    $("#dash-source").innerHTML = donutChart(srcItems);

    const total = Number(ov.read_sum || 0);
    const rows = [
      ["分享", ov.share_sum], ["收藏", ov.fav_sum], ["评论数", ov.comment_sum], ["赞", ov.like_sum], ["推荐", ov.wow_sum],
    ];
    const maxVal = Math.max(1, ...rows.map((r) => Number(r[1] || 0)));
    $("#dash-engagement").innerHTML = total
      ? `<div class="metric-list">` + rows.map(([name, val]) => {
          const rate = total ? (Number(val || 0) / total * 100) : 0;
          return `<div class="metric-row"><span class="metric-name">${name}</span>
            <div class="metric-track"><div class="metric-fill" style="width:${Math.max(2, Math.round((Number(val || 0) / maxVal) * 100))}%"></div></div>
            <span class="metric-val">${fmtNum(val)} <span>${fmtRate(rate)}</span></span></div>`;
        }).join("") + `</div>
        <div class="muted small" style="margin-top:10px">评论数 ${fmtNum(ov.comment_sum)} 条是微信接口返回的留言计数；已抓取到评论正文 ${fmtNum(ov.comments_fetched)} 条（${fmtNum(ov.articles_with_comments)} 篇）。两者口径不同。</div>`
      : '<div class="empty">尚无互动数据，去「数据同步」页配置微信会话后刷新。</div>';

    const recent = data.recent_articles || [];
    $("#recent-table").innerHTML = `
      <thead><tr><th>标题</th><th>公众号</th><th>发布时间</th><th class="num">阅读</th><th class="num">赞</th><th class="num">推荐</th><th>来源</th><th></th></tr></thead>
      <tbody>${recent.length ? recent.map((r) => `
        <tr><td class="col-title"><a class="title-link" data-preview="${r.id}" title="${escAttr(r.title)}">${esc(r.title || "（无标题）")}</a></td>
        <td class="nowrap">${esc(r.account_name || "")}</td><td class="nowrap">${esc(fmtDate(r.publish_ts))}</td>
        <td class="num">${fmtNum(r.read_count)}</td><td class="num">${fmtNum(r.like_count)}</td><td class="num">${fmtNum(r.wow_count)}</td>
        <td>${sourceTag(r.source)}</td>
        <td><button class="icon-action" data-preview="${r.id}">预览</button></td></tr>`).join("")
        : '<tr><td colspan="8"><div class="empty">暂无文章</div></td></tr>'}</tbody>`;

    // 热门选题
    const topics = ins.hot_topics || [];
    $("#dash-topics").innerHTML = topics.length ? `<div class="mini-table">` + topics.map((t) => `
      <div class="mini-row" data-goto-analytics="topics" title="查看选题研究">
        <div class="mr-title"><div class="mr-kw">${esc(t.keyword)}</div>
          <div class="mr-sub">${fmtNum(t.count)} 篇 · 覆盖 ${fmtNum(t.account_count)} 个号 · 均阅 ${fmtNum(t.avg_read)}</div></div>
        <div class="mr-val"><b>${t.median_multiple == null ? "—" : "×" + t.median_multiple}</b>中位倍数</div>
      </div>`).join("") + `</div>`
      : '<div class="empty">还没有足够复现的选题关键词。采集更多文章并刷新互动数据后再来看。</div>';

    // 今日值得研究
    const worth = ins.worth_articles || [];
    const wt = $("#worth-table");
    wt.innerHTML = worth.length ? `
      <thead><tr><th>#</th><th>标题</th><th>公众号</th><th class="num">阅读</th><th>爆款倍数 / 分级</th><th>爆款类型</th><th class="num">分享率</th><th class="num">收藏率</th></tr></thead>
      <tbody>${worth.map((x, i) => `<tr>
        <td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
        <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a></td>
        <td class="nowrap">${esc(x.account_name || "")}</td>
        <td class="num"><b>${fmtNum(x.read_count)}</b></td>
        <td class="nowrap">${gradeBadge(x)} ${confTag(x)}</td>
        <td>${typeTags(x)}</td>
        <td class="num">${fmtRate(x.share_rate)}</td>
        <td class="num">${fmtRate(x.fav_rate)}</td>
      </tr>`).join("")}</tbody>`
      : '<tbody><tr><td><div class="empty">所选周期内还没有带阅读数据的文章。</div></td></tr></tbody>';

    loadDashQuadrant();
  } catch (e) {
    toast(e.message, true);
  }
}

/* ============================================================
 * Accounts management
 * ============================================================ */
async function loadAccountsPage() {
  try {
    const [data, stats] = await Promise.all([api("/api/accounts"), api("/api/stats?days=30")]);
    const items = data.items || [];
    const ov = (stats && stats.overview) || {};
    const effective = items.filter((a) => Number(a.article_count || 0) > 0).length;
    const withMetrics = items.filter((a) => Number(a.metrics_count || 0) > 0).length;
    const totalRead = items.reduce((s, a) => s + Number(a.read_sum || 0), 0);
    const totalTracked = items.reduce((s, a) => s + Number(a.tracked_count || 0), 0);
    const cards = [
      ["公众号", `${effective} / ${items.length}`, `有文章 / 已添加 · 空账号 ${items.length - effective}`],
      ["文章总数", fmtNum(items.reduce((s, a) => s + Number(a.article_count || 0), 0)), `有指标 ${fmtNum(totalTracked)} 篇`],
      ["有互动数据", fmtNum(withMetrics), "已回填过阅读数据的公众号"],
      ["总阅读量", fmtNum(totalRead), `整体分享率 ${fmtRate(totalRead ? items.reduce((s, a) => s + Number(a.share_sum || 0), 0) / totalRead * 100 : 0)}`],
      ["媒体资源", `${fmtNum(ov.assets)} / ${fmtNum(ov.videos || 0)}`, "本地图片 / 视频引用"],
    ];
    $("#acc-stats").innerHTML = cards.map(([label, val, note]) => `
      <div class="stat"><div class="stat-label">${esc(label)}</div><div class="stat-value">${esc(val)}</div><div class="stat-note">${esc(note)}</div></div>`).join("");

    const table = $("#accounts-table");
    state.accounts = items;
    if (!items.length) {
      table.innerHTML = '<tbody><tr><td><div class="empty">还没有公众号。去「采集中心」采集文章后会自动归并。</div></td></tr></tbody>';
      return;
    }
    table.innerHTML = `
      <thead><tr><th>公众号</th><th>分类</th><th>标签</th><th class="num">文章</th><th class="num">有指标</th><th class="num">总阅读</th><th class="num">阅读中位数</th><th class="num">平均阅读</th><th class="num">分享率</th><th>最新发布</th><th>操作</th></tr></thead>
      <tbody>${items.map((a) => `
        <tr>
          <td><div class="acc-cell"><div class="avatar">${esc((a.name || "?").slice(0, 1))}</div>
            <div class="acc-meta"><div class="account-name">${esc(a.name)}</div><div class="biz">${esc(a.biz || "无 biz")}</div></div></div></td>
          <td>${a.category ? `<span class="tag tag-cat">${esc(a.category)}</span>` : '<span class="muted small">未分类</span>'}</td>
          <td><div class="tag-list">${(a.tags || []).length ? a.tags.map((t) => `<span class="tag">${esc(t)}</span>`).join("") : '<span class="muted small">—</span>'}</div></td>
          <td class="num">${fmtNum(a.article_count)}</td>
          <td class="num">${fmtNum(a.metrics_count)}</td>
          <td class="num">${fmtNum(a.read_sum)}</td>
          <td class="num">${Number(a.article_count) ? fmtNum(a.median_read) : "—"}</td>
          <td class="num">${Number(a.article_count) ? fmtNum(a.avg_read) : "—"}</td>
          <td class="num">${Number(a.read_sum) ? fmtRate(a.share_rate) : "—"}</td>
          <td class="nowrap">${esc(a.latest_time || "—")}</td>
          <td><div class="row-actions">
            <button class="icon-action" data-acc-profile="${a.id}" ${Number(a.article_count) ? "" : "disabled title='尚无文章'"}>画像</button>
            <button class="icon-action" data-acc-view="${esc(a.name)}">查看文章</button>
            <button class="icon-action" data-acc-meta="${a.id}">分类/标签</button>
            <button class="icon-action" data-acc-rename="${a.id}" data-acc-name="${esc(a.name)}">重命名</button>
            <button class="icon-action danger" data-acc-del="${a.id}" data-acc-name="${esc(a.name)}" data-acc-count="${a.article_count}">删除</button>
          </div></td>
        </tr>`).join("")}</tbody>`;
  } catch (e) {
    toast(e.message, true);
  }
}

/* ============================================================
 * Account category / tags modal
 * ============================================================ */
function parseTagInput(text) {
  const out = [];
  String(text || "").split(/[,，、;；\n]+/).forEach((raw) => {
    const t = raw.trim().replace(/^#/, "").trim().slice(0, 24);
    if (t && !out.includes(t) && out.length < 20) out.push(t);
  });
  return out;
}

function openAccMetaModal(accountId) {
  const acc = (state.accounts || []).find((a) => Number(a.id) === Number(accountId));
  if (!acc) return;
  state.accMeta = { id: Number(accountId) };
  $("#am-acc-name").textContent = acc.name;
  $("#am-category").value = acc.category || "";
  $("#am-tags").value = (acc.tags || []).join(", ");
  const cats = Array.from(new Set((state.accounts || []).map((a) => (a.category || "").trim()).filter(Boolean)))
    .sort((x, y) => x.localeCompare(y, "zh-CN"));
  $("#am-cat-list").innerHTML = cats.map((c) => `<option value="${esc(c)}"></option>`).join("");
  $("#am-cat-suggest").innerHTML = cats.length
    ? '<span class="muted small">已有分类：</span>' + cats.map((c) => `<button type="button" class="tag tag-pick" data-am-cat="${esc(c)}">${esc(c)}</button>`).join("")
    : '<span class="muted small">还没有分类，直接输入一个即可</span>';
  const tags = Array.from(new Set((state.accounts || []).flatMap((a) => a.tags || [])))
    .sort((x, y) => x.localeCompare(y, "zh-CN"));
  $("#am-tag-suggest").innerHTML = tags.length
    ? '<span class="muted small">已有标签：</span>' + tags.map((t) => `<button type="button" class="tag tag-pick" data-am-tag="${esc(t)}">${esc(t)}</button>`).join("")
    : '<span class="muted small">还没有标签，输入后用逗号分隔多个</span>';
  $("#acc-meta-mask").hidden = false;
  $("#am-category").focus();
}

function closeAccMetaModal() {
  const mask = $("#acc-meta-mask");
  if (mask) mask.hidden = true;
  state.accMeta = null;
}

async function saveAccMeta() {
  if (!state.accMeta) return;
  const id = state.accMeta.id;
  const category = $("#am-category").value.trim();
  const tags = parseTagInput($("#am-tags").value);
  const btn = $("#am-save");
  setLoading(btn, true, "保存中…");
  try {
    await api(`/api/accounts/${id}`, { method: "PATCH", body: { category, tags } });
    toast("分类与标签已保存");
    closeAccMetaModal();
    loadAccounts();
    loadAccountsPage();
  } catch (e) { toast(e.message, true); }
  finally { setLoading(btn, false); }
}

/* ============================================================
 * Account profile (公众号画像)
 * ============================================================ */
async function loadProfile(id) {
  state.profile.id = Number(id);
  try {
    const data = await api(`/api/accounts/${id}/profile`);
    state.profile.data = data;
    renderProfile();
  } catch (e) { toast(e.message, true); }
}

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function renderProfile() {
  const d = state.profile.data;
  if (!d) return;
  const a = d.account || {};
  const k = d.kpis || {};
  const freq = d.frequency || {};
  $("#profile-head").innerHTML = `
    <div class="avatar">${esc((a.name || "?").slice(0, 1))}</div>
    <div style="flex:1;min-width:200px">
      <h2>${esc(a.name)}</h2>
      <div class="profile-meta">${esc(a.biz || "无 biz")} · 首次发布 ${esc(k.first_publish || "—")} · 最近发布 ${esc(k.latest_publish || "—")}</div>
    </div>
    <div class="row-actions">
      <button class="btn btn-sm" data-acc-view="${esc(a.name)}">查看全部文章</button>
      <button class="btn btn-sm" data-acc-rename="${a.id}" data-acc-name="${esc(a.name)}">重命名</button>
    </div>`;
  $("#profile-criteria").textContent = d.criteria || "";
  const cards = [
    ["文章数", fmtNum(k.articles), `有指标 ${fmtNum(k.tracked)} · 未回填 ${fmtNum(k.untracked)}`, ""],
    ["总阅读 / 中位数", `${fmtNum(k.read_sum)}`, `阅读中位数 ${fmtNum(k.median_read)} · 平均 ${fmtNum(k.avg_read)}`, ""],
    ["整体分享率", fmtRate(k.share_rate), `收藏率 ${fmtRate(k.fav_rate)} · 评论率 ${fmtRate(k.comment_rate)}`, "warn"],
    ["爆款数", fmtNum(k.hot_count), `爆款率 ${fmtRate(k.hot_rate)} · 爆款倍数 ≥ 3`, "danger"],
    ["发文频率", freq.posts_per_week != null ? `${freq.posts_per_week} 篇/周` : "—", freq.avg_gap_days != null ? `平均间隔 ${freq.avg_gap_days} 天 · 跨度 ${freq.span_days} 天` : "暂无足够时间数据", ""],
  ];
  $("#profile-kpis").innerHTML = cards.map(([label, val, note, cls]) => `
    <div class="stat ${cls || ""}"><div class="stat-label">${esc(label)}</div><div class="stat-value">${esc(val)}</div><div class="stat-note">${esc(note)}</div></div>`).join("");

  // ① 趋势
  const trend = d.trend || [];
  if (trend.length) {
    const labels = trend.map((t) => (t.day || "").slice(5));
    const counts = trend.map((t) => t.count || 0);
    const medians = trend.map((t) => t.median_read || 0);
    $("#profile-trend").innerHTML = svgComboChart(labels, counts, medians, { lineName: "阅读中位数", height: 230, empty: "暂无趋势数据" });
    const best = trend.slice().sort((x, y) => (y.median_read || 0) - (x.median_read || 0))[0];
    $("#profile-trend-note").textContent = `按发布日期展示每天发文数与该日文章的阅读中位数；中位阅读最高的一天是 ${best.day}（${fmtNum(best.median_read)}，${best.count} 篇）。`;
  } else {
    $("#profile-trend").innerHTML = '<div class="empty">暂无带发布时间的文章</div>';
    $("#profile-trend-note").textContent = "";
  }

  // ② 热力图
  renderProfileHeatmap();
  // ③ 内容类型
  const types = d.content_types || [];
  $("#profile-types").innerHTML = types.length
    ? barsH(types.map((t) => ({ label: t.label, value: t.count, sub: `中位阅读 ${fmtNum(t.median_read)} · 中位倍数 ${t.median_multiple == null ? "—" : "×" + t.median_multiple}` })), { format: fmtNum, empty: "暂无内容类型数据" })
    : '<div class="empty">暂无内容类型数据</div>';

  // ④ 标题风格
  const ts = d.title_style || {};
  const patternHtml = (ts.patterns || []).length
    ? barsH(ts.patterns.map((p) => ({ label: p.pattern, value: p.median_multiple || 0, sub: `${p.count} 篇 · 均阅 ${fmtNum(p.avg_read)}` })), { format: (v) => "×" + Number(v).toFixed(2), empty: "暂无明显标题模式" })
    : '<div class="empty">暂无明显标题模式</div>';
  $("#profile-title-style").innerHTML = `
    <div class="style-grid">
      <div class="style-stat"><b>${esc(ts.avg_length ?? "—")}</b><span>平均标题长度（字）</span></div>
      <div class="style-stat"><b>${esc((ts.digit_pct ?? 0) + "%")}</b><span>含数字</span></div>
      <div class="style-stat"><b>${esc((ts.question_pct ?? 0) + "%")}</b><span>疑问句式</span></div>
      <div class="style-stat"><b>${esc((ts.first_person_pct ?? 0) + "%")}</b><span>第一人称</span></div>
      <div class="style-stat"><b>${esc((ts.exclaim_pct ?? 0) + "%")}</b><span>强情绪表达</span></div>
    </div>
    <div class="muted small" style="margin-bottom:6px">常见标题模式（按爆款倍数中位数）</div>
    ${patternHtml}`;

  // ⑤ 爆款规律
  const hp = d.hot_patterns || {};
  $("#profile-observations").innerHTML = (hp.observations || []).map((o) => `<div class="obs-item ${/推测/.test(o) ? "spec" : ""}">${esc(o)}</div>`).join("");
  const topArts = hp.top_articles || [];
  $("#profile-hot-table").innerHTML = topArts.length ? `
    <div class="muted small" style="margin: 6px 0">阅读表现最好的文章（按爆款倍数）</div>
    <div class="table-wrap"><table class="table compact">
      <thead><tr><th>标题</th><th class="num">阅读</th><th>爆款倍数</th><th>类型</th><th class="num">分享率</th></tr></thead>
      <tbody>${topArts.map((x) => `<tr>
        <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a></td>
        <td class="num"><b>${fmtNum(x.read_count)}</b></td>
        <td class="nowrap">${gradeBadge(x)}</td>
        <td>${typeTags(x)}</td>
        <td class="num">${fmtRate(x.share_rate)}</td>
      </tr>`).join("")}</tbody>
    </table></div>` : '<div class="empty">暂无带阅读数据的文章</div>';

  // ⑥ 对标账号对比
  const cmp = d.compare || {};
  const dims = cmp.dims || [];
  const accts = cmp.accounts || [];
  const fmtRaw = (key, v) => key === "read_perf" ? fmtNum(v) : (key === "stability" ? Number(v).toFixed(0) : fmtRate(v));
  $("#profile-compare").innerHTML = accts.length ? `
    <thead><tr><th>账号</th>${dims.map((dm) => `<th class="num">${esc(dm.label)}</th>`).join("")}</tr></thead>
    <tbody>${accts.map((ca) => `<tr style="${ca.is_current ? "background:var(--accent-soft)" : ""}">
      <td class="nowrap"><b>${esc(ca.name)}</b>${ca.is_current ? ' <span class="tag tag-api">当前</span>' : ""}<div class="muted small">${fmtNum(ca.tracked)} 篇有指标</div></td>
      ${dims.map((dm) => `<td class="num"><b>${esc(fmtRaw(dm.key, ca.raw[dm.key]))}</b><div class="muted small">相对 ${ca.score[dm.key]}</div></td>`).join("")}
    </tr>`).join("")}</tbody>` : '<tbody><tr><td><div class="empty">暂无对比数据</div></td></tr></tbody>';
}

function renderProfileHeatmap() {
  const box = $("#profile-heatmap");
  const d = state.profile.data;
  if (!box || !d) return;
  const hm = d.heatmap || {};
  const cells = hm.cells || [];
  const metric = state.profile.heatMetric || "count";
  const metricLabel = { count: "发文数", median_read: "阅读中位数", share_rate: "分享率" }[metric] || "发文数";
  const maxVal = Math.max(1, ...cells.map((c) => Number(c[metric]) || 0));
  let html = '<div class="heat-grid"><div></div>';
  for (let h = 0; h < 24; h++) html += `<div class="heat-head">${h % 3 === 0 ? h : ""}</div>`;
  for (let w = 0; w < 7; w++) {
    html += `<div class="heat-label">${WEEKDAYS[w]}</div>`;
    for (let h = 0; h < 24; h++) {
      const c = cells.find((x) => x.weekday === w && x.hour === h) || { count: 0, median_read: 0, share_rate: 0 };
      const val = Number(c[metric]) || 0;
      const intensity = metric === "median_read" ? Math.sqrt(val / maxVal) : Math.sqrt(val / maxVal);
      const bg = val > 0 ? `color-mix(in srgb, var(--accent) ${Math.max(12, Math.round(intensity * 92))}%, var(--surface-2))` : "var(--surface-2)";
      html += `<div class="heat-cell ${val > 0 ? "has" : ""}" style="background:${bg}" title="${WEEKDAYS[w]} ${String(h).padStart(2, "0")}:00 · 发文 ${c.count} 篇 · 阅读中位数 ${fmtNum(c.median_read)} · 分享率 ${fmtRate(c.share_rate)}"></div>`;
    }
  }
  html += "</div>";
  box.innerHTML = html;
  const slots = hm.top_slots || [];
  const note = hm.has_enough_for_inference
    ? (slots.length ? `样本足够，可参考的高表现时段：` + slots.map((s) => `${WEEKDAYS[s.weekday]} ${s.hour} 点（${s.count} 篇，中位阅读 ${fmtNum(s.median_read)}）`).join("；") + "。" : "样本足够，但同一时段重复发文较少，暂无稳定的高表现时段。")
    : `${hm.note || ""} 当前显示：${metricLabel}。`;
  $("#profile-heat-note").textContent = note;
}

/* ============================================================
 * Articles
 * ============================================================ */
async function loadAccounts() {
  try {
    const data = await api("/api/accounts");
    const items = data.items || [];
    state.accounts = items;
    ["#f-account", "#an-account"].forEach((selId) => {
      const sel = $(selId);
      if (!sel) return;
      const cur = sel.value;
      const first = selId === "#f-account" ? '<option value="">全部公众号</option>' : '<option value="">全部公众号</option>';
      sel.innerHTML = first + items.map((a) => `<option value="${esc(a.name)}">${esc(a.name)}（${a.article_count}）</option>`).join("");
      if (cur && items.some((a) => a.name === cur)) sel.value = cur;
    });
    const histSel = $("#hist-account");
    if (histSel) {
      const withBiz = items.filter((a) => (a.biz || "").trim());
      const noBiz = items.filter((a) => !(a.biz || "").trim());
      const cur = histSel.value;
      histSel.innerHTML =
        '<option value="">不选，手动填下面的链接或 __biz</option>' +
        withBiz.map((a) => `<option value="${esc(a.biz.trim())}">${esc(a.name)}（${a.article_count} 篇）</option>`).join("") +
        (noBiz.length ? `<option disabled>以下账号暂缺 __biz，需粘贴一次文章链接：${esc(noBiz.map((a) => a.name).join("、"))}</option>` : "");
      if (cur && withBiz.some((a) => a.biz.trim() === cur)) histSel.value = cur;
      else syncHistoryAccount();
    }
    const tagSel = $("#f-tag");
    if (tagSel) {
      const tagCount = new Map();
      items.forEach((a) => (a.tags || []).forEach((t) => tagCount.set(t, (tagCount.get(t) || 0) + 1)));
      const allTags = Array.from(tagCount.keys()).sort((x, y) => x.localeCompare(y, "zh-CN"));
      const curTag = tagSel.value || state.articles.tag || "";
      tagSel.innerHTML = '<option value="">全部标签</option>' +
        allTags.map((t) => `<option value="${esc(t)}">${esc(t)}（${tagCount.get(t)}）</option>`).join("");
      tagSel.value = allTags.includes(curTag) ? curTag : "";
      state.articles.tag = tagSel.value;
    }
    renderAccountTree();
  } catch (e) { /* ignore */ }
}

/* 左侧树状公众号目录：分类 → 账号，底部标签筛选；点击即筛选文章库 */
function renderAccountTree() {
  const box = $("#acc-tree");
  if (!box) return;
  const items = state.accounts || [];
  const kw = (($("#tree-search") && $("#tree-search").value) || "").trim().toLowerCase();
  const totalArticles = items.reduce((s, a) => s + Number(a.article_count || 0), 0);
  const curAccount = $("#f-account") ? $("#f-account").value : "";
  const curCategory = state.articles.category || "";
  const curTag = ($("#f-tag") ? $("#f-tag").value : "") || state.articles.tag || "";
  const hitKw = (a) => !kw || [a.name, a.category || "", ...(a.tags || [])].some((x) => String(x).toLowerCase().includes(kw));

  const byCat = new Map();
  items.forEach((a) => {
    const c = (a.category || "").trim();
    if (!byCat.has(c)) byCat.set(c, []);
    byCat.get(c).push(a);
  });
  const cats = Array.from(byCat.keys()).sort((x, y) => {
    if (!x) return 1;
    if (!y) return -1;
    return x.localeCompare(y, "zh-CN");
  });

  let html = `<button class="tree-item tree-root ${!curAccount && !curCategory && !curTag ? "active" : ""}" data-tree-all="1">
      <span class="tree-ico">▦</span><span class="tree-label">全部文章</span><span class="tree-count">${fmtNum(totalArticles)}</span></button>`;

  let shownGroups = 0;
  for (const c of cats) {
    const all = byCat.get(c);
    const kwHitCat = !!kw && c.toLowerCase().includes(kw);
    const accs = all.filter(hitKw);
    if (kw && !kwHitCat && !accs.length) continue;
    shownGroups += 1;
    const key = c || "__none__";
    const collapsed = state.treeCollapsed.has(key);
    const count = all.reduce((s, a) => s + Number(a.article_count || 0), 0);
    const shown = kw && !kwHitCat ? accs : all;
    html += `<div class="tree-group">
      <div class="tree-item tree-cat ${curCategory === key ? "active" : ""}" data-tree-cat="${esc(key)}" title="${esc(c || "未分类")}">
        <span class="tree-toggle" data-tree-toggle="${esc(key)}" title="展开 / 收起">${collapsed ? "▸" : "▾"}</span>
        <span class="tree-label">${esc(c || "未分类")}</span>
        <span class="tree-count">${fmtNum(count)}</span>
      </div>`;
    if (!collapsed) {
      html += '<div class="tree-children">';
      if (!shown.length) html += '<div class="tree-empty muted small">无匹配公众号</div>';
      shown.forEach((a) => {
        const on = curAccount === a.name;
        html += `<button class="tree-item tree-acc ${on ? "active" : ""}" data-tree-account="${esc(a.name)}" title="${esc(a.name)}">
          <span class="tree-avatar">${esc((a.name || "?").slice(0, 1))}</span>
          <span class="tree-label">${esc(a.name)}</span>
          <span class="tree-count">${fmtNum(a.article_count)}</span></button>`;
      });
      html += "</div>";
    }
    html += "</div>";
  }
  if (!items.length) html += '<div class="tree-empty muted small">还没有公众号，去采集中心添加</div>';
  else if (kw && !shownGroups) html += '<div class="tree-empty muted small">没有匹配的公众号</div>';

  const tagCount = new Map();
  items.forEach((a) => (a.tags || []).forEach((t) => tagCount.set(t, (tagCount.get(t) || 0) + 1)));
  const tags = Array.from(tagCount.keys())
    .sort((x, y) => x.localeCompare(y, "zh-CN"))
    .filter((t) => !kw || t.toLowerCase().includes(kw) || items.some((a) => (a.tags || []).includes(t) && hitKw(a)));
  if (tags.length) {
    html += `<div class="tree-tags-head">标签</div><div class="tree-tags">` +
      tags.map((t) => `<button class="tag tree-tag ${curTag === t ? "active" : ""}" data-tree-tag="${esc(t)}" title="筛选带此标签的公众号文章">${esc(t)}<span class="tree-count">${tagCount.get(t)}</span></button>`).join("") +
      "</div>";
  }
  box.innerHTML = html;
  const cnt = $("#tree-count");
  if (cnt) cnt.textContent = `${cats.length} 组 · ${items.length} 个号`;
  const note = $("#tree-note");
  if (note) {
    const missing = items.filter((a) => !(a.category || "").trim()).length;
    note.textContent = items.length && missing
      ? `还有 ${missing} 个号未分类，可在「公众号」页设置分类与标签。`
      : "";
  }
}

function applyTreeFilter(patch) {
  if ("category" in patch) state.articles.category = patch.category || "";
  if ("tag" in patch) {
    state.articles.tag = patch.tag || "";
    const tagSel = $("#f-tag");
    if (tagSel) {
      const has = Array.from(tagSel.options).some((o) => o.value === state.articles.tag);
      tagSel.value = has ? state.articles.tag : "";
      state.articles.tag = tagSel.value;
    }
  }
  if ("account" in patch) {
    const accSel = $("#f-account");
    if (accSel) accSel.value = patch.account || "";
  }
  state.articles.offset = 0;
  clearArticleSelection();
  renderAccountTree();
  loadArticles();
}

// 下拉选中的账号与手填的链接 / __biz 双向同步
function syncHistoryAccount() {
  const sel = $("#hist-account");
  if (!sel) return;
  const src = $("#hist-source").value.trim();
  const hit = (state.accounts || []).find((a) => {
    const biz = (a.biz || "").trim();
    return biz && (src === biz || src.includes("__biz=" + biz + "&") || src.endsWith("__biz=" + biz));
  });
  sel.value = hit ? hit.biz.trim() : "";
}

const NUM_FILTERS = [
  ["#f-min-read", "min_read", "阅读≥"],
  ["#f-max-read", "max_read", "阅读≤"],
  ["#f-min-like", "min_like", "赞≥"],
  ["#f-min-wow", "min_wow", "推荐≥"],
  ["#f-min-share", "min_share", "分享≥"],
  ["#f-min-fav", "min_fav", "收藏≥"],
  ["#f-min-comment", "min_comment", "评论≥"],
];

async function loadArticles() {
  const q = $("#f-q").value.trim();
  const account = $("#f-account").value;
  const from = $("#f-from").value;
  const to = $("#f-to").value;
  const tagSel = $("#f-tag");
  const tag = tagSel ? tagSel.value : (state.articles.tag || "");
  state.articles.tag = tag;
  const params = new URLSearchParams({
    limit: state.articles.limit, offset: state.articles.offset,
    sort: state.articles.sort, order: state.articles.order,
  });
  if (q) params.set("q", q);
  if (account) params.set("account", account);
  if (state.articles.category) params.set("category", state.articles.category);
  if (tag) params.set("tag", tag);
  if (from) params.set("date_from", from);
  if (to) params.set("date_to", to);
  NUM_FILTERS.forEach(([sel, key]) => {
    const el = $(sel);
    const v = el ? el.value.trim() : "";
    if (v !== "") params.set(key, v);
  });
  try {
    const data = await api("/api/articles?" + params.toString());
    state.articles.total = data.total;
    state.articles.items = data.items;
    // 当前筛选条件下的全部文章 id（不止本页），用于跨页全选与批量下载
    state.articles.ids = Array.isArray(data.ids) ? data.ids : data.items.map((i) => i.id);
    renderArticles();
  } catch (e) { toast(e.message, true); }
}

function sortHeader(key, label) {
  const active = state.articles.sort === key;
  const ico = active ? (state.articles.order === "asc" ? "▲" : "▼") : "↕";
  return `<button class="th-sort ${active ? "active" : ""}" data-sort="${key}" title="点击按「${label}」排序（再点切换升序 / 降序）">${label}<span class="sort-ico">${ico}</span></button>`;
}

function renderArticleFilterNote() {
  const note = $("#f-active-note");
  if (!note) return;
  const bits = [];
  if (state.articles.category) bits.push("分类：" + (state.articles.category === "__none__" ? "未分类" : state.articles.category));
  if (state.articles.tag) bits.push("标签：" + state.articles.tag);
  NUM_FILTERS.forEach(([sel, , label]) => {
    const el = $(sel);
    const v = el ? el.value.trim() : "";
    if (v !== "") bits.push(`${label}${v}`);
  });
  note.textContent = bits.length ? "当前：" + bits.join(" · ") : "";
}

function renderArticles() {
  const { items, total, limit, offset } = state.articles;
  const table = $("#articles-table");
  if (!items.length) {
    table.innerHTML = '<tbody><tr><td><div class="empty">没有匹配的文章。可以调整筛选条件，或去「采集中心」新增文章。</div></td></tr></tbody>';
  } else {
    table.innerHTML = `
      <thead><tr><th style="width:28px"></th><th>标题</th><th>公众号</th>
        <th>${sortHeader("publish_ts", "发布时间")}</th>
        <th>${sortHeader("fetched_at", "抓取时间")}</th>
        <th class="num">${sortHeader("read_count", "阅读")}</th>
        <th class="num">${sortHeader("like_count", "赞")}</th>
        <th class="num">${sortHeader("wow_count", "推荐")}</th>
        <th class="num">${sortHeader("share_count", "分享")}</th>
        <th class="num">${sortHeader("fav_count", "收藏")}</th>
        <th class="num">${sortHeader("share_rate", "分享率")}</th>
        <th class="num">${sortHeader("comment_count", "评论数")}</th>
        <th>来源</th><th>操作</th></tr></thead>
      <tbody>${items.map((r) => {
        const read = Number(r.read_count || 0);
        const shareRate = read ? (Number(r.share_count || 0) / read * 100) : 0;
        return `
        <tr>
          <td><input type="checkbox" class="row-check" data-id="${r.id}" ${state.selected.has(r.id) ? "checked" : ""}></td>
          <td class="col-title"><a class="title-link" data-preview="${r.id}" title="${escAttr(r.title)}">${r.is_original ? '<span class="tag tag-orig">原创</span> ' : ""}${esc(r.title || "（无标题）")}</a>
            ${r.digest ? `<div class="digest">${esc(r.digest)}</div>` : ""}</td>
          <td class="nowrap">${esc(r.account_name || "")}</td>
          <td class="nowrap">${esc(fmtDate(r.publish_ts))}</td>
          <td class="nowrap" title="${escAttr(r.fetched_time || "")}">${r.fetched_at ? esc(fmtDateTime(r.fetched_at)) : "—"}</td>
          <td class="num">${fmtNum(r.read_count)}</td><td class="num">${fmtNum(r.like_count)}</td>
          <td class="num">${fmtNum(r.wow_count)}</td><td class="num">${fmtNum(r.share_count)}</td>
          <td class="num">${fmtNum(r.fav_count)}</td><td class="num">${read ? fmtRate(shareRate) : "—"}</td><td class="num">${fmtNum(r.comment_count)}</td>
          <td>${sourceTag(r.source)}</td>
          <td><div class="row-actions"><button class="icon-action" data-preview="${r.id}">预览</button>
          <button class="icon-action" data-quick="md" data-id="${r.id}">MD</button>
          <button class="icon-action" data-quick="html" data-id="${r.id}">HTML</button>
          <button class="icon-action danger" data-del="${r.id}">删除</button></div></td>
        </tr>`;
      }).join("")}</tbody>`;
  }
  const pages = Math.max(1, Math.ceil(total / limit));
  const page = Math.floor(offset / limit) + 1;
  $("#page-info").textContent = `共 ${total} 篇 · 第 ${page} / ${pages} 页`;
  $("#btn-prev").disabled = offset <= 0;
  $("#btn-next").disabled = offset + limit >= total;
  renderArticleFilterNote();
  updateSelectionUI();
}

function updateSelectionUI() {
  const { items, ids, total, limit } = state.articles;
  const selected = state.selected.size;
  const pages = Math.max(1, Math.ceil(total / limit));
  $("#sel-count").textContent = selected
    ? `已选 ${selected} 篇 / 筛选结果 ${total} 篇（共 ${pages} 页，翻页保留勾选）`
    : "已选 0 篇";
  const pageIds = items.map((i) => i.id);
  const allChecked = pageIds.length > 0 && pageIds.every((id) => state.selected.has(id));
  const someChecked = pageIds.some((id) => state.selected.has(id));
  const cb = $("#check-page");
  cb.checked = allChecked;
  cb.indeterminate = !allChecked && someChecked;
  const allCb = $("#check-all-filtered");
  if (allCb) {
    const allIds = ids || [];
    const allSelected = allIds.length > 0 && allIds.every((id) => state.selected.has(id));
    const someSelected = allIds.some((id) => state.selected.has(id));
    allCb.checked = allSelected;
    allCb.indeterminate = !allSelected && someSelected;
  }
  const clearBtn = $("#btn-clear-selection");
  if (clearBtn) clearBtn.hidden = selected === 0;
}

// 筛选条件变化时清空勾选，避免把上一个筛选结果的选中项混进这次批量操作
function clearArticleSelection() {
  state.selected.clear();
}

async function deleteArticles(ids) {
  if (!ids.length) return;
  const res = await api("/api/articles", { method: "DELETE", body: { ids } });
  ids.forEach((id) => state.selected.delete(id));
  return res;
}

async function doExport(ids, formats, excel, zip) {
  if (!ids.length) { toast("请先选择文章", true); return; }
  try {
    const res = await api("/api/export", { method: "POST", body: { ids, formats, excel, zip: !!zip } });
    triggerDownload(res.download_url);
    toast(`已生成 ${res.count} 个导出文件，开始下载`);
  } catch (e) { toast(e.message, true); }
}

/* ============================================================
 * Preview drawer
 * ============================================================ */
function renderDrawerExtra(d) {
  const box = $("#drawer-extra");
  if (!box) return;
  const parts = [];
  if (!d.has_content) {
    parts.push('<div class="meta-banner">这篇只采集了元数据，没有保存正文。如需正文，可重新采集并勾选「获取正文」。</div>');
  }
  const videos = d.videos || [];
  if (videos.length) {
    parts.push(`<div class="video-strip">` + videos.map((v, i) => {
      const url = /^https?:/i.test(v.url || "") ? v.url : "";
      const cover = v.cover_url
        ? `<img class="video-cover" src="${esc(v.cover_url)}" loading="lazy" alt="">`
        : `<div class="video-cover"></div>`;
      return `<div class="video-item">${cover}<div class="video-main">
        <div><b>视频 ${i + 1}</b>${v.vid ? ` <span class="muted small">vid ${esc(v.vid)}</span>` : ""}</div>
        <div class="video-id">${esc(url || "未提供直接播放链接，可在原文中播放")}</div></div>
        ${url ? `<a class="btn btn-sm" href="${esc(url)}" target="_blank" rel="noopener">打开</a>` : ""}</div>`;
    }).join("") + `</div>`);
  }
  box.innerHTML = parts.join("");
}

const DRAWER_TABS = ["html", "md", "comments", "insight", "similar"];
function showDrawerTab(tabName) {
  if (!DRAWER_TABS.includes(tabName)) tabName = "html";
  $$(".drawer-tabs .tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
  $("#drawer-html").hidden = tabName !== "html";
  $("#drawer-md").hidden = tabName !== "md";
  $("#drawer-comments").hidden = tabName !== "comments";
  $("#drawer-insight").hidden = tabName !== "insight";
  $("#drawer-similar").hidden = tabName !== "similar";
  if ((tabName === "insight" || tabName === "similar") && state.current) loadDrawerInsight(state.current.id);
}

async function loadDrawerInsight(articleId) {
  const insightBox = $("#drawer-insight");
  const similarBox = $("#drawer-similar");
  let data = state.articlesInsightCache[articleId];
  if (!data) {
    insightBox.innerHTML = '<div class="empty">正在分析本篇文章…</div>';
    similarBox.innerHTML = '<div class="empty">正在查找相似文章…</div>';
    try {
      data = await api(`/api/articles/${articleId}/insight`);
      state.articlesInsightCache[articleId] = data;
    } catch (e) {
      insightBox.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
      similarBox.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
      return;
    }
  }
  if (!state.current || Number(state.current.id) !== Number(articleId)) return;
  const ins = data.insight || {};
  const m = ins.metrics || {};
  const kpis = [
    ["阅读", fmtNum(m.read_count)],
    ["爆款倍数", m.multiple == null ? "—" : "×" + m.multiple],
    ["爆款分级", m.grade_label || "样本不足"],
    ["分享率", fmtRate(m.share_rate)],
  ];
  const terms = ins.terms || [];
  insightBox.innerHTML = `
    <div class="insight-kpis">${kpis.map(([l, v]) => `<div class="insight-kpi"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("")}</div>
    <div class="muted small">基线：该号 ${fmtNum(m.baseline_count || 0)} 篇可比文章阅读中位数 ${fmtNum(m.baseline_read || 0)} ${m.confidence === "low" ? "· 低可信度样本" : ""}</div>
    <div class="insight-section-title">规则拆解</div>
    <div class="obs-list">${(ins.observations || []).map((o) => `<div class="obs-item ${/推测/.test(o) ? "spec" : ""}">${esc(o)}</div>`).join("")}</div>
    ${terms.length ? `<div class="insight-section-title">标题关键词</div><div class="chips">${terms.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
    ${(ins.comment_topics || []).length ? `<div class="insight-section-title">评论区高频词</div><div class="chips">${ins.comment_topics.map((t) => `<span class="chip">${esc(t.term)} <b>${t.count}</b></span>`).join("")}</div>` : ""}
    <div class="insight-section-title">可延伸的原创方向</div>
    <ul class="angle-list">${(ins.angles || []).map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
    <div class="insight-disclaimer">${esc(data.disclaimer || "规则拆解属于相关性推测，不代表因果结论。")}</div>`;
  const similar = data.similar || [];
  similarBox.innerHTML = similar.length
    ? similar.map((s) => `<div class="similar-item" data-preview="${s.id}">
        <div class="similar-title">${esc(s.title || "（无标题）")}</div>
        <div class="similar-meta"><span>${esc(s.account_name || "")}</span><span>阅读 ${fmtNum(s.read_count)}</span><span>${gradeBadge(s)}</span><span class="muted">共享词：${esc((s.shared_terms || []).join("、"))}</span></div>
      </div>`).join("")
    : '<div class="empty">没有找到共享标题关键词的其他文章。可以先采集更多同领域文章。</div>';
}

async function openDrawer(id) {
  try {
    const d = await api("/api/articles/" + id);
    state.current = d;
    delete state.articlesInsightCache[id];
    $("#drawer-account").textContent = d.account_name || "";
    $("#drawer-title").textContent = d.title || "（无标题）";
    const meta = [
      d.author ? "作者 " + d.author : "", d.publish_time || "时间未知",
      d.fetched_time ? `抓取 ${d.fetched_time}` : "",
      `阅读 ${fmtNum(d.read_count)}`, `赞 ${fmtNum(d.like_count)}`, `推荐 ${fmtNum(d.wow_count)}`, `分享 ${fmtNum(d.share_count)}`,
      `收藏 ${fmtNum(d.fav_count)}`, `评论数 ${fmtNum(d.comment_count)}`,
      d.metrics_updated_time ? `指标更新 ${d.metrics_updated_time}` : "",
      d.has_content ? `正文 ${fmtNum(d.char_count)} 字` : "仅元数据",
      d.image_count ? `本地图片 ${d.image_count}` : "", d.video_count ? `视频 ${d.video_count}` : "",
    ].filter(Boolean).join(" · ");
    $("#drawer-meta").textContent = meta;
    renderDrawerExtra(d);
    $("#drawer-html").innerHTML = d.preview_html || '<div class="empty">暂无正文（可能未勾选「获取正文」）</div>';
    $("#drawer-md").textContent = d.content_md || d.content_text || "";
    renderDrawerComments(d);
    $("#drawer-insight").innerHTML = '<div class="empty">点击「数据分析」标签查看本地规则拆解</div>';
    $("#drawer-similar").innerHTML = '<div class="empty">点击「相似文章」标签查看标题相似的文章</div>';
    $("#drawer-origin").href = d.url || "#";
    const activeTab = document.querySelector(".drawer-tabs .tab.active");
    const tabName = activeTab ? activeTab.dataset.tab : "html";
    showDrawerTab(tabName);
    $("#drawer-refresh-result").innerHTML = "";
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
    $("#drawer-mask").classList.add("show");
  } catch (e) { toast(e.message, true); }
}

function renderDrawerComments(d) {
  const box = $("#drawer-comments");
  const list = d.comments || [];
  $("#drawer-comments-tab").textContent = list.length ? `评论 (${list.length})` : "评论";
  if (!list.length) {
    box.innerHTML = `<div class="empty">还没有抓取到评论。<br>点击底部「刷新互动数据」（需先配置微信会话），或在电脑版微信里打开这篇文章让抓包助手捕获。</div>`;
    return;
  }
  const shownTotal = Number(d.comment_count || 0);
  const partial = shownTotal > list.length ? "（接口只返回精选留言）" : "";
  const summary = `<div class="comments-summary">共 ${fmtNum(shownTotal)} 条留言 · 已抓取 ${list.length} 条${partial}${d.comments_updated_at ? " · 更新于 " + esc(fmtDateTime(d.comments_updated_at)) : ""}</div>`;
  box.innerHTML = summary + list.map((c) => `
    <div class="comment-item">
      <div class="comment-head">
        <span class="comment-nick">${esc(c.nick_name || "匿名读者")}</span>
        ${c.is_top ? '<span class="tag tag-orig">置顶</span>' : ""}
        <span class="comment-like">赞 ${fmtNum(c.like_num)}</span>
      </div>
      <div class="comment-text">${esc(c.content || "")}</div>
      <div class="comment-time">${esc(fmtDateTime(c.create_time))}</div>
      ${(c.replies && c.replies.length) ? `<div class="comment-replies">${c.replies.map((r) => `
        <div class="comment-reply"><b>${esc(r.nick_name || "")}</b>：${esc(r.content || "")}<span class="comment-time"> · ${esc(fmtDateTime(r.create_time))}</span></div>`).join("")}</div>` : ""}
    </div>`).join("");
}

function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#drawer-mask").classList.remove("show");
  state.current = null;
}

/* ============================================================
 * Tasks: progress, dock, history
 * ============================================================ */
function taskActive(t) {
  return !!t && (t.status === "running" || t.status === "queued");
}
function stageLabel(t) {
  const map = {
    queued: "等待开始", start: "准备中", list: "读取历史文章列表", articles: "逐篇抓取文章",
    album: "解析合集", collect: "采集链接", refresh: "刷新互动数据", done: "完成", cancelled: "已取消", error: "出错",
  };
  return map[t.stage] || t.stage || "处理中";
}
function progressText(t) {
  const parts = [];
  const done = t.done || 0, total = t.total || 0;
  if (total) parts.push(`进度 ${done} / ${total}`);
  else if (done) parts.push(`已处理 ${done}`);
  parts.push(`成功 ${t.ok || 0}`);
  if (t.failed) parts.push(`失败 ${t.failed}`);
  parts.push(`用时 ${fmtElapsed(t.elapsed)}`);
  if (t.current) parts.push(`当前：${t.current}`);
  if (t.message && taskActive(t)) parts.push(t.message);
  return parts.join(" · ");
}
function renderTaskProgress(prefix, t) {
  const box = document.getElementById(prefix + "-progress");
  if (!box || !t) return;
  box.hidden = false;
  const active = taskActive(t);
  const stage = document.getElementById(prefix + "-p-stage");
  const pct = document.getElementById(prefix + "-p-pct");
  const bar = document.getElementById(prefix + "-p-bar");
  const meta = document.getElementById(prefix + "-p-meta");
  const cancel = document.getElementById(prefix + "-p-cancel");
  if (stage) stage.textContent = stageLabel(t);
  if (pct) pct.textContent = t.percent != null ? t.percent + "%" : (active ? "处理中" : "");
  if (bar) {
    bar.classList.remove("indeterminate", "done", "error", "cancelled");
    if (active && t.percent == null) bar.classList.add("indeterminate");
    if (t.status === "done") bar.classList.add("done");
    if (t.status === "error") bar.classList.add("error");
    if (t.status === "cancelled") bar.classList.add("cancelled");
    bar.style.width = (active && t.percent == null ? 32 : (t.percent != null ? t.percent : 100)) + "%";
  }
  if (meta) {
    let text = progressText(t);
    if (t.status === "error" && t.error) text += ` · ${t.error}`;
    meta.textContent = text;
  }
  if (cancel) {
    cancel.hidden = !active;
    cancel.dataset.taskCancel = active ? t.id : "";
  }
}

const watchers = new Set();
function watchTask(taskId, handlers = {}) {
  if (!taskId || watchers.has(taskId)) return;
  watchers.add(taskId);
  const tick = async () => {
    let t;
    try {
      t = await api("/api/tasks/" + taskId);
    } catch (e) {
      watchers.delete(taskId);
      if (handlers.onFinish) handlers.onFinish({ id: taskId, status: "error", error: e.message, result: null });
      return;
    }
    if (handlers.onProgress) { try { handlers.onProgress(t); } catch (e) { /* ignore */ } }
    if (taskActive(t)) {
      setTimeout(tick, 700);
    } else {
      watchers.delete(taskId);
      if (handlers.onFinish) handlers.onFinish(t);
      pollTasks();
    }
  };
  tick();
}

function renderTaskDock(items) {
  const active = (items || []).filter(taskActive);
  const dock = $("#task-dock");
  const chip = $("#top-task-chip");
  if (!active.length) {
    dock.hidden = true;
    chip.hidden = true;
    return;
  }
  const t = active[0];
  dock.hidden = false;
  chip.hidden = false;
  const pctText = t.percent != null ? t.percent + "%" : "进行中";
  $("#top-task-text").textContent = active.length > 1 ? `任务进行中 ${pctText}（${active.length}）` : `任务进行中 ${pctText}`;
  $("#dock-title").textContent = t.title + (active.length > 1 ? `（共 ${active.length} 个任务）` : "");
  $("#dock-pct").textContent = t.percent != null ? t.percent + "%" : "…";
  const bar = $("#dock-bar");
  bar.classList.remove("indeterminate", "error", "cancelled", "done");
  if (t.percent == null) bar.classList.add("indeterminate");
  bar.style.width = (t.percent != null ? t.percent : 32) + "%";
  $("#dock-stage").textContent = `${stageLabel(t)}${t.total ? ` · ${t.done || 0}/${t.total}` : ""}${t.current ? " · " + t.current : (t.message ? " · " + t.message : "")}`;
}

function renderTaskList(items) {
  const box = $("#task-list-full");
  if (!box) return;
  if (!items || !items.length) {
    box.innerHTML = '<div class="empty">暂无任务。在「链接采集」或「公众号历史文章」开始任务后，这里会显示总进度与结果。</div>';
    return;
  }
  box.innerHTML = items.map((t) => {
    const active = taskActive(t);
    const border = t.status === "error" ? "error" : "";
    const p = t.percent != null ? t.percent : (active ? 35 : 100);
    return `<div class="task-row">
      <div class="task-row-main">
        <div class="task-row-title">${esc(t.title)} <span class="task-status ${esc(t.status)}">${esc(STATUS_LABELS[t.status] || t.status)}</span></div>
        <div class="progress-track sm"><div class="progress-fill ${active && t.percent == null ? "indeterminate" : esc(border)}" style="width:${p}%"></div></div>
        <div class="task-row-meta">${esc(stageLabel(t))} · ${esc(progressText(t))}${t.error ? ` · 错误：${esc(t.error)}` : ""}</div>
        ${t.current ? `<div class="task-row-current">当前：${esc(t.current)}</div>` : ""}
      </div>
      <div class="task-row-actions">${active ? `<button class="btn btn-sm btn-danger" data-task-cancel="${t.id}">取消</button>` : ""}</div>
    </div>`;
  }).join("");
}

async function pollTasks() {
  if (state._pollingTasks) return;
  state._pollingTasks = true;
  try {
    const data = await api("/api/tasks?limit=20");
    const items = data.items || [];
    state.lastTasks = items;
    renderTaskDock(items);
    if (state.view === "collect") renderTaskList(items);
    for (const id of Array.from(state.runningTasks)) {
      const t = items.find((x) => x.id === id);
      if (!t || !taskActive(t)) {
        state.runningTasks.delete(id);
        onTaskFinished(t);
      }
    }
    items.forEach((t) => { if (taskActive(t)) state.runningTasks.add(t.id); });
  } catch (e) { /* ignore polling errors */ }
  finally { state._pollingTasks = false; }
}

function onTaskFinished(t) {
  if (state.view === "articles") { loadAccounts(); loadArticles(); }
  if (state.view === "accounts") loadAccountsPage();
  if (state.view === "dashboard") loadDashboard();
  if (state.view === "analytics") { loadAccounts(); loadAnalyticsTab(); }
  if (t && t.kind === "metrics") loadCaptureQuiet();
}

/* ============================================================
 * Collect centre
 * ============================================================ */
function renderCollectResults(results) {
  const box = $("#collect-results");
  if (!results.length) { box.innerHTML = '<div class="empty">没有结果</div>'; return; }
  box.innerHTML = results.map((r) => {
    if (r.article) {
      const a = r.article;
      const bits = [];
      if (a.account_name) bits.push(a.account_name);
      if (a.publish_time) bits.push(a.publish_time);
      if (a.content_fetched === false) bits.push("仅元数据");
      else if (a.downloaded_images) bits.push(`图片 ${a.downloaded_images}/${a.image_total}`);
      if (a.video_count) bits.push(`视频 ${a.video_count}`);
      return `<div class="result-item"><span class="result-dot"></span><div>
        <div class="result-title">${esc(a.title || "（无标题）")}</div>
        <div class="result-sub">${esc(bits.join(" · "))} · <a class="link" data-preview="${a.id}">预览</a></div>
      </div></div>`;
    }
    if (r.album) {
      return `<div class="result-item album"><span class="result-dot"></span><div>
        <div class="result-title">${esc(r.title || "合集")}</div><div class="result-sub">${esc(r.url)}</div></div></div>`;
    }
    return `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">${r.code === "cancelled" ? "已取消" : "采集失败"}</div><div class="result-sub">${esc(r.url)}<br>${esc(r.error || "未知错误")}</div></div></div>`;
  }).join("");
}

async function startCollect() {
  const raw = $("#collect-urls").value.trim();
  if (!raw) { toast("请先粘贴至少一个链接", true); return; }
  const btn = $("#btn-collect");
  if (btn.disabled) return;
  setLoading(btn, true, "任务进行中…");
  $("#collect-summary").textContent = "";
  $("#collect-results").innerHTML = '<div class="empty">任务已创建，正在抓取…</div>';
  try {
    const res = await api("/api/collect", {
      method: "POST",
      body: {
        urls: raw,
        cookie: $("#collect-cookie").value.trim() || null,
        fetch_content: $("#collect-content").checked,
        download_images: $("#collect-images").checked,
        fetch_videos: $("#collect-videos").checked,
        expand_albums: $("#collect-albums").checked,
        max_articles: Number($("#collect-max").value) || 100,
      },
    });
    renderTaskProgress("collect", res.task);
    pollTasks();
    watchTask(res.task_id, {
      onProgress: (t) => renderTaskProgress("collect", t),
      onFinish: (t) => finishCollect(t, btn),
    });
  } catch (e) {
    setLoading(btn, false);
    $("#collect-results").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div><div class="result-title">采集失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true);
  }
}

function finishCollect(t, btn) {
  setLoading(btn, false);
  renderTaskProgress("collect", t);
  if (t.status === "error" || !t.result) {
    $("#collect-results").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div><div class="result-title">采集失败</div><div class="result-sub">${esc(t.error || "未知错误")}</div></div></div>`;
    toast(t.error || "采集失败", true, 6000);
    pollTasks();
    return;
  }
  const res = t.result;
  const results = res.results || [];
  const cancelled = t.status === "cancelled" || res.cancelled;
  $("#collect-summary").textContent = `成功 ${res.ok} 篇 · 失败 ${res.failed} 项 · 合集 ${res.albums || 0}${cancelled ? " · 已取消" : ""}`;
  renderCollectResults(results);
  if (cancelled) toast(`任务已取消，已完成 ${res.ok} 篇`, false, 3600);
  else if (res.ok) toast(`采集完成：成功 ${res.ok} 篇${res.failed ? `，失败 ${res.failed} 项` : ""}`);
  else toast("没有成功采集的文章，请查看失败原因", true, 5000);
  loadAccounts();
  pollTasks();
}

async function resolveFirstAlbum() {
  const raw = $("#collect-urls").value.trim();
  const first = (raw.match(/https?:\/\/[^\s]+/) || [])[0];
  if (!first) { toast("请先粘贴合集链接", true); return; }
  const btn = $("#btn-resolve");
  setLoading(btn, true, "解析中…");
  try {
    const res = await api("/api/collect/resolve", { method: "POST", body: { url: first, cookie: $("#collect-cookie").value.trim() || null } });
    $("#collect-urls").value = res.urls.join("\n");
    $("#collect-results").innerHTML = `<div class="result-item album"><span class="result-dot"></span><div><div class="result-title">解析到 ${res.count} 篇文章${res.truncated ? "（已截断显示）" : ""}</div><div class="result-sub">已填入左侧输入框，点击「开始采集」继续。</div></div></div>`;
    toast(`解析到 ${res.count} 篇文章`);
  } catch (e) { toast(e.message, true); }
  finally { setLoading(btn, false); }
}

/* ---------------- Account history ---------------- */
function historyPayload() {
  const source = $("#hist-source").value.trim();
  if (!source) { toast("请填写公众号 __biz 或该号任意一篇文章链接", true); return null; }
  const since = $("#hist-since").value;
  const until = $("#hist-until").value;
  if (since && until && since > until) { toast("起始日期不能晚于结束日期", true); return null; }
  return {
    source,
    since_date: since,
    until_date: until,
    max_pages: Number($("#hist-pages").value) || 20,
    max_articles: Number($("#hist-max").value) || 100,
    fetch_content: $("#hist-content").checked,
    download_images: $("#hist-images").checked,
    fetch_videos: $("#hist-videos").checked,
  };
}

function renderHistoryPreview(data) {
  const box = $("#hist-result");
  const items = data.items || [];
  const summary = `找到 ${items.length} 篇（扫描 ${data.scanned || 0} 条 / 翻 ${data.pages || 0} 页${data.truncated ? "，已达到翻页或篇数上限，可能还有更多" : ""}）${data.account_name ? " · " + esc(data.account_name) : ""}`;
  if (!items.length) {
    box.innerHTML = `<div class="empty">该时间段内没有文章。${data.truncated ? "请增大「最多翻页」。" : "可检查日期范围或公众号是否正确。"}</div>`;
    return;
  }
  box.innerHTML = `<div class="comments-summary">${summary}</div>` + items.map((it) => `
    <div class="result-item"><span class="result-dot"></span><div>
      <div class="result-title">${esc(it.title || "（无标题）")}${it.author ? ` <span class="muted small">· ${esc(it.author)}</span>` : ""}</div>
      <div class="result-sub">${esc(it.publish_time || "")}${it.digest ? " · " + esc(it.digest.slice(0, 60)) : ""} · <a class="link" href="${esc(it.url)}" target="_blank" rel="noopener">原文 ↗</a></div>
    </div></div>`).join("");
}

async function previewHistory() {
  const payload = historyPayload();
  if (!payload) return;
  const btn = $("#btn-hist-preview");
  setLoading(btn, true, "读取中…");
  $("#hist-hint").textContent = "正在翻页读取公众号历史文章列表…";
  $("#hist-result").innerHTML = '<div class="empty">正在读取列表，请稍候…</div>';
  try {
    const data = await api("/api/history/preview", { method: "POST", body: payload });
    renderHistoryPreview(data);
    toast(`找到 ${data.count} 篇文章`);
  } catch (e) {
    $("#hist-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">读取失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true, 5000);
  } finally {
    setLoading(btn, false);
    $("#hist-hint").textContent = "";
  }
}

async function collectHistory() {
  const payload = historyPayload();
  if (!payload) return;
  const btn = $("#btn-hist-collect");
  if (btn.disabled) return;
  setLoading(btn, true, "任务进行中…");
  $("#hist-result").innerHTML = '<div class="empty">任务已创建，正在读取列表并逐篇抓取…</div>';
  try {
    const res = await api("/api/history/collect", { method: "POST", body: payload });
    renderTaskProgress("hist", res.task);
    pollTasks();
    watchTask(res.task_id, {
      onProgress: (t) => renderTaskProgress("hist", t),
      onFinish: (t) => finishHistory(t, btn),
    });
  } catch (e) {
    setLoading(btn, false);
    $("#hist-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">抓取失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true, 5500);
  }
}

function finishHistory(t, btn) {
  setLoading(btn, false);
  renderTaskProgress("hist", t);
  if (t.status === "error" || !t.result) {
    $("#hist-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">抓取失败</div><div class="result-sub">${esc(t.error || "未知错误")}</div></div></div>`;
    toast(t.error || "历史文章抓取失败", true, 6000);
    pollTasks();
    return;
  }
  const res = t.result;
  const rows = (res.results || []).map((r) => {
    if (r.ok) {
      const a = r.article || {};
      const bits = [];
      if (r.publish_time || a.publish_time) bits.push(r.publish_time || a.publish_time);
      if (a.account_name) bits.push(a.account_name);
      if (a.content_fetched === false) bits.push("仅元数据");
      else if (a.downloaded_images != null) bits.push(`图片 ${a.downloaded_images}/${a.image_total}`);
      if (a.video_count) bits.push(`视频 ${a.video_count}`);
      return `<div class="result-item"><span class="result-dot"></span><div>
        <div class="result-title">${esc(r.title || a.title || "（无标题）")}</div>
        <div class="result-sub">${esc(bits.join(" · "))} · <a class="link" data-preview="${a.id}">预览</a></div>
      </div></div>`;
    }
    return `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">${esc(r.title || r.url || "采集失败")}${r.code === "cancelled" ? "（已取消）" : ""}</div><div class="result-sub">${esc(r.error || "未知错误")}</div></div></div>`;
  }).join("");
  const cancelled = t.status === "cancelled" || res.cancelled;
  const head = `<div class="comments-summary">共找到 ${res.listed} 篇，本次处理 ${res.total} 篇：成功 ${res.ok} · 失败 ${res.failed}${res.truncated ? " · 已达到翻页/篇数上限，可能还有更多" : ""}${cancelled ? " · 已取消" : ""}</div>`;
  $("#hist-result").innerHTML = head + (rows || '<div class="empty">该时间段内没有文章</div>');
  if (cancelled) toast(`已取消，已完成 ${res.ok} 篇`, false, 3600);
  else toast(`历史文章抓取完成：成功 ${res.ok} / ${res.total} 篇`, res.ok === 0, 4200);
  loadCaptureQuiet();
  loadAccounts();
  pollTasks();
}

/* ============================================================
 * Official API
 * ============================================================ */
function officialPayload() {
  return {
    appid: $("#off-appid").value.trim(),
    secret: $("#off-secret").value.trim(),
    account_name: $("#off-account").value.trim() || "我的公众号",
    download_images: $("#off-images").checked,
  };
}

async function officialSync() {
  const p = officialPayload();
  if (!p.appid || !p.secret) { toast("请填写 AppID 和 AppSecret", true); return; }
  p.max_articles = Number($("#off-max").value) || 500;
  const btn = $("#btn-off-sync");
  setLoading(btn, true, "同步中…");
  $("#off-result").innerHTML = '<div class="empty">正在调用官方接口，文章较多时耗时较长…</div>';
  try {
    const res = await api("/api/official/sync", { method: "POST", body: p });
    $("#off-result").innerHTML = `<div class="result-item album"><span class="result-dot"></span><div>
      <div class="result-title">同步完成：${esc(res.account)}</div>
      <div class="result-sub">接口报告共 ${res.total_count} 篇，本次写入/更新 ${res.synced} 篇${res.errors && res.errors.length ? "；部分图片下载失败：" + esc(res.errors.join(" | ")) : ""}</div></div></div>`;
    toast(`同步完成，共 ${res.synced} 篇`);
    loadAccounts();
  } catch (e) {
    $("#off-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div><div class="result-title">同步失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true);
  } finally { setLoading(btn, false); }
}

async function officialStats() {
  const p = officialPayload();
  if (!p.appid || !p.secret) { toast("请填写 AppID 和 AppSecret", true); return; }
  p.days = Number($("#off-days").value) || 7;
  const btn = $("#btn-off-stats");
  setLoading(btn, true, "同步中…");
  try {
    const res = await api("/api/official/stats", { method: "POST", body: p });
    $("#off-result").innerHTML = `<div class="result-item album"><span class="result-dot"></span><div>
      <div class="result-title">互动数据同步完成（${esc(res.range.begin_date)} ~ ${esc(res.range.end_date)}）</div>
      <div class="result-sub">接口返回 ${res.reported_articles} 篇 · 识别到指标 ${res.matched} 篇 · 回填本地 ${res.updated} 篇。若为 0，可能是该时段无数据、文章不是通过本工具同步，或接口权限不足。</div></div></div>`;
    toast(`互动数据回填 ${res.updated} 篇`);
  } catch (e) {
    $("#off-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div><div class="result-title">同步失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true);
  } finally { setLoading(btn, false); }
}

/* ============================================================
 * Metrics & capture
 * ============================================================ */
function renderCaptureSession(s) {
  const cov = s.coverage || {};
  const params = s.params || {};
  const statusPill = s.usable
    ? '<span class="pill pill-ok">会话可用</span>'
    : (s.has_session ? '<span class="pill pill-warn">会话不完整</span>' : '<span class="pill pill-off">未捕获会话</span>');
  const note = s.usable
    ? "会话可用。已记录 token 的文章可直接刷新；微信的 appmsg_token 按文章发放，没在微信里打开过的文章会提示缺少 token。建议 15 分钟内使用。"
    : "在下方用「本地抓包捕获」或「粘贴 cURL」提供一份你本人微信会话。";
  const paramRows = Object.keys(params).length
    ? Object.keys(params).map((k) => `<div class="kv-item"><span>${esc(k)}</span><code>${esc(params[k])}</code></div>`).join("")
    : '<span class="muted small">尚无参数</span>';
  const paramCount = Object.keys(params).length;
  const missing = (s.missing || []).length
    ? `<div class="kv"><span>缺少项</span><span class="warn-text">${esc(s.missing.join("、"))}</span></div>` : "";
  $("#cap-session").innerHTML = `
    <div class="session-status">${statusPill}
      <span class="muted small">${esc(note)}</span>
    </div>
    <div class="kv"><span>捕获来源</span><span>${esc(s.source === "proxy" ? "本地抓包助手（mitmproxy）" : s.source === "curl" ? "粘贴 cURL / 原始请求" : s.source || "—")}</span></div>
    <div class="kv"><span>捕获时间</span><span>${esc(s.updated_time || "—")}${s.age_seconds != null ? `（${Math.round(s.age_seconds / 60)} 分钟前）` : ""}</span></div>
    <div class="kv"><span>当前 key 对应公众号</span><span>${esc(s.key_account || s.key_biz || "—")}${s.key_biz ? "（微信 4.x 的 key 按公众号发放）" : ""}</span></div>
    ${(s.cached_keys || []).length ? `<div class="kv"><span>已记住 key 的公众号</span><span>${(s.cached_keys || []).map((k) => esc(k.account || k.biz) + (k.is_current ? "（当前）" : "")).join("、")}（打开过文章的号都会记住，切到别的号后仍可抓它们的历史文章）</span></div>` : ""}
    <div class="kv"><span>Cookie 项</span><span>${esc((s.cookie_names || []).join("、") || "—")}</span></div>
    <div class="kv"><span>必要参数</span><span>${paramCount} 项（默认隐藏，仅显示脱敏值）</span></div>
    <details class="advanced session-sensitive"><summary>查看已脱敏的会话参数</summary><div class="kv-chips" style="margin-top:8px">${paramRows}</div></details>
    ${missing}
    <div class="kv"><span>已绑定 token</span><span>${Number(s.token_count || 0)} 篇文章（在电脑版微信里打开过的文章；只有它们能刷新互动数据）</span></div>
    <div class="kv"><span>数据覆盖</span><span>已回填指标 ${cov.with_metrics || 0} / ${cov.articles || 0} 篇 · 含评论 ${cov.with_comments || 0} 篇 · 留言计数（微信接口）${fmtNum(cov.comment_count_sum || 0)} 条 · 已抓取评论正文 ${cov.comments || 0} 条 · 指标快照 ${cov.snapshots || 0} 条</span></div>`;
}

async function loadCapture() {
  try {
    const data = await api("/api/capture/status");
    state.capture = data;
    renderCaptureSession(data.session || {});
    const p = data.proxy || {};
    if (p.start_command) $("#cap-start-cmd").textContent = p.start_command;
    if ($("#cap-proxy-cmd")) {
      $("#cap-proxy-cmd").textContent = p.proxy_on_cmd ||
        `networksetup -setwebproxy "Wi-Fi" ${p.proxy_host || "127.0.0.1"} ${p.port || 8899}\n` +
        `networksetup -setsecurewebproxy "Wi-Fi" ${p.proxy_host || "127.0.0.1"} ${p.port || 8899}`;
    }
    if ($("#cap-proxy-off-cmd")) {
      $("#cap-proxy-off-cmd").textContent = p.proxy_off_cmd ||
        'networksetup -setwebproxystate "Wi-Fi" off\nnetworksetup -setsecurewebproxystate "Wi-Fi" off';
    }
  } catch (e) {
    $("#cap-session").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
  loadRemoteConfig();
}

function renderRemoteConfig(cfg) {
  state.remote = cfg || {};
  const urlEl = $("#remote-url");
  const tokEl = $("#remote-token");
  const hint = $("#remote-hint");
  if (!urlEl || !tokEl || !hint) return;
  urlEl.value = state.remote.url || "";
  tokEl.value = "";
  tokEl.placeholder = state.remote.token_set
    ? `已保存（${state.remote.token_masked}），留空不修改`
    : "与服务端 WX_SYNC_TOKEN 一致";
  hint.textContent = state.remote.enabled
    ? "已启用：抓包助手抓到新会话会自动推送到远程"
    : "未启用（保存地址和口令后生效）";
}

async function loadRemoteConfig() {
  try {
    const cfg = await api("/api/remote/config");
    renderRemoteConfig(cfg);
  } catch (e) { /* ignore */ }
}

async function saveRemoteConfig() {
  const url = $("#remote-url").value.trim();
  const token = $("#remote-token").value.trim();
  if (url && !/^https?:\/\//i.test(url)) { toast("远程地址需以 http:// 或 https:// 开头", true); return; }
  if (url && !token && !(state.remote && state.remote.token_set)) {
    toast("请填写同步口令（与服务端环境变量 WX_SYNC_TOKEN 一致）", true);
    return;
  }
  try {
    const cfg = await api("/api/remote/config", { method: "POST", body: { url, token } });
    renderRemoteConfig(cfg);
    toast(cfg.enabled ? "远程同步配置已保存" : "已保存（地址为空，未启用远程同步）");
  } catch (e) { toast(e.message, true); }
}

async function pushRemoteNow() {
  const btn = $("#btn-remote-sync");
  setLoading(btn, true, "推送中…");
  try {
    const res = await api("/api/remote/sync", { method: "POST" });
    toast(res.detail || (res.ok ? "已推送" : "推送失败"), !res.ok);
  } catch (e) { toast(e.message, true); } finally { setLoading(btn, false); }
}

async function clearRemoteConfig() {
  if (!confirm("确定清除远程同步配置吗？清除后抓包助手不再把会话推送到远程研究台。")) return;
  try {
    const cfg = await api("/api/remote/config", { method: "POST", body: { clear: true } });
    renderRemoteConfig(cfg);
    $("#remote-url").value = "";
    toast("已清除远程同步配置");
  } catch (e) { toast(e.message, true); }
}

async function loadCaptureQuiet() {
  if (state._captureLoading) return;
  state._captureLoading = true;
  try {
    const data = await api("/api/capture/status");
    const prevCov = ((state.capture || {}).session || {}).coverage || {};
    const prevCount = prevCov.articles;
    state.capture = data;
    if ($("#cap-session")) renderCaptureSession(data.session || {});
    const cov = ((data.session || {}).coverage) || {};
    const cur = Number(cov.articles || 0);
    if (prevCount != null && cur > Number(prevCount)) {
      toast(`抓包新入库 ${cur - Number(prevCount)} 篇文章，已刷新列表`, false, 3600);
      if (state.view === "articles") { loadAccounts(); loadArticles(); }
      else if (state.view === "dashboard") loadDashboard();
      else if (state.view === "accounts") loadAccountsPage();
    }
  } catch (e) { /* ignore */ } finally { state._captureLoading = false; }
}

async function importCurl() {
  const text = $("#cap-curl").value.trim();
  if (!text) { toast("请先粘贴 cURL 或原始请求内容", true); return; }
  const btn = $("#btn-cap-import");
  setLoading(btn, true, "解析中…");
  try {
    const res = await api("/api/capture/import", { method: "POST", body: { curl: text } });
    renderCaptureSession(res.session || {});
    const c = res.captured || {};
    const seed = c.seed && c.seed.mid
      ? `；文章标识 ${esc(c.seed.biz || "—")} / ${esc(c.seed.mid)} / idx ${esc(c.seed.idx || "1")}`
      : "";
    $("#cap-import-result").innerHTML = `<div class="result-item album"><span class="result-dot"></span><div>
      <div class="result-title">会话已导入（${esc(res.path || "")}）</div>
      <div class="result-sub">Cookie：${esc((c.cookies || []).join("、") || "无")}；参数：${esc((c.params || []).join("、") || "无")}${seed}。现在可以到下方刷新互动数据。</div></div></div>`;
    $("#cap-curl").value = "";
    toast("会话已导入");
  } catch (e) {
    $("#cap-import-result").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">导入失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    toast(e.message, true);
  } finally { setLoading(btn, false); }
}

async function clearSession() {
  if (!confirm("确定清除本机保存的微信会话吗？清除后需重新抓包或导入 cURL 才能刷新互动数据。")) return;
  try {
    const res = await api("/api/capture/clear", { method: "POST" });
    renderCaptureSession(res.session || {});
    $("#cap-import-result").innerHTML = "";
    toast("已清除本地微信会话");
  } catch (e) { toast(e.message, true); }
}

function renderMetricResults(res) {
  const box = $("#metric-results");
  if (!box) return;
  const results = (res && res.results) || [];
  if (!results.length) { box.innerHTML = '<div class="empty">没有结果</div>'; return; }
  box.innerHTML = results.map((r) => {
    if (r.ok) {
      const m = r.metrics || {};
      const extras = [];
      if (r.saved_comments != null) extras.push(`抓到评论 ${r.saved_comments} 条`);
      if (r.comment_count) extras.push(`留言总数 ${r.comment_count}`);
      if (r.comment_error) extras.push(`评论失败：${r.comment_error}`);
      if (r.warning) extras.push(r.warning);
      if (r.source && r.source !== "getappmsgext") extras.push(`来源 ${r.source}`);
      return `<div class="result-item"><span class="result-dot"></span><div>
        <div class="result-title">${esc(r.title || "文章 #" + r.article_id)}</div>
        <div class="result-sub">阅读 ${fmtNum(m.read_count)} · 赞 ${fmtNum(m.like_count)} · 推荐 ${fmtNum(m.wow_count)} · 评论 ${fmtNum(m.comment_count)}${extras.length ? " · " + esc(extras.join(" · ")) : ""}</div>
      </div></div>`;
    }
    return `<div class="result-item error"><span class="result-dot"></span><div>
      <div class="result-title">文章 #${esc(r.article_id)} ${r.code === "cancelled" ? "已取消" : "刷新失败"}${r.code && r.code !== "cancelled" ? `（${esc(r.code)}）` : ""}</div>
      <div class="result-sub">${esc(r.error || "未知错误")}</div></div></div>`;
  }).join("");
}

function renderDrawerRefreshResult(res) {
  const box = $("#drawer-refresh-result");
  if (!box || !res) return;
  const results = (res.results || []).filter((r) => state.current && Number(r.article_id) === Number(state.current.id));
  const r = results[0] || (res.results || [])[0];
  if (!r) { box.innerHTML = ""; return; }
  if (r.ok) {
    const m = r.metrics || {};
    const extra = [];
    if (r.saved_comments != null) extra.push(`抓到评论 ${r.saved_comments} 条`);
    if (r.comment_count) extra.push(`留言总数 ${r.comment_count}`);
    if (r.comment_error) extra.push(`评论失败：${r.comment_error}`);
    if (r.warning) extra.push(r.warning);
    box.innerHTML = `<div class="drawer-refresh-ok">已更新：阅读 ${fmtNum(m.read_count)} · 赞 ${fmtNum(m.like_count)} · 推荐 ${fmtNum(m.wow_count)} · 评论 ${fmtNum(r.comment_count != null ? r.comment_count : m.comment_count)}${extra.length ? " · " + esc(extra.join(" · ")) : ""}</div>`;
  } else {
    box.innerHTML = `<div class="drawer-refresh-err">${r.code === "cancelled" ? "已取消" : "刷新失败"}${r.code && r.code !== "cancelled" ? `（${esc(r.code)}）` : ""}：${esc(r.error || "未知错误")}</div>`;
  }
}

async function refreshMetrics(payload, btn) {
  if (!payload.ids && !payload.all) { toast("请先选择文章", true); return; }
  if (payload.ids && !payload.ids.length) { toast("请先选择文章", true); return; }
  if (btn && btn.disabled) return;
  setLoading(btn, true, "刷新中…");
  const drawerOpen = !!document.querySelector("#drawer.open") && state.current;
  const drawerBox = $("#drawer-refresh-result");
  if (drawerBox) drawerBox.innerHTML = "";
  if (drawerOpen && drawerBox) drawerBox.innerHTML = '<div class="drawer-refresh-ok">正在刷新互动数据…</div>';
  if ($("#metric-results") && state.view === "metrics") $("#metric-results").innerHTML = '<div class="empty">正在逐篇刷新互动数据，进度见上方进度条…</div>';
  try {
    const res = await api("/api/metrics/refresh", { method: "POST", body: { ...payload, async_mode: true } });
    renderTaskProgress("metrics", res.task);
    pollTasks();
    watchTask(res.task_id, {
      onProgress: (t) => {
        renderTaskProgress("metrics", t);
        if (drawerOpen && drawerBox) drawerBox.innerHTML = `<div class="drawer-refresh-ok">正在刷新 ${t.done || 0}${t.total ? " / " + t.total : ""} 篇…</div>`;
      },
      onFinish: (t) => finishMetrics(t, btn),
    });
  } catch (e) {
    setLoading(btn, false);
    if ($("#metric-results")) {
      $("#metric-results").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
        <div class="result-title">刷新失败</div><div class="result-sub">${esc(e.message)}</div></div></div>`;
    }
    if (drawerBox) drawerBox.innerHTML = `<div class="drawer-refresh-err">刷新失败：${esc(e.message)}</div>`;
    toast(e.message, true, 5000);
  }
}

function finishMetrics(t, btn) {
  setLoading(btn, false);
  renderTaskProgress("metrics", t);
  const res = t.result;
  if (t.status === "error" || !res) {
    if ($("#metric-results")) {
      $("#metric-results").innerHTML = `<div class="result-item error"><span class="result-dot"></span><div>
        <div class="result-title">刷新失败</div><div class="result-sub">${esc(t.error || "未知错误")}</div></div></div>`;
    }
    if (state.current) $("#drawer-refresh-result").innerHTML = `<div class="drawer-refresh-err">刷新失败：${esc(t.error || "未知错误")}</div>`;
    toast(t.error || "刷新失败", true, 6000);
    pollTasks();
    return;
  }
  renderMetricResults(res);
  renderDrawerRefreshResult(res);
  const failed = (res.results || []).filter((r) => !r.ok);
  if (t.status === "cancelled") {
    toast(`任务已取消，已完成 ${res.ok} 篇`, false, 3600);
  } else if (res.ok === 0) {
    const first = failed[0];
    toast(`刷新失败：${first ? (first.error || first.code || "未知错误") : "未知错误"}`, true, 6000);
  } else if (failed.length) {
    const first = failed.find((r) => r.code !== "cancelled");
    toast(`成功 ${res.ok} / ${res.total} 篇；${res.total - res.ok} 篇失败${first ? "：" + (first.error || first.code) : ""}`.slice(0, 160), true, 5500);
  } else {
    toast(`互动数据刷新完成：成功 ${res.ok} / 共 ${res.total} 篇`);
  }
  if (state.view === "articles") loadArticles();
  if (state.view === "accounts") loadAccountsPage();
  if (state.current) openDrawer(state.current.id);
  loadCaptureQuiet();
  pollTasks();
}

function refreshFromMetricsPage() {
  const scope = $("#metrics-scope").value;
  const include_comments = $("#metrics-comments").checked;
  if (scope === "selected") {
    refreshMetrics({ ids: Array.from(state.selected), include_comments }, $("#btn-metrics-refresh"));
  } else {
    const limit = Number($("#metrics-limit").value) || 20;
    refreshMetrics({ all: true, limit, include_comments }, $("#btn-metrics-refresh"));
  }
}

/* ============================================================
 * Analytics
 * ============================================================ */
function anBaseParams() {
  const p = new URLSearchParams();
  const days = Number($("#an-days").value) || 0;
  const account = $("#an-account").value || "";
  state.analytics.days = days;
  state.analytics.account = account;
  if (days) p.set("days", String(days));
  if (account) p.set("account", account);
  return p;
}

async function loadAnalytics() {
  await loadAccounts();
  const sel = $("#an-account");
  if (state.analytics.account && Array.from(sel.options).some((o) => o.value === state.analytics.account)) {
    sel.value = state.analytics.account;
  }
  await loadAnalyticsTab();
}

function showAnalyticsTab(tab) {
  state.analytics.tab = tab;
  $$("#an-tabs .subtab").forEach((b) => b.classList.toggle("active", b.dataset.atan === tab));
  $$(".an-panel").forEach((p) => p.classList.toggle("active", p.id === "an-panel-" + tab));
}

async function loadAnalyticsTab() {
  const tab = state.analytics.tab;
  try {
    if (tab === "hot") await loadHot();
    else if (tab === "quadrant") await loadQuadrant();
    else if (tab === "small") await loadSmall();
    else if (tab === "growth") await loadGrowth();
    else if (tab === "share") await loadShare();
    else if (tab === "topics") { await loadTopics(); loadAiConfig(); }
  } catch (e) { toast(e.message, true); }
}

const GRADE_META = [
  ["super", "超级爆款"], ["big", "大爆款"], ["hot", "爆款"],
  ["potential", "潜力爆款"], ["above", "高于常态"], ["below", "低于常态"], ["na", "样本不足"],
];

async function loadHot() {
  const p = anBaseParams();
  p.set("min_read", String(Number($("#hot-min-read").value) || 0));
  p.set("min_multiple", String(Number($("#hot-min-multiple").value) || 0));
  p.set("sort", $("#hot-sort").value);
  const data = await api("/api/analytics/hot?" + p.toString());
  const s = data.summary || {};
  $("#hot-kpis").innerHTML = kpiRow([
    ["样本文章", fmtNum(s.sample), `可信样本（≥10 篇可比）${fmtNum(s.qualified)} 篇`],
    ["发现爆款", fmtNum(s.hot_count), "爆款倍数 ≥ 3 · 超级爆款 " + fmtNum(s.super_count) + " 篇"],
    ["最高阅读", fmtNum(s.max_read), `平均 ${fmtNum(s.avg_read)} · 中位 ${fmtNum(s.median_read)}`],
    ["高于均值 2 倍", fmtNum(s.over_avg), "篇（综合爆款指数的组成部分）"],
  ]);
  $("#hot-criteria").textContent = s.criteria || "";
  const gc = s.grade_counts || {};
  $("#hot-grades").innerHTML = GRADE_META.map(([key, label]) =>
    `<div class="grade-cell"><span class="grade-badge ${key}">${esc(label)}</span><b>${fmtNum(gc[label] || 0)}</b><span>篇</span></div>`).join("");
  const tc = s.type_counts || {};
  const typeKeys = Object.keys(tc);
  $("#hot-types").innerHTML = typeKeys.length
    ? typeKeys.map((k) => `<span class="chip" title="爆款类型可多选，一篇可同时属于多个类型">${esc(k)} <b>${fmtNum(tc[k])}</b><span class="chip-note">篇</span></span>`).join("")
    : '<span class="muted small">暂无类型分布</span>';
  const items = data.items || [];
  const table = $("#hot-table");
  if (!items.length) {
    table.innerHTML = '<tbody><tr><td><div class="empty">没有符合条件的文章。可降低最低阅读 / 最低爆款倍数，或先到「互动数据」刷新阅读数据。</div></td></tr></tbody>';
    return;
  }
  table.innerHTML = `
    <thead><tr><th>#</th><th>标题</th><th>公众号</th><th>发布时间</th><th class="num">阅读</th><th>爆款倍数 / 分级</th><th>爆款类型</th><th class="num">分享率</th><th class="num">收藏率</th><th class="num">综合爆款指数</th></tr></thead>
    <tbody>${items.map((x, i) => `<tr>
      <td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
      <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a>
        <div class="digest">${x.baseline_read == null ? "无可用基线" : `账号基线 ${fmtNum(x.baseline_read)}（${esc(x.baseline_position || "全部")}，${fmtNum(x.baseline_count)} 篇可比）`}</div></td>
      <td class="nowrap">${esc(x.account_name || "")}</td>
      <td class="nowrap">${esc((x.publish_time || "").slice(0, 10))}</td>
      <td class="num"><b>${fmtNum(x.read_count)}</b></td>
      <td class="nowrap">${gradeBadge(x)} ${confTag(x)}</td>
      <td>${typeTags(x)}</td>
      <td class="num">${fmtRate(x.share_rate)}</td>
      <td class="num">${fmtRate(x.fav_rate)}</td>
      <td class="num">${fmtNum(x.hot_score)}</td>
    </tr>`).join("")}</tbody>`;
}

async function loadQuadrant() {
  const p = anBaseParams();
  p.set("x", $("#quad-x").value || "read");
  p.set("y", $("#quad-y").value || "share_rate");
  p.set("min_read", String(Number($("#quad-min-read").value) || 0));
  p.set("limit", "300");
  const data = await api("/api/analytics/quadrant?" + p.toString());
  const med = data.medians || {};
  const q = data.quadrants || {};
  const labels = data.quadrant_labels || {};
  const axes = data.axes || {};
  $("#quad-kpis").innerHTML = kpiRow([
    ["样本点", fmtNum(data.sample), "篇有阅读数据的文章"],
    [`X 中位数（${axes.x ? axes.x.label : "X"}）`, fmtNum(med.x), axes.x && axes.x.log ? "对数坐标" : "线性坐标"],
    [`Y 中位数（${axes.y ? axes.y.label : "Y"}）`, fmtRate(med.y), "用于划分四个象限"],
    ["优质爆款", fmtNum(q.star), `高阅读高传播；普通内容 ${fmtNum(q.normal)} 篇`],
    ["高传播潜力", fmtNum(q.spread), `高阅读低传播 ${fmtNum(q.reach)} 篇`],
  ]);
  $("#quad-criteria").textContent = "以 X / Y 各自中位数划分四象限：右上为优质爆款，左上为高传播潜力，右下为高阅读低传播，左下为普通内容。气泡大小 = 收藏量，颜色 = 公众号；坐标与中位数均由当前筛选样本实时计算，属于相关性展示而非因果结论。";
  renderQuadrant($("#quad-scatter"), $("#quad-legend"), data, { height: 380, empty: "当前筛选条件下没有可绘制的文章" });
}

async function loadSmall() {
  const p = anBaseParams();
  p.set("max_avg_read", String(Number($("#small-max-avg").value) || 0));
  p.set("min_multiple", String(Number($("#small-multiple").value) || 2));
  p.set("min_read", String(Number($("#small-min-read").value) || 0));
  p.set("min_share_rate", String(Number($("#small-min-share").value) || 0));
  p.set("min_account_articles", String(Number($("#small-min-articles").value) || 1));
  p.set("dedupe", $("#small-dedupe").checked ? "true" : "false");
  const data = await api("/api/analytics/small?" + p.toString());
  const s = data.summary || {};
  $("#small-kpis").innerHTML = kpiRow([
    ["低阅读基线账号", fmtNum(s.pool_accounts), "阅读中位数低于上限且样本数达标"],
    ["命中文章", fmtNum(s.hits), "单篇阅读 ≥ 账号阅读中位数 × 倍数"],
    ["最高倍数", s.max_multiple ? `×${s.max_multiple}` : "—", "相对该号阅读中位数"],
    ["最高单篇阅读", fmtNum(s.max_read), "命中文章中的最大值"],
  ]);
  const items = data.items || [];
  $("#small-cards").innerHTML = items.length ? items.slice(0, 12).map((x) => `
    <div class="insight-card" data-preview="${x.id}">
      <div class="ic-title">${esc(x.title || "（无标题）")}</div>
      <div class="ic-meta">${esc(x.account_name || "")} · ${esc((x.publish_time || "").slice(0, 10))} ${confTag(x)}</div>
      <div class="ic-stats">
        <div><b>${fmtNum(x.read_count)}</b><span>阅读</span></div>
        <div><b>×${x.multiple ?? "—"}</b><span>相对中位基线</span></div>
        <div><b>${fmtNum(x.account_median_read)}</b><span>账号阅读中位数</span></div>
        <div><b>${fmtRate(x.share_rate)}</b><span>分享率</span></div>
      </div>
      <div class="ic-meta">${gradeBadge(x)} ${typeTags(x)}</div>
    </div>`).join("") : `<div class="empty">没有命中「低阅读基线账号爆款」的文章。可以调高阅读中位数上限、降低倍数要求，或先给更多账号刷新阅读数据。<br>${esc(s.criteria || "")}</div>`;
  const pool = data.pool || [];
  const pt = $("#small-pool-table");
  if (!pool.length) {
    pt.innerHTML = '<tbody><tr><td><div class="empty">暂无满足条件的低阅读基线账号（需要已回填阅读数据、阅读中位数不超过上限，且达到最少样本数）。</div></td></tr></tbody>';
  } else {
    pt.innerHTML = `<thead><tr><th>公众号</th><th class="num">有指标文章</th><th class="num">阅读中位数</th><th class="num">平均阅读</th><th>可信度</th></tr></thead>
      <tbody>${pool.map((a) => `<tr><td>${esc(a.account_name)}</td><td class="num">${fmtNum(a.tracked_count)}</td>
        <td class="num"><b>${fmtNum(a.median_read)}</b></td><td class="num">${fmtNum(a.avg_read)}</td>
        <td>${a.confidence === "low" ? '<span class="tag" title="可比文章不足 10 篇，基线可信度较低">低可信度</span>' : '<span class="tag tag-api">可信</span>'}</td></tr>`).join("")}</tbody>`;
  }
}

async function loadGrowth() {
  const p = anBaseParams();
  const data = await api("/api/analytics/growth?" + p.toString());
  const s = data.summary || {};
  $("#growth-kpis").innerHTML = kpiRow([
    ["有快照文章", fmtNum(s.tracked_articles), "至少刷新过一次阅读数据"],
    ["多次采样文章", fmtNum(s.multi_snapshot_articles), "可计算实际增长；不足 2 次时增长显示「—」"],
    ["指标快照", fmtNum(s.snapshots), "条"],
    ["累计增长阅读", s.total_growth == null ? "—" : fmtNum(s.total_growth), s.has_comparable ? "同一文章首末快照差值" : "暂无多次采样，不计算"],
    ["平均增长率", s.avg_growth_rate == null ? "—" : `${s.avg_growth_rate}%`, s.has_comparable ? "多次采样文章" : "暂无多次采样，不计算"],
  ]);
  $("#growth-criteria").textContent = s.criteria || "";

  // ① 发文表现趋势（按发布日期）
  const pub = data.publish_daily || [];
  const pubBox = $("#growth-publish-chart");
  if (pub.length) {
    const labels = pub.map((d) => (d.day || "").slice(5));
    pubBox.innerHTML = svgComboChart(labels, pub.map((d) => d.count || 0), pub.map((d) => d.read_sum || 0), { lineName: "累计阅读", height: 230, empty: "暂无发文数据" });
    const totalCount = pub.reduce((a, d) => a + Number(d.count || 0), 0);
    const totalRead = pub.reduce((a, d) => a + Number(d.read_sum || 0), 0);
    const best = pub.slice().sort((a, b) => (b.read_sum || 0) - (a.read_sum || 0))[0];
    $("#growth-publish-note").textContent = `间隔 ${pub.length} 个发文日，共 ${totalCount} 篇，按发文日累计阅读合计 ${fmtNum(totalRead)}；累计阅读最高的一天是 ${best.day}（${fmtNum(best.read_sum)}，${best.count} 篇）。这是发文日累计阅读，不代表当天新增。`;
  } else {
    pubBox.innerHTML = '<div class="empty">所选范围内还没有带发布时间的文章</div>';
    $("#growth-publish-note").textContent = "";
  }

  // ② 实际阅读增长趋势（按采样日期增量）
  const act = data.actual_daily || [];
  const actBox = $("#growth-actual-chart");
  const hasDelta = act.some((d) => d.delta_sum != null);
  if (hasDelta) {
    const labels = act.map((d) => (d.day || "").slice(5));
    actBox.innerHTML = svgLineChart(labels, [{ name: "阅读增量", values: act.map((d) => d.delta_sum) }], { empty: "暂无增量数据", format: fmtNum });
    const deltas = act.filter((d) => d.delta_sum != null);
    const totalDelta = deltas.reduce((a, d) => a + Number(d.delta_sum || 0), 0);
    $("#growth-actual-note").textContent = `已有 ${deltas.length} 个采样日可比较相邻快照，增量合计 ${fmtNum(totalDelta)}。同一篇文章至少间隔一次刷新才会产生增量。`;
  } else {
    actBox.innerHTML = '<div class="empty">暂无实际阅读增长数据：需要在不同日期对同一篇文章刷新至少 2 次互动数据。</div>';
    $("#growth-actual-note").textContent = act.length
      ? `当前仅有 ${act.length} 个采样日，还没有相邻采样日可比较；因此阅读增量与增长率显示「—」，而不是 0。`
      : "还没有任何互动数据快照。";
  }

  const items = data.items || [];
  const table = $("#growth-table");
  if (!items.length) {
    table.innerHTML = '<tbody><tr><td><div class="empty">还没有文章拥有 ≥2 次互动数据快照。多次刷新同一篇文章后即可生成增长排行与 1h / 6h / 24h / 72h 里程碑。</div></td></tr></tbody>';
  } else {
    const ms = (v) => (v == null ? "—" : fmtNum(v));
    table.innerHTML = `<thead><tr><th>#</th><th>标题</th><th>公众号</th><th class="num">首次 → 最新</th><th class="num">增长</th><th class="num">增长率</th><th class="num">1h</th><th class="num">6h</th><th class="num">24h</th><th class="num">72h</th><th class="num">最近 24h</th><th class="num">快照</th></tr></thead>
      <tbody>${items.map((x, i) => {
        const m = x.milestones || {};
        return `<tr><td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
        <td class="col-title"><a class="title-link" data-preview="${x.article_id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a></td>
        <td class="nowrap">${esc(x.account_name || "")}</td>
        <td class="num nowrap">${fmtNum(x.first_read)} → ${fmtNum(x.last_read)}</td>
        <td class="num">${x.growth == null ? "—" : (x.growth >= 0 ? "+" : "") + fmtNum(x.growth)}</td>
        <td class="num">${x.growth_rate == null ? "—" : (x.growth_rate >= 0 ? "+" : "") + x.growth_rate + "%"}</td>
        <td class="num">${ms(m.h1)}</td><td class="num">${ms(m.h6)}</td><td class="num">${ms(m.h24)}</td><td class="num">${ms(m.h72)}</td>
        <td class="num">${x.last_24h_growth == null ? "—" : (x.last_24h_growth >= 0 ? "+" : "") + fmtNum(x.last_24h_growth)}</td>
        <td class="num">${x.snapshots}</td></tr>`;
      }).join("")}</tbody>`;
  }
}

async function loadShare() {
  const p = anBaseParams();
  p.set("min_read", String(Number($("#share-min-read").value) || 0));
  const data = await api("/api/analytics/share?" + p.toString());
  const s = data.summary || {};
  $("#share-kpis").innerHTML = kpiRow([
    ["整体分享率", fmtRate(s.share_rate), `分享 ${fmtNum(s.total_share)} / 阅读 ${fmtNum(s.total_read)}`],
    ["赞阅率", fmtRate(s.like_rate), `赞 ${fmtNum(s.total_like)}`],
    ["推荐率", fmtRate(s.wow_rate), `推荐 ${fmtNum(s.total_wow)}`],
    ["收藏率", fmtRate(s.fav_rate), `收藏 ${fmtNum(s.total_fav)}`],
    ["样本文章", `${fmtNum(s.article_count)} / ${fmtNum(s.sample_count)}`, `有阅读 / 达到最低阅读 ${fmtNum(s.min_read)}`],
  ]);
  const sc = data.scope || {};
  const notes = sc.notes || [];
  $("#share-scope").innerHTML = `
    <div class="scope-grid">
      <div class="scope-item"><b>${fmtNum(sc.overall_articles)}</b><span>有阅读数据的文章（整体口径：KPI / 公众号 / 量级 / 分布）</span><span class="muted small">合计阅读 ${fmtNum(sc.overall_read)}</span></div>
      <div class="scope-item"><b>${fmtNum(sc.rank_sample_articles)}</b><span>排行榜样本（阅读 ≥ ${fmtNum(sc.min_read)}：分享率最高 / 分享数最多）</span><span class="muted small">合计阅读 ${fmtNum(sc.rank_sample_read)} · 样本分享率 ${fmtRate(s.sample_share_rate)}</span></div>
    </div>
    ${notes.length ? `<ul class="scope-notes">${notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <div class="muted small">${esc(s.criteria || "")}</div>`;
  const accounts = data.accounts || [];
  $("#share-acc-bars").innerHTML = accounts.length
    ? barsH(accounts.slice(0, 8).map((a) => ({ label: a.account_name, value: a.share_rate, sub: `分享 ${fmtNum(a.share_sum)} · ${a.article_count} 篇` })), { format: (v) => fmtRate(v), empty: "暂无数据" })
    : '<div class="empty">暂无数据</div>';
  $("#share-levels").innerHTML = barsH((data.by_read_level || []).filter((x) => x.count > 0).map((x) => ({ label: x.label, value: x.share_rate, sub: `${x.count} 篇` })), { format: (v) => fmtRate(v), empty: "达到最低阅读的样本不足" });
  $("#share-buckets").innerHTML = barsH((data.buckets || []).map((b) => ({ label: b.label, value: b.count, sub: `分享 ${b.share_sum}` })), { format: fmtNum, empty: "暂无数据" });

  const rateTable = $("#share-rate-table");
  const topRate = data.top_rate || [];
  rateTable.innerHTML = topRate.length ? `
    <thead><tr><th>#</th><th>标题</th><th class="num">阅读</th><th class="num">分享</th><th class="num">分享率</th></tr></thead>
    <tbody>${topRate.slice(0, 15).map((x, i) => `<tr>
      <td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
      <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a>
        <div class="digest">${esc(x.account_name || "")}</div></td>
      <td class="num">${fmtNum(x.read_count)}</td><td class="num">${fmtNum(x.share_count)}</td>
      <td class="num"><span class="ratio-badge ${x.share_rate >= 3 ? "hot" : (x.share_rate >= 1 ? "warm" : "")}">${fmtRate(x.share_rate)}</span></td>
    </tr>`).join("")}</tbody>` : '<tbody><tr><td><div class="empty">达到最低阅读的样本不足，可降低最低阅读或先刷新互动数据。</div></td></tr></tbody>';

  const countTable = $("#share-count-table");
  const topShare = data.top_share || [];
  countTable.innerHTML = topShare.length ? `
    <thead><tr><th>#</th><th>标题</th><th class="num">阅读</th><th class="num">分享</th><th class="num">分享率</th></tr></thead>
    <tbody>${topShare.slice(0, 15).map((x, i) => `<tr>
      <td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
      <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a>
        <div class="digest">${esc(x.account_name || "")}</div></td>
      <td class="num">${fmtNum(x.read_count)}</td><td class="num">${fmtNum(x.share_count)}</td>
      <td class="num">${fmtRate(x.share_rate)}</td>
    </tr>`).join("")}</tbody>` : '<tbody><tr><td><div class="empty">暂无数据</div></td></tr></tbody>';
}

async function loadTopics() {
  const p = anBaseParams();
  p.set("limit", "15");
  p.set("min_count", String(Math.max(1, Number($("#topics-min-count").value) || 2)));
  const data = await api("/api/analytics/topics?" + p.toString());
  const st = data.stats || {};
  $("#topics-stats").textContent = `分析 ${fmtNum(st.articles)} 篇 · 爆款（${st.hot_criteria || "倍数 ≥ 3"}）${fmtNum(st.hot_articles)} 篇 · 达标关键词 ${fmtNum(st.keywords)} 个 · 整体均阅 ${fmtNum(st.overall_avg_read)}${st.has_read_data ? "" : "（尚无阅读数据，结论仅基于标题）"}`;
  $("#topics-summary").textContent = data.summary || "";
  $("#topics-note").textContent = data.note || "";
  const fmtMult = (v) => (v == null ? "—" : "×" + v);
  const mini = (rows, empty, valLabel) => rows.length
    ? `<div class="mini-table">` + rows.map((k) => `
        <div class="mini-row">
          <div class="mr-title"><div class="mr-kw">${esc(k.keyword)}</div>
            <div class="mr-sub">${fmtNum(k.count)} 篇 · ${fmtNum(k.account_count)} 个号 · 均阅 ${fmtNum(k.avg_read)} · 高于均值 ${k.lift} 倍${k.hot_count ? ` · 爆款 ${k.hot_count}` : ""}</div></div>
          <div class="mr-val"><b>${valLabel === "trend" ? `近7天 ${fmtNum(k.recent_count)}` : fmtMult(k.median_multiple)}</b>${valLabel === "trend" ? `此前 ${fmtNum(k.prev_count)} 篇` : "中位倍数"}</div>
        </div>`).join("") + `</div>`
    : `<div class="empty">${esc(empty)}</div>`;
  $("#topics-frequent").innerHTML = mini(data.frequent || [], "暂无复现出现的选题关键词，可降低最少出现篇数或采集更多文章。", "multiple");
  $("#topics-performance").innerHTML = mini(data.performance || [], "暂无可计算爆款倍数的选题关键词（需要历史可比样本）。", "multiple");
  $("#topics-rising").innerHTML = mini(data.rising || [], "最近 7 天没有明显上升的选题关键词。", "trend");

  const kws = data.keywords || [];
  $("#topics-keywords").innerHTML = kws.length
    ? kws.map((k) => `<span class="chip ${k.hot_count ? "hot" : ""}" title="出现 ${k.count} 篇 · 覆盖 ${k.account_count} 个公众号 · 均阅 ${fmtNum(k.avg_read)} · 爆款倍数中位数 ${fmtMult(k.median_multiple)} · 爆款 ${k.hot_count} 篇 · 综合分 ${k.score}">${esc(k.keyword)} <b>${fmtMult(k.median_multiple)}</b><span class="chip-note">${k.count}篇 · ${k.account_count}号</span></span>`).join("")
    : '<span class="muted small">暂无达标关键词：关键词至少需出现在 2 篇文章中，全部账号视角下还需覆盖 2 个公众号或出现 ≥3 次</span>';
  $("#topics-patterns").innerHTML = barsH((data.patterns || []).map((x) => ({ label: x.pattern, value: x.median_multiple || 0, sub: `${x.count} 篇 · 均阅 ${fmtNum(x.avg_read)}` })), { format: (v) => "×" + Number(v).toFixed(2), empty: "暂无明显标题模式（至少需出现 2 次）" });

  const arts = data.hot_articles || [];
  const at = $("#topics-articles");
  at.innerHTML = arts.length ? `
    <thead><tr><th>#</th><th>标题</th><th>公众号</th><th class="num">阅读</th><th>爆款倍数 / 分级</th><th>爆款类型</th><th class="num">分享率</th></tr></thead>
    <tbody>${arts.map((x, i) => `<tr>
      <td class="rank ${i < 3 ? "top" : ""}">${i + 1}</td>
      <td class="col-title"><a class="title-link" data-preview="${x.id}" title="${escAttr(x.title)}">${esc(x.title || "（无标题）")}</a></td>
      <td class="nowrap">${esc(x.account_name || "")}</td>
      <td class="num">${fmtNum(x.read_count)}</td>
      <td class="nowrap">${gradeBadge(x)} ${confTag(x)}</td>
      <td>${typeTags(x)}</td>
      <td class="num">${fmtRate(x.share_rate)}</td>
    </tr>`).join("")}</tbody>` : '<tbody><tr><td><div class="empty">暂无爆款倍数 ≥ 3 的文章（需要先回填阅读数据；已不再固定取头部 30%）</div></td></tr></tbody>';

  const suggestions = data.suggestions || [];
  $("#topics-suggestions").innerHTML = suggestions.length ? suggestions.map((s) => `
    <div class="suggestion-card">
      <div class="suggestion-head"><span class="suggestion-kw">${esc(s.keyword)}</span>
        ${s.pattern ? `<span class="tag tag-orig">${esc(s.pattern)}</span>` : ""}
        ${s.median_multiple != null ? `<span class="tag">中位倍数 ×${s.median_multiple}</span>` : ""}
        <span class="tag">高于均值 ${s.lift} 倍</span><span class="tag">${s.count} 篇 / ${s.account_count} 号</span>
        ${s.hot_count ? `<span class="tag tag-hot">爆款 ${s.hot_count}</span>` : ""}</div>
      <div class="suggestion-why">${esc(s.why)}</div>
      <ul class="angle-list">${(s.angles || []).map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
      <div class="ref-list">${(s.references || []).map((r) => `<a data-preview="${r.id}" title="${escAttr(r.title)}">↗ ${esc(r.title)}<span class="ref-read">阅读 ${fmtNum(r.read_count)}${r.multiple != null ? " · ×" + r.multiple : ""}</span></a>`).join("")}</div>
    </div>`).join("") : '<div class="empty">样本不足，暂时生成不了选题建议。先采集更多文章并刷新互动数据，或降低关键词最少出现篇数后再试。</div>';
}

async function loadAiConfig() {
  try {
    const cfg = await api("/api/ai/config");
    state.analytics.aiCfg = cfg;
    if ($("#ai-base")) $("#ai-base").value = cfg.base_url || "";
    if ($("#ai-model")) $("#ai-model").value = cfg.model || "";
    if ($("#ai-key-state")) $("#ai-key-state").value = cfg.has_key ? "已保存：" + cfg.key_hint : "未配置";
    if ($("#ai-key")) $("#ai-key").placeholder = cfg.has_key ? "已保存，留空表示不修改" : "sk-...";
  } catch (e) { /* ignore */ }
}

async function saveAiConfig(clear = false) {
  const btn = clear ? $("#btn-ai-clear") : $("#btn-ai-save");
  setLoading(btn, true, "保存中…");
  try {
    const payload = {
      base_url: $("#ai-base").value.trim() || null,
      model: $("#ai-model").value.trim() || null,
      api_key: clear ? null : ($("#ai-key").value.trim() || null),
      clear_key: clear,
    };
    const cfg = await api("/api/ai/config", { method: "POST", body: payload });
    state.analytics.aiCfg = cfg;
    if ($("#ai-key")) $("#ai-key").value = "";
    await loadAiConfig();
    toast(clear ? "已清除大模型 API Key" : "大模型配置已保存", false, 2600);
  } catch (e) { toast(e.message, true); }
  finally { setLoading(btn, false); }
}

async function runAiTopics() {
  const btn = $("#btn-ai-run");
  setLoading(btn, true, "生成中…");
  const status = $("#ai-status");
  status.textContent = "正在请求大模型生成选题研究报告…";
  const out = $("#ai-output");
  try {
    const p = anBaseParams();
    p.set("limit", "15");
    const res = await api("/api/analytics/topics/ai", {
      method: "POST",
      body: {
        days: Number($("#an-days").value) || 0,
        account: $("#an-account").value || "",
        limit: 15,
      },
    });
    out.hidden = false;
    out.innerHTML = renderMarkdownLite(res.text || "");
    status.textContent = `已生成 · 模型 ${res.model || "-"}`;
    toast("AI 选题报告已生成");
  } catch (e) {
    status.textContent = "生成失败：" + e.message;
    toast(e.message, true, 6000);
  } finally { setLoading(btn, false); }
}

/* ============================================================
 * MCP
 * ============================================================ */
async function loadMcp() {
  if (state.mcpLoaded) return;
  try {
    const info = await api("/api/mcp-info");
    $("#mcp-config").textContent = JSON.stringify(info.config, null, 2);
    $("#mcp-paths").textContent = `数据库：${info.db_path} · 导出目录：${info.export_dir}`;
    state.mcpLoaded = true;
  } catch (e) { $("#mcp-config").textContent = "加载失败：" + e.message; }
}

async function copyMcp() {
  const text = $("#mcp-config").textContent;
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制 MCP 配置");
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
    toast("已复制 MCP 配置");
  }
}

/* ============================================================
 * Events
 * ============================================================ */
document.addEventListener("DOMContentLoaded", () => {
  // Theme
  if (localStorage.getItem("wxc-theme") === "dark") document.body.classList.add("dark");
  $("#theme-btn").addEventListener("click", () => {
    document.body.classList.toggle("dark");
    localStorage.setItem("wxc-theme", document.body.classList.contains("dark") ? "dark" : "light");
  });

  // Sidebar collapse
  const sideToggle = $("#side-toggle");
  const applySide = (collapsed) => {
    document.body.classList.toggle("side-collapsed", collapsed);
    if (sideToggle) sideToggle.textContent = collapsed ? "›" : "‹";
  };
  applySide(localStorage.getItem("wxc-side") === "1");
  if (sideToggle) sideToggle.addEventListener("click", () => {
    const next = !document.body.classList.contains("side-collapsed");
    applySide(next);
    localStorage.setItem("wxc-side", next ? "1" : "0");
  });

  // Navigation
  $("#nav").addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-item");
    if (btn) navigate(btn.dataset.view);
  });
  $("#top-task-chip").addEventListener("click", () => navigate("collect"));
  $("#dock-open").addEventListener("click", () => navigate("collect"));

  // Global delegation: goto / preview / cancel / drawer tabs
  document.addEventListener("click", async (e) => {
    const go = e.target.closest("[data-goto]");
    if (go) navigate(go.dataset.goto);
    const goAn = e.target.closest("[data-goto-analytics]");
    if (goAn) {
      state.analytics.tab = goAn.dataset.gotoAnalytics || "hot";
      navigate("analytics");
      showAnalyticsTab(state.analytics.tab);
    }
    const preview = e.target.closest("[data-preview]");
    if (preview) { e.preventDefault(); openDrawer(Number(preview.dataset.preview)); }
    const cancel = e.target.closest("[data-task-cancel]");
    if (cancel) {
      const id = cancel.dataset.taskCancel;
      if (!id) return;
      cancel.disabled = true;
      try {
        await api(`/api/tasks/${id}/cancel`, { method: "POST" });
        toast("已请求取消任务，将在当前步骤完成后停止");
        pollTasks();
      } catch (err) { toast(err.message, true); cancel.disabled = false; }
    }
    const accView = e.target.closest("[data-acc-view]");
    if (accView) { state.pendingAccount = accView.dataset.accView; navigate("articles"); }
    const accProfile = e.target.closest("[data-acc-profile]");
    if (accProfile) {
      state.profile.id = Number(accProfile.dataset.accProfile);
      navigate("profile");
    }
    const accMeta = e.target.closest("[data-acc-meta]");
    if (accMeta) openAccMetaModal(accMeta.dataset.accMeta);
    if (e.target.closest("#export-menu [data-export]")) {
      const em = $("#export-menu");
      if (em) em.open = false;
    }
    const accRename = e.target.closest("[data-acc-rename]");
    if (accRename) {
      const oldName = accRename.dataset.accName || "";
      const name = prompt("新的公众号名称（只修改本地显示，不影响已入库文章）", oldName);
      if (name && name.trim() && name.trim() !== oldName) {
        try {
          await api(`/api/accounts/${accRename.dataset.accRename}`, { method: "PATCH", body: { name: name.trim() } });
          toast("公众号已重命名");
          loadAccountsPage(); loadAccounts();
        } catch (err) { toast(err.message, true); }
      }
    }
    const accDel = e.target.closest("[data-acc-del]");
    if (accDel) {
      const name = accDel.dataset.accName || "";
      const count = accDel.dataset.accCount || "0";
      if (!confirm(`确定删除公众号「${name}」及其 ${count} 篇文章、本地图片、视频引用、指标与评论吗？\n此操作不可恢复。`)) return;
      try {
        const res = await api(`/api/accounts/${accDel.dataset.accDel}`, { method: "DELETE" });
        toast(`已删除公众号「${name}」及 ${res.deleted_articles} 篇文章`);
        loadAccountsPage(); loadAccounts();
      } catch (err) { toast(err.message, true); }
    }
  });

  // Dashboard
  $("#dash-days").addEventListener("change", loadDashboard);
  const dashQX = $("#dash-quad-x"), dashQY = $("#dash-quad-y");
  if (dashQX) dashQX.addEventListener("change", loadDashQuadrant);
  if (dashQY) dashQY.addEventListener("change", loadDashQuadrant);

  // Account profile
  const profileBack = $("#btn-profile-back");
  if (profileBack) profileBack.addEventListener("click", () => navigate("accounts"));
  const heatMetric = $("#profile-heat-metric");
  if (heatMetric) heatMetric.addEventListener("change", (e) => {
    state.profile.heatMetric = e.target.value;
    renderProfileHeatmap();
  });

  // Table density
  const articlesTable = $("#articles-table");
  const densityBtn = $("#btn-density");
  const applyDensity = (compact) => {
    if (articlesTable) articlesTable.classList.toggle("compact", compact);
    if (densityBtn) densityBtn.textContent = compact ? "标准密度" : "紧凑密度";
  };
  applyDensity(localStorage.getItem("wxc-density") === "1");
  if (densityBtn) densityBtn.addEventListener("click", () => {
    const next = !(articlesTable && articlesTable.classList.contains("compact"));
    applyDensity(next);
    localStorage.setItem("wxc-density", next ? "1" : "0");
  });

  // Articles filters
  const searchArticles = () => { clearArticleSelection(); state.articles.offset = 0; loadArticles(); };
  $("#btn-search").addEventListener("click", searchArticles);
  $("#btn-reset").addEventListener("click", () => {
    $("#f-q").value = ""; $("#f-account").value = ""; $("#f-from").value = ""; $("#f-to").value = "";
    if ($("#f-tag")) $("#f-tag").value = "";
    NUM_FILTERS.forEach(([sel]) => { const el = $(sel); if (el) el.value = ""; });
    state.articles.category = ""; state.articles.tag = "";
    state.articles.sort = "publish_ts"; state.articles.order = "desc";
    if ($("#tree-search")) $("#tree-search").value = "";
    clearArticleSelection();
    state.articles.offset = 0;
    renderAccountTree();
    loadArticles();
  });
  $("#f-q").addEventListener("keydown", (e) => { if (e.key === "Enter") searchArticles(); });
  NUM_FILTERS.forEach(([sel]) => {
    const el = $(sel);
    if (el) el.addEventListener("keydown", (e) => { if (e.key === "Enter") searchArticles(); });
  });
  $("#f-account").addEventListener("change", () => {
    state.articles.category = "";
    state.articles.offset = 0;
    clearArticleSelection();
    renderAccountTree();
    loadArticles();
  });
  const fTag = $("#f-tag");
  if (fTag) fTag.addEventListener("change", () => {
    state.articles.tag = fTag.value;
    state.articles.offset = 0;
    clearArticleSelection();
    renderAccountTree();
    loadArticles();
  });
  const treeSearch = $("#tree-search");
  if (treeSearch) treeSearch.addEventListener("input", renderAccountTree);
  const treeBox = $("#acc-tree");
  if (treeBox) treeBox.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-tree-toggle]");
    if (toggle) {
      const key = toggle.dataset.treeToggle;
      if (state.treeCollapsed.has(key)) state.treeCollapsed.delete(key);
      else state.treeCollapsed.add(key);
      renderAccountTree();
      return;
    }
    const item = e.target.closest("[data-tree-all],[data-tree-cat],[data-tree-account],[data-tree-tag]");
    if (!item) return;
    if (item.dataset.treeAll !== undefined) {
      const accSel = $("#f-account");
      if (accSel) accSel.value = "";
      applyTreeFilter({ category: "", tag: "", account: "" });
    } else if (item.dataset.treeCat !== undefined) {
      applyTreeFilter({ category: item.dataset.treeCat, tag: "", account: "" });
    } else if (item.dataset.treeAccount !== undefined) {
      applyTreeFilter({ account: item.dataset.treeAccount, category: "", tag: "" });
    } else if (item.dataset.treeTag !== undefined) {
      const t = item.dataset.treeTag;
      const next = state.articles.tag === t ? "" : t;
      applyTreeFilter({ tag: next, category: "", account: "" });
    }
  });
  $("#btn-prev").addEventListener("click", () => { state.articles.offset = Math.max(0, state.articles.offset - state.articles.limit); loadArticles(); });
  $("#btn-next").addEventListener("click", () => { state.articles.offset += state.articles.limit; loadArticles(); });

  // Account category / tags modal
  $("#am-close").addEventListener("click", closeAccMetaModal);
  $("#am-cancel").addEventListener("click", closeAccMetaModal);
  $("#am-save").addEventListener("click", saveAccMeta);
  $("#acc-meta-mask").addEventListener("click", (e) => { if (e.target.id === "acc-meta-mask") closeAccMetaModal(); });
  $("#am-cat-suggest").addEventListener("click", (e) => {
    const c = e.target.closest("[data-am-cat]");
    if (c) $("#am-category").value = c.dataset.amCat;
  });
  $("#am-tag-suggest").addEventListener("click", (e) => {
    const t = e.target.closest("[data-am-tag]");
    if (!t) return;
    const cur = parseTagInput($("#am-tags").value);
    const tag = t.dataset.amTag;
    const next = cur.includes(tag) ? cur.filter((x) => x !== tag) : [...cur, tag];
    $("#am-tags").value = next.join(", ");
  });
  $("#am-tags").addEventListener("keydown", (e) => { if (e.key === "Enter") saveAccMeta(); });
  $("#am-category").addEventListener("keydown", (e) => { if (e.key === "Enter") saveAccMeta(); });

  $("#check-page").addEventListener("change", (e) => {
    const pageIds = state.articles.items.map((i) => i.id);
    pageIds.forEach((id) => e.target.checked ? state.selected.add(id) : state.selected.delete(id));
    renderArticles();
  });
  const checkAllFiltered = $("#check-all-filtered");
  if (checkAllFiltered) checkAllFiltered.addEventListener("change", (e) => {
    const ids = state.articles.ids || [];
    if (e.target.checked) {
      ids.forEach((id) => state.selected.add(id));
      if (ids.length > 500) toast(`已选 ${ids.length} 篇；单次批量下载最多 500 篇，超出请缩小筛选条件`, true, 5000);
    } else {
      ids.forEach((id) => state.selected.delete(id));
    }
    renderArticles();
  });
  const clearSelBtn = $("#btn-clear-selection");
  if (clearSelBtn) clearSelBtn.addEventListener("click", () => { clearArticleSelection(); renderArticles(); });
  $("#articles-table").addEventListener("change", (e) => {
    if (!e.target.classList.contains("row-check")) return;
    const id = Number(e.target.dataset.id);
    e.target.checked ? state.selected.add(id) : state.selected.delete(id);
    updateSelectionUI();
  });
  $("#articles-table").addEventListener("click", async (e) => {
    const sortEl = e.target.closest("[data-sort]");
    if (sortEl) {
      const key = sortEl.dataset.sort;
      if (state.articles.sort === key) {
        state.articles.order = state.articles.order === "desc" ? "asc" : "desc";
      } else {
        state.articles.sort = key;
        state.articles.order = "desc";
      }
      state.articles.offset = 0;
      loadArticles();
      return;
    }
    const quick = e.target.closest("[data-quick]");
    if (quick) { doExport([Number(quick.dataset.id)], [quick.dataset.quick], false, false); return; }
    const del = e.target.closest("[data-del]");
    if (del) {
      const id = Number(del.dataset.del);
      const item = state.articles.items.find((x) => Number(x.id) === id);
      if (!confirm(`确定删除《${item ? item.title : "文章 #" + id}》及其本地图片、指标与评论吗？此操作不可恢复。`)) return;
      try {
        const res = await api("/api/articles", { method: "DELETE", body: { ids: [id] } });
        state.selected.delete(id);
        toast(`已删除 ${res.deleted} 篇`);
        loadArticles(); loadAccounts();
      } catch (err) { toast(err.message, true); }
    }
  });
  $$("[data-export]").forEach((btn) => btn.addEventListener("click", () => {
    const key = btn.dataset.export;
    const ids = Array.from(state.selected);
    if (key === "excel") doExport(ids, [], true, ids.length > 1);
    else doExport(ids, key.split(","), false, ids.length > 1);
  }));
  $("#btn-delete").addEventListener("click", async () => {
    const ids = Array.from(state.selected);
    if (!ids.length) { toast("请先选择要删除的文章", true); return; }
    if (!confirm(`确定删除选中的 ${ids.length} 篇文章及其本地图片、指标与评论吗？此操作不可恢复。`)) return;
    try {
      await deleteArticles(ids);
      toast(`已删除 ${ids.length} 篇`);
      loadArticles(); loadAccounts();
    } catch (e) { toast(e.message, true); }
  });

  // Drawer
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-mask").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("#acc-meta-mask").hidden) closeAccMetaModal();
    else closeDrawer();
  });
  $$(".drawer-tabs .tab").forEach((tab) => tab.addEventListener("click", () => showDrawerTab(tab.dataset.tab)));
  $$("[data-drawer-export]").forEach((btn) => btn.addEventListener("click", () => {
    if (!state.current) return;
    doExport([state.current.id], [btn.dataset.drawerExport], false, false);
  }));
  $("#drawer-delete").addEventListener("click", async () => {
    if (!state.current) return;
    const id = state.current.id;
    if (!confirm(`确定删除《${state.current.title || "这篇文章"}》及其本地图片、指标与评论吗？此操作不可恢复。`)) return;
    try {
      const res = await api("/api/articles", { method: "DELETE", body: { ids: [id] } });
      state.selected.delete(id);
      closeDrawer();
      toast(`已删除 ${res.deleted} 篇`);
      if (state.view === "articles") loadArticles();
      if (state.view === "accounts") loadAccountsPage();
      if (state.view === "dashboard") loadDashboard();
      loadAccounts();
    } catch (e) { toast(e.message, true); }
  });

  // Collect
  $("#btn-collect").addEventListener("click", startCollect);
  $("#btn-resolve").addEventListener("click", resolveFirstAlbum);
  $("#btn-hist-preview").addEventListener("click", previewHistory);
  $("#btn-hist-collect").addEventListener("click", collectHistory);
  const histAccount = $("#hist-account");
  if (histAccount) histAccount.addEventListener("change", () => {
    const biz = histAccount.value;
    if (biz) {
      $("#hist-source").value = biz;
      const acc = (state.accounts || []).find((a) => (a.biz || "").trim() === biz);
      if (acc) $("#hist-hint").textContent = `已选择：${acc.name}`;
    } else {
      const cur = (state.accounts || []).find((a) => (a.biz || "").trim() === $("#hist-source").value.trim());
      if (cur) $("#hist-source").value = "";
      $("#hist-hint").textContent = "";
    }
  });
  const histSource = $("#hist-source");
  if (histSource) histSource.addEventListener("input", syncHistoryAccount);
  $("#btn-tasks-refresh").addEventListener("click", pollTasks);

  // Metrics / capture
  $("#btn-cap-reload").addEventListener("click", loadCapture);
  $("#btn-cap-clear").addEventListener("click", clearSession);
  $("#btn-cap-import").addEventListener("click", importCurl);
  $("#btn-remote-save").addEventListener("click", saveRemoteConfig);
  $("#btn-remote-sync").addEventListener("click", pushRemoteNow);
  $("#btn-remote-clear").addEventListener("click", clearRemoteConfig);
  $("#btn-copy-cap-cmd").addEventListener("click", async () => {
    const text = $("#cap-start-cmd").textContent;
    try { await navigator.clipboard.writeText(text); toast("已复制启动命令"); }
    catch (e) { toast("复制失败，请手动选择命令文本复制", true); }
  });
  $("#btn-metrics-refresh").addEventListener("click", refreshFromMetricsPage);
  $("#btn-refresh-metrics").addEventListener("click", () => {
    refreshMetrics({ ids: Array.from(state.selected), include_comments: true }, $("#btn-refresh-metrics"));
  });
  $("#drawer-refresh").addEventListener("click", () => {
    if (!state.current) return;
    refreshMetrics({ ids: [state.current.id], include_comments: true }, $("#drawer-refresh"));
  });

  // Analytics
  $("#an-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".subtab");
    if (!btn) return;
    showAnalyticsTab(btn.dataset.atan);
    loadAnalyticsTab();
  });
  $("#btn-an-refresh").addEventListener("click", loadAnalyticsTab);
  $("#an-days").addEventListener("change", loadAnalyticsTab);
  $("#an-account").addEventListener("change", loadAnalyticsTab);
  $("#btn-hot-run").addEventListener("click", loadHot);
  $("#btn-quad-run").addEventListener("click", loadQuadrant);
  $("#btn-small-run").addEventListener("click", loadSmall);
  $("#btn-share-run").addEventListener("click", loadShare);
  $("#btn-topics-run").addEventListener("click", loadTopics);
  $("#btn-ai-save").addEventListener("click", () => saveAiConfig(false));
  $("#btn-ai-clear").addEventListener("click", () => { if (confirm("确定清除已保存的大模型 API Key 吗？")) saveAiConfig(true); });
  $("#btn-ai-run").addEventListener("click", runAiTopics);

  // Official / MCP
  $("#btn-off-sync").addEventListener("click", officialSync);
  $("#btn-off-stats").addEventListener("click", officialStats);
  $("#btn-copy-mcp").addEventListener("click", copyMcp);

  // Polling
  setInterval(() => { if (!document.hidden) pollTasks(); }, 1300);
  setInterval(() => {
    if (document.hidden) return;
    if (state.view === "metrics" || state.view === "articles") loadCaptureQuiet();
  }, 4000);

  // Initial route
  const qs = new URLSearchParams(location.search);
  const initTab = qs.get("tab");
  if (initTab && ["hot", "quadrant", "small", "growth", "share", "topics"].includes(initTab)) {
    state.analytics.tab = initTab;
    showAnalyticsTab(initTab);
  }
  if (qs.get("profile")) state.profile.id = Number(qs.get("profile")) || 0;
  const rawHash = location.hash.slice(1);
  const initial = legacyViews[rawHash] || rawHash;
  const targetView = viewMeta[initial] ? initial : "dashboard";
  navigate(targetView === "profile" && !state.profile.id ? "accounts" : targetView);
  pollTasks();
  const deepPreview = qs.get("preview");
  if (deepPreview) {
    openDrawer(Number(deepPreview)).then(() => {
      const tab = qs.get("tab");
      const btn = tab && document.querySelector(`.drawer-tabs .tab[data-tab="${tab}"]`);
      if (btn) btn.click();
    });
  }
});
