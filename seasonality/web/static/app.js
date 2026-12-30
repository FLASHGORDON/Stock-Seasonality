/* Stock Seasonality dashboard. Talks to the Flask API in seasonality/web.py. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const MAG7 = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA"];
const STRATEGY_HINT = {
  bullish: "Bullish: you want to buy or hold. Shows best entry dates, upside targets and a risk level.",
  bearish: "Bearish: you want to trim, hedge or short. Shows the weakest stretches ahead, downside targets and where the bearish case fails.",
};

const state = { strategy: load("strategy", "bullish"), years: load("years", "5"), data: null, tab: "overview", picks: null, account: null, hedge: null, chat: [] };
let charts = [];

function load(k, d) { try { return localStorage.getItem(k) || d; } catch { return d; } }
function save(k, v) { try { localStorage.setItem(k, v); } catch { /* storage unavailable */ } }

// ---------------------------------------------------------------- formatting
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const pct = (v, signed = true, d = 1) => {
  if (!isNum(v)) return "–";
  const r = Number(v.toFixed(d)) || 0;      // rounded first, so a tiny loss reads 0.0% and not -0.0%
  return `${signed && r > 0 ? "+" : ""}${r.toFixed(d)}%`;
};
const SIGN = { USD: "$", GBP: "£", EUR: "€" }, isPence = (c) => c === "GBp" || c === "GBX";
// A price in its own currency, $ unless told otherwise. London quotes shares in pence: 3836 "GBp" is 3,836p. "" = an index.
const money = (v, c) => {
  if (!isNum(v)) return "–";
  const s = (d, min = d) => Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: min, maximumFractionDigits: d }), neg = v < 0 ? "-" : "";
  if (isPence(c)) return `${neg}${s(v >= 1000 ? 0 : v >= 100 ? 1 : 2, 0)}p`;
  return c == null || SIGN[c] ? `${neg}${SIGN[c] || "$"}${s(2)}` : `${neg}${s(2)} ${c}`.trim();
};
const axisMoney = (v, c) => (isPence(c) ? `${v.toLocaleString()}p` : c == null || SIGN[c] ? `${SIGN[c] || "$"}${v}` : `${v}`);
const sgn = (v) => (isNum(v) ? (v > 0 ? "pos" : v < 0 ? "neg" : "") : "");
const fmtDate = (iso, opts = { month: "short", day: "numeric" }) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, opts);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** Table helper. Cells: string/number, or {v, cls, num}. */
function table(headers, rows, { numFrom = 1, rowClass = () => "" } = {}) {
  const th = headers.map((h, i) => `<th class="${i >= numFrom ? "num" : ""}">${esc(h)}</th>`).join("");
  const tr = rows.map((r, ri) => `<tr class="${rowClass(ri)}">${r.map((c, i) => {
    const cell = c !== null && typeof c === "object" ? c : { v: c };
    const cls = [cell.cls || "", (cell.num ?? i >= numFrom) ? "num" : ""].join(" ");
    return `<td class="${cls}">${cell.html ?? esc(cell.v)}</td>`;
  }).join("")}</tr>`).join("");
  return `<div class="table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table></div>`;
}
const pc = (v, signed = true, d = 1) => ({ v: pct(v, signed, d), cls: signed ? sgn(v) : "" });

async function api(path, opts) {
  const res = await fetch(path, opts);
  const body = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

/** Draw the saved answer at once; while the server says it's stale, ask again until the fresh one is in. */
async function fast(path, draw, wanted = () => true) {
  const url = `${path}${path.includes("?") ? "&" : "?"}fast=1`;
  for (const wait of [0, 1200, 2500, 5000, 10000]) {
    if (wait) await new Promise((r) => setTimeout(r, wait));
    if (!wanted()) return;
    const res = await fetch(url), body = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
    if (!wanted()) return;
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    draw(body);
    if (res.headers.get("X-Stale") !== "1") return;
  }
}

function loading(el, msg) { el.innerHTML = `<div class="card loading"><div class="spinner"></div>${esc(msg)}</div>`; }
function errorBox(el, msg) { el.innerHTML = `<div class="card error">${esc(msg)}</div>`; }
/** What the shared News page (news-view.js, news-page.js) does differently here than in the widget. */
const newsHost = { page: 100, chart: 250, pick: (t) => showPick(t), analyze: (t) => { showMode("analyze"); $("#q").value = t; runAnalyze(t); } };

// ---------------------------------------------------------------- charts
function themeCharts() {
  Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", sans-serif';
  Chart.defaults.font.size = 12;
  Chart.defaults.color = css("--muted");
  Chart.defaults.borderColor = css("--grid");
  Chart.defaults.animation = false;
  Chart.defaults.maintainAspectRatio = false;
  Chart.defaults.plugins.legend.labels.boxWidth = 12;
  Chart.defaults.plugins.legend.labels.color = css("--ink-2");
  Chart.defaults.plugins.tooltip.backgroundColor = css("--surface");
  Chart.defaults.plugins.tooltip.titleColor = css("--ink");
  Chart.defaults.plugins.tooltip.bodyColor = css("--ink-2");
  Chart.defaults.plugins.tooltip.borderColor = css("--line-2");
  Chart.defaults.plugins.tooltip.padding = 10;
  Chart.defaults.plugins.tooltip.cornerRadius = 9;
  Chart.defaults.plugins.tooltip.borderWidth = 1;
}
function destroyCharts() { charts.forEach((c) => c.destroy()); charts = []; }
function chart(canvas, config) { const c = new Chart(canvas, config); charts.push(c); return c; }
const narrow = () => window.innerWidth < 600;
const dateTicks = (max = 8, opts = { month: "short", year: "2-digit" }) => ({
  maxTicksLimit: narrow() ? Math.min(max, 4) : max, autoSkip: true, maxRotation: 0,
  callback(v) { return fmtDate(this.getLabelForValue(v), opts); },
});
const pctAxis = { ticks: { callback: (v) => `${v}%` } };

/** How a heatmap cell is tinted: green above zero, red below, stronger the further out. The number carries the sign. */
const tint = (v, lim) => (isNum(v) ? `--c:var(${v >= 0 ? "--pos" : "--neg"});--a:${(Math.min(1, Math.abs(v) / lim) * 72).toFixed(0)}%` : "");
function heatmap(rowLabels, colLabels, values, { fmt = (v) => pct(v), center = 0, title = "" } = {}) {
  const flat = values.flat().filter(isNum).map((v) => Math.abs(v - center)).sort((a, b) => a - b);
  const lim = flat.length ? flat[Math.floor(flat.length * 0.95)] || 1 : 1;
  const head = `<tr><th></th>${colLabels.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
  const body = values.map((row, i) => `<tr><th class="rowhead">${esc(rowLabels[i])}</th>${row.map((v, j) => {
    return `<td style="${tint(isNum(v) ? v - center : v, lim)}" title="${esc(rowLabels[i])} ${esc(colLabels[j])}: ${esc(fmt(v))}">${isNum(v) ? esc(fmt(v)) : ""}</td>`;
  }).join("")}</tr>`).join("");
  return `${title ? `<h3>${esc(title)}</h3>` : ""}<div class="table-wrap"><table class="heatmap">${head}${body}</table></div>`;
}

// ---------------------------------------------------------------- analyze flow
function setStrategy(s) {
  state.strategy = s;
  save("strategy", s);
  $$("[data-strategy]").forEach((b) => b.classList.toggle("active", b.dataset.strategy === s));
  $("#strategy-hint").textContent = STRATEGY_HINT[s];
  if (state.data) { renderPlan(); if (state.tab === "overview") renderTab(); }
}

async function startLookup(q) {
  const confirmEl = $("#confirm");
  $("#results").innerHTML = "";
  loading(confirmEl, `Looking up “${q}”…`);
  try {
    const r = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
    renderConfirm(r);
  } catch (e) { errorBox(confirmEl, e.message); }
}

function renderConfirm({ match, alternatives }, showAlts = !match) {
  const el = $("#confirm");
  const altList = alternatives.length
    ? `<div class="alt-list">${alternatives.map((c) => `<button class="alt" data-ticker="${esc(c.ticker)}"><b>${esc(c.ticker)}</b> ${esc(c.name)} <span class="small">${esc(c.quote_type || "")}</span></button>`).join("")}</div>`
    : `<p class="small">No other matches found.</p>`;
  if (match && !showAlts) {
    el.innerHTML = `<div class="card confirm-card">
      <h3>Did you mean ${esc(match.name)} (${esc(match.ticker)})${match.sector ? ` · ${esc(match.sector)}` : ""}?</h3>
      <div class="row"><button class="primary" id="yes">Yes, analyze</button>
      <button class="secondary" id="no">No, show other matches</button></div></div>`;
    $("#yes").onclick = () => runAnalyze(match.ticker);
    $("#no").onclick = () => renderConfirm({ match, alternatives }, true);
  } else {
    el.innerHTML = `<div class="card confirm-card"><h3>${match ? "Other matches" : "Pick the company you meant"}</h3>${altList}</div>`;
  }
  $$(".alt", el).forEach((b) => (b.onclick = () => runAnalyze(b.dataset.ticker)));
}

let analyzeRun = 0;
async function runAnalyze(ticker, refresh = false) {
  const run = ++analyzeRun;
  $("#confirm").innerHTML = "";
  const res = $("#results");
  if (!refresh) res.innerHTML = "";
  loading($("#status"), `Downloading fresh prices for ${ticker}, the Mag 7 and related stocks, plus CPI and rates… this takes 5–15 seconds.`);
  try {
    const path = `/api/analyze?ticker=${encodeURIComponent(ticker)}&years=${state.years}`;
    let first = true;
    const draw = (d) => {
      const same = !first && d.fetched_at === state.data.fetched_at, typing = !first && res.contains(document.activeElement) && document.activeElement.matches("input, textarea");
      state.data = d;
      if (!state.chat.length || state.chat.ticker !== d.company.ticker) { state.chat = []; state.chat.ticker = d.company.ticker; }
      $("#status").innerHTML = "";
      if (first && !$("#analyze-mode").hidden) history.replaceState(null, "", `#${ticker}`);
      first = false;
      if (!same && !typing && !$("#analyze-mode").hidden) renderResults();   // never redraw under someone's typing
    };
    if (refresh) draw(await api(`${path}&refresh=1`));
    else await fast(path, draw, () => run === analyzeRun);
  } catch (e) { errorBox($("#status"), e.message); }
}

// ---------------------------------------------------------------- results
function renderResults() {
  const d = state.data, s = d.state, c = d.company;
  $("#results").innerHTML = `
    <div class="card">
      <div class="result-head">
        <div><h2>${esc(c.name)} (${esc(c.ticker)})</h2>
          <div class="sub">${esc([c.sector, c.industry].filter(Boolean).join(" · "))} · price as of ${fmtDate(s.date, { month: "short", day: "numeric", year: "numeric" })} · data fetched ${esc(d.fetched_at)}</div></div>
        <div class="row">
          <div class="segmented strategy-toggle" role="radiogroup" aria-label="Strategy">
            <button type="button" data-strategy="bullish">▲ Bullish</button>
            <button type="button" data-strategy="bearish">▼ Bearish</button>
          </div>
          <button class="secondary" id="refresh" title="Download the latest data again">↻ Refresh</button>
          <a class="secondary" style="display:inline-flex;align-items:center;text-decoration:none" href="/api/report.pdf?ticker=${encodeURIComponent(c.ticker)}&years=${state.years}">PDF</a>
        </div>
      </div>
      <div class="tiles">
        ${tile("Price", money(s.price, d.currency))}${tile("YTD", pct(s.ret_ytd), sgn(s.ret_ytd))}${tile("1 month", pct(s.ret_1m), sgn(s.ret_1m))}
        ${tile("From 52w high", pct(s.off_52w_high), sgn(s.off_52w_high))}${tile("RSI (14)", isNum(s.rsi14) ? s.rsi14.toFixed(0) : "–")}
        ${tile(`Beta vs ${d.benchmark}`, isNum(d.beta) ? d.beta.toFixed(2) : "–")}${tile("20d volatility", pct(s.vol_20d, false, 0))}
      </div>
    </div>
    <div id="plan"></div>
    <div class="subtabs" role="tablist">
      ${[["overview", "Overview"], ["seasonality", "Seasonality"], ["years", "Year over year"], ["macro", "Macro & events"], ["peers", "Peers"], ["reliability", "Reliability"], ["ask", "✦ Ask Claude"]]
        .map(([k, l]) => `<button class="subtab ${state.tab === k ? "active" : ""}" data-tab="${k}">${l}</button>`).join("")}
    </div>
    <div id="tab"></div>`;
  $$("#results [data-strategy]").forEach((b) => (b.onclick = () => setStrategy(b.dataset.strategy)));
  $$("#results .subtab").forEach((b) => (b.onclick = () => {
    state.tab = b.dataset.tab;
    $$("#results .subtab").forEach((x) => x.classList.toggle("active", x === b));
    renderTab();
  }));
  $("#refresh").onclick = () => runAnalyze(c.ticker, true);
  setStrategy(state.strategy);
  renderPlan();
  renderTab();
}
const tile = (k, v, cls = "") => `<div class="tile"><div class="k">${esc(k)}</div><div class="v ${cls}">${esc(v)}</div></div>`;

function renderPlan() {
  const p = state.data.plans[state.strategy];
  const toneLabel = { good: "Favorable", bad: "Unfavorable", mixed: "Mixed" }[p.tone];
  const marks = p.checks.map((c) => {
    const [cls, sym] = c.score > 0 ? ["plus", "✓"] : c.score < 0 ? ["minus", "✗"] : ["zero", "·"];
    return `<li><span class="mark ${cls}" aria-label="${cls}">${sym}</span><span><b>${esc(c.label)}</b> — ${esc(c.detail)}</span></li>`;
  }).join("");
  const windows = p.windows.length
    ? p.windows.map((w) => `<span class="window">${fmtDate(w.date)} <span class="${sgn(w.avg_return)}">${pct(w.avg_return)}</span></span>`).join("")
    : `<span class="small">No clear ${state.strategy === "bullish" ? "positive" : "negative"} windows in the next ~90 days.</span>`;
  const [l1, l2, l3, l4] = p.target_labels;
  $("#plan").innerHTML = `
    <div class="card plan ${p.tone}">
      <div class="verdict"><span class="badge ${p.tone}">${toneLabel}</span>${esc(p.strategy === "bullish" ? "Bullish plan" : "Bearish plan")}: ${esc(p.verdict.replace(/^\w+ — /, ""))}</div>
      <div class="plan-grid">
        <div><h3>What supports or works against it</h3><ul class="checks">${marks}</ul></div>
        <div>
          <h3>${esc(p.windows_label)}</h3><div class="windows">${windows}</div>
          <p class="small"><b>Favorable months:</b> ${esc(p.favorable_months.join(", ") || "none")}<br>
          <b>Months to avoid:</b> ${esc(p.avoid_months.join(", ") || "none")}</p>
        </div>
      </div>
      <h3 style="margin-top:12px">Price levels</h3>
      ${table(["Horizon", l1, l2, l3, l4], p.targets.map((t) => [`${t.horizon} trading days`, money(t.target, state.data.currency), money(t.best_case, state.data.currency), money(t.risk_level, state.data.currency), pct(t.chance, false, 0)]))}
    </div>`;
}

function renderTab() {
  destroyCharts();
  const el = $("#tab");
  ({ overview: tabOverview, seasonality: tabSeasonality, years: tabYears, macro: tabMacro, peers: tabPeers, reliability: tabReliability, ask: tabAsk })[state.tab](el, state.data);
}

function tabOverview(el, d) {
  el.innerHTML = `
    <div class="card"><h3>Bottom line</h3><ul class="bullets">${d.summary.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>
    <div class="card"><h3>Outlook: next 10, 20 and 30 trading days</h3>
      <div class="chart-box"><canvas id="fan"></canvas></div>
      ${table(["Horizon", "Expected", "Target", "10–90% range", "Chance up", "Signal", "Seasonal", "Trend", "Macro"],
        d.outlooks.map((o) => [`${o.horizon} days`, pc(o.expected_pct), money(o.target_price, d.currency), `${money(o.low_price, d.currency)} – ${money(o.high_price, d.currency)}`,
          pct(o.prob_up, false, 0), { v: o.signal, cls: o.signal === "Bullish" ? "pos" : o.signal === "Bearish" ? "neg" : "" },
          ...["seasonal", "trend", "macro"].map((k) => (o.components[k] ? pc(o.components[k].expected_pct) : "–"))]))}
      <p class="legend-note">Seasonal / Trend / Macro columns show what each view on its own expects; the outlook blends them 40/30/30.</p>
    </div>
    <div class="card"><h3>${state.strategy === "bullish" ? "When to buy" : "When to trim or hedge"}: past 20-day return when entering on each upcoming date</h3>
      <div class="chart-box short"><canvas id="entry"></canvas></div>
      <p class="legend-note">Solid bars mark the dates highlighted in the plan above. Hover for exact values.</p>
    </div>`;
  fanChart($("#fan"), d);
  entryChart($("#entry"), d);
}

function bizDays(fromIso, n) {
  const out = [], dt = new Date(fromIso + "T00:00:00");
  while (out.length < n) {
    dt.setDate(dt.getDate() + 1);
    if (dt.getDay() % 6) out.push(dt.toISOString().slice(0, 10));
  }
  return out;
}

function fanChart(canvas, d) {
  const n = 126, dates = d.prices.dates.slice(-n), close = d.prices.close.slice(-n);
  const last = close[close.length - 1], o = d.outlooks.reduce((a, b) => (b.horizon > a.horizon ? b : a));
  const H = o.horizon, future = bizDays(dates[dates.length - 1], H);
  const mu = Math.log(o.target_price / last) / H;
  const half = (Math.log(o.high_price / last) - Math.log(o.low_price / last)) / 2 / Math.sqrt(H);
  const pad = Array(n - 1).fill(null);
  const proj = (f) => [last, ...future.map((_, i) => f(i + 1))];
  const s1 = css("--s1");
  chart(canvas, {
    type: "line",
    data: {
      labels: [...dates, ...future],
      datasets: [
        { label: "Price", data: [...close, ...Array(H).fill(null)], borderColor: s1, borderWidth: 2, pointRadius: 0 },
        { label: "10–90% low", data: [...pad, ...proj((t) => last * Math.exp(mu * t - half * Math.sqrt(t)))], borderWidth: 0, pointRadius: 0 },
        { label: "10–90% range", data: [...pad, ...proj((t) => last * Math.exp(mu * t + half * Math.sqrt(t)))], borderWidth: 0, pointRadius: 0, fill: "-1", backgroundColor: s1 + "26" },
        { label: "Expected path", data: [...pad, ...proj((t) => last * Math.exp(mu * t))], borderColor: s1, borderDash: [5, 4], borderWidth: 2,
          pointRadius: (ctx) => (d.outlooks.some((x) => ctx.dataIndex === n - 1 + x.horizon) ? 5 : 0), pointBackgroundColor: s1, pointBorderColor: css("--surface"), pointBorderWidth: 2 },
      ],
    },
    options: {
      interaction: { mode: "index", intersect: false },
      scales: { x: { ticks: dateTicks(7, { month: "short", day: "numeric" }), grid: { display: false } }, y: { ticks: { callback: (v) => axisMoney(v, d.currency) } } },
      plugins: {
        legend: { labels: { filter: (i) => i.text !== "10–90% low" } },
        tooltip: { filter: (i) => i.raw !== null && i.dataset.label !== "10–90% low", callbacks: { label: (c) => `${c.dataset.label}: ${money(c.raw, d.currency)}` } },
      },
    },
  });
}

function entryChart(canvas, d) {
  const p = d.plans[state.strategy], marked = new Set(p.windows.map((w) => w.date));
  const pos = css("--pos"), neg = css("--neg");
  chart(canvas, {
    type: "bar",
    data: {
      labels: d.entry.dates,
      datasets: [{
        label: "Avg 20-day return", data: d.entry.values, borderRadius: 2,
        backgroundColor: d.entry.values.map((v, i) => (v >= 0 ? pos : neg) + (marked.has(d.entry.dates[i]) ? "" : "88")),
      }],
    },
    options: {
      scales: { x: { ticks: dateTicks(8, { month: "short", day: "numeric" }), grid: { display: false } }, y: pctAxis },
      plugins: { legend: { display: false }, tooltip: { callbacks: { title: (i) => fmtDate(i[0].label), label: (c) => `Avg 20-day return: ${pct(c.raw)}` } } },
    },
  });
}

function tabSeasonality(el, d) {
  const g = d.grid;
  el.innerHTML = `
    <div class="card">${heatmap(g.years, g.months, g.values, { title: "Monthly return by year (current month is month-to-date)" })}</div>
    <div class="card"><h3>Average return by month (bars) and median (diamonds)</h3><div class="chart-box"><canvas id="months"></canvas></div></div>
    <div class="grid2">
      <div class="card"><h3>Months ranked best to worst</h3>
        ${table(["Month", "Average", "Median", "Years up", `vs ${d.benchmark}`, "Worst year", "View"],
          [...d.stats].sort((a, b) => (b.score ?? -99) - (a.score ?? -99)).map((m) => [m.month, pc(m.mean), pc(m.median), pct(m.win_rate, false, 0), pc(m.vs_market), pc(m.worst),
            { v: m.view, cls: m.view === "Bullish" ? "pos" : m.view === "Bearish" ? "neg" : "" }]))}</div>
      <div class="card"><h3>Within the month</h3><p class="small">Average daily return by trading day of the month.</p>
        ${table(["Trading days", "Avg daily return", "Days up"], d.weeks.map((w) => [w.window, pc(w.avg_daily_return, true, 3), pct(w.win_rate, false, 0)]))}</div>
    </div>`;
  const pos = css("--pos"), neg = css("--neg");
  chart($("#months"), {
    type: "bar",
    data: {
      labels: d.stats.map((m) => m.month),
      datasets: [
        { label: "Average", data: d.stats.map((m) => m.mean), backgroundColor: d.stats.map((m) => (m.mean >= 0 ? pos : neg)), borderRadius: 4, order: 2 },
        { label: "Median", type: "line", data: d.stats.map((m) => m.median), showLine: false, pointStyle: "rectRot", pointRadius: 6, pointBackgroundColor: css("--ink"), pointBorderColor: css("--surface"), pointBorderWidth: 2, order: 1 },
      ],
    },
    options: {
      scales: { x: { grid: { display: false } }, y: pctAxis },
      plugins: { tooltip: { callbacks: { afterBody: (i) => `Up in ${pct(d.stats[i[0].dataIndex].win_rate, false, 0)} of years`, label: (c) => `${c.dataset.label}: ${pct(c.raw)}` } } },
    },
  });
}

function tabYears(el, d) {
  el.innerHTML = `
    <div class="card"><h3>Year-over-year bull vs bear view</h3>
      <p class="small">Bull = year return ≥ +10%, Bear = ≤ −10%, otherwise Sideways. “Days above 200d avg” shows how much of the year the stock spent in an uptrend.</p>
      ${table(["Year", "Return", "Max drawdown", "Up months", "Days > 200d avg", "Best month", "Worst month", "View"],
        d.yearly.map((y) => [y.year, pc(y.return), pc(y.max_drawdown), y.up_months, pct(y.pct_above_200dma, false, 0), y.best_month, y.worst_month,
          { v: y.view, cls: y.view === "Bull" ? "pos" : y.view === "Bear" ? "neg" : "" }]))}</div>
    <div class="card"><h3>Year-to-date path, each year compared</h3><div class="chart-box"><canvas id="ytd"></canvas></div>
      <p class="legend-note">Gray lines are past years — hover to see which.</p></div>
    <div class="card"><h3>Price with 50- and 200-day averages</h3><div class="chart-box"><canvas id="price"></canvas></div></div>`;

  const cur = Math.max(...d.ytd.years.map((y) => y.year));
  const pts = (days, vals) => days.map((x, i) => ({ x, y: vals[i] }));
  const monthStarts = [1, 32, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335];
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  chart($("#ytd"), {
    type: "line",
    data: {
      datasets: [
        ...d.ytd.years.filter((y) => y.year !== cur).map((y) => ({ label: String(y.year), data: pts(y.days, y.values), borderColor: css("--axis"), borderWidth: 1, pointRadius: 0 })),
        { label: "Average of past years", data: pts(d.ytd.average.days, d.ytd.average.values), borderColor: css("--s2"), borderDash: [5, 4], borderWidth: 2, pointRadius: 0 },
        { label: `${cur} so far`, data: pts(d.ytd.years.find((y) => y.year === cur).days, d.ytd.years.find((y) => y.year === cur).values), borderColor: css("--s1"), borderWidth: 2.5, pointRadius: 0 },
      ],
    },
    options: {
      interaction: { mode: "nearest", intersect: false },
      scales: {
        x: { type: "linear", min: 1, max: 366, grid: { display: false }, afterBuildTicks: (ax) => { ax.ticks = monthStarts.map((value) => ({ value })); },
             ticks: { callback: (v) => names[monthStarts.indexOf(v)] ?? "" } },
        y: pctAxis,
      },
      plugins: {
        legend: { labels: { filter: (i) => !/^\d{4}$/.test(i.text) } },
        tooltip: { callbacks: { title: () => "", label: (c) => `${c.dataset.label}: ${pct(c.raw.y)} (day ${c.raw.x})` } },
      },
    },
  });

  const p = d.prices, earn = new Set(p.earnings);
  chart($("#price"), {
    type: "line",
    data: {
      labels: p.dates,
      datasets: [
        { label: d.company.ticker, data: p.close, borderColor: css("--s1"), borderWidth: 1.6, pointRadius: p.dates.map((x) => (earn.has(x) ? 3 : 0)), pointBackgroundColor: css("--ink-2") },
        { label: "50-day avg", data: p.ma50, borderColor: css("--s2"), borderWidth: 1.2, pointRadius: 0 },
        { label: "200-day avg", data: p.ma200, borderColor: css("--s3"), borderWidth: 1.2, pointRadius: 0 },
      ],
    },
    options: {
      interaction: { mode: "index", intersect: false },
      scales: { x: { ticks: dateTicks(8), grid: { display: false } }, y: { ticks: { callback: (v) => axisMoney(v, d.currency) } } },
      plugins: { tooltip: { callbacks: { title: (i) => fmtDate(i[0].label, { month: "short", day: "numeric", year: "numeric" }) + (earn.has(i[0].label) ? " · earnings" : ""), label: (c) => `${c.dataset.label}: ${money(c.raw, d.currency)}` } } },
    },
  });
}

function tabMacro(el, d) {
  const regimeRows = d.macro_table.map((r) => [r.factor, r.regime, pc(r.avg_month), pct(r.win_rate, false, 0), r.months]);
  const now = Object.entries(d.macro_now).filter(([k]) => k.startsWith("Regime: ")).map(([k, v]) => `${k.slice(8)}|${v}`);
  el.innerHTML = `
    <div class="grid2">
      <div class="card"><h3>Latest readings</h3>${table(["Indicator", "Latest"], Object.entries(d.macro_now))}${d.company.ticker.endsWith(".L") ? `<p class="small">These are US figures. They move London shares too, but the app doesn't use UK inflation or Bank of England rates.</p>` : ""}</div>
      <div class="card"><h3>${esc(d.company.ticker)}'s next-month return under each regime</h3>
        <p class="small">Highlighted rows are today's regimes. Measured at the prior month end, using only data published by then.</p>
        ${table(["Factor", "Regime", "Avg month", "Months up", "Months"], regimeRows, { numFrom: 2, rowClass: (i) => (now.includes(`${d.macro_table[i].factor}|${d.macro_table[i].regime}`) ? "highlight" : "") })}</div>
    </div>
    <div class="card"><h3>${esc(d.company.ticker)} (indexed to 100)</h3><div class="chart-box short"><canvas id="stockidx"></canvas></div>
      <h3 style="margin-top:12px">Inflation and rates (%)</h3><div class="chart-box short"><canvas id="rates"></canvas></div></div>
    <div class="grid2">
      <div class="card"><h3>Moves around key dates</h3><p class="small">Close before → close after the event, compared with a normal 2-day move.</p>
        ${d.events.length ? table(["Event", "Count", "Avg move", "Avg size", "Up", "Normal 2-day size"], d.events.map((e) => [e.event, e.count, pc(e.avg_move), pct(e.avg_abs_move, false), pct(e.up_rate, false, 0), pct(e.typical_abs_2day, false)])) : `<p class="small">No event data.</p>`}</div>
      <div class="card"><h3>Upcoming dates (next 45 days)</h3>
        ${d.upcoming.length ? table(["Date", "Event"], d.upcoming.map((u) => [fmtDate(u.date, { weekday: "short", month: "short", day: "numeric" }), u.event]), { numFrom: 9 }) : `<p class="small">Nothing scheduled.</p>`}</div>
    </div>`;
  const m = d.macro_series;
  chart($("#stockidx"), {
    type: "line",
    data: { labels: m.dates, datasets: [{ label: d.company.ticker, data: m.stock_index, borderColor: css("--s1"), borderWidth: 2, pointRadius: 0, spanGaps: true }] },
    options: { interaction: { mode: "index", intersect: false }, scales: { x: { ticks: dateTicks(8), grid: { display: false } } }, plugins: { legend: { display: false } } },
  });
  chart($("#rates"), {
    type: "line",
    data: {
      labels: m.dates,
      datasets: [["cpi_yoy", "CPI inflation (YoY)", "--s2"], ["fed_funds", "Fed funds rate", "--s3"], ["y10", "10-year yield", "--s7"]]
        .filter(([k]) => m[k]).map(([k, label, color]) => ({ label, data: m[k], borderColor: css(color), borderWidth: 2, pointRadius: 0, spanGaps: true })),
    },
    options: { interaction: { mode: "index", intersect: false }, scales: { x: { ticks: dateTicks(8), grid: { display: false } }, y: pctAxis },
      plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${pct(c.raw, false, 2)}` } } } },
  });
}

function peerTable(peers, highlight, monthLabel) {
  return table(["Ticker", "Name", "YTD", "1M", `Avg ${monthLabel}`, `${monthLabel} up`, "Next month", "Best month", "> 200d", "20d outlook", "Chance up", "Signal"],
    peers.map((p) => [{ v: p.ticker, num: false }, { v: p.name, num: false }, pc(p.ytd), pc(p["1m"]), pc(p.this_month_avg), pct(p.this_month_win, false, 0), pc(p.next_month_avg),
      p.best_month, p.above_200dma ? "Yes" : "No", pc(p.outlook_20d), pct(p.prob_up_20d, false, 0),
      { v: p.signal_20d, cls: p.signal_20d === "Bullish" ? "pos" : p.signal_20d === "Bearish" ? "neg" : "" }]),
    { numFrom: 2, rowClass: (i) => (peers[i].ticker === highlight ? "highlight" : "") });
}

function peerBars(canvas, peers, highlight) {
  const sorted = [...peers].filter((p) => isNum(p.outlook_20d)).sort((a, b) => b.outlook_20d - a.outlook_20d);
  const pos = css("--pos"), neg = css("--neg");
  canvas.parentElement.style.height = `${Math.max(220, sorted.length * 26 + 60)}px`;
  chart(canvas, {
    type: "bar",
    data: {
      labels: sorted.map((p) => p.ticker),
      datasets: [{ label: "20-day expected return", data: sorted.map((p) => p.outlook_20d), borderRadius: 4,
        backgroundColor: sorted.map((p) => (p.outlook_20d >= 0 ? pos : neg)), borderColor: sorted.map((p) => (p.ticker === highlight ? css("--ink") : "transparent")), borderWidth: 2 }],
    },
    options: { indexAxis: "y", scales: { x: pctAxis, y: { grid: { display: false } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `20-day expected: ${pct(c.raw)} · ${sorted[c.dataIndex].signal_20d}` } } } },
  });
}

const thisMonth = () => new Date().toLocaleDateString("en-US", { month: "short" });

function tabPeers(el, d) {
  el.innerHTML = `
    <div class="card"><h3>Mag 7 and related stocks (refreshed with this analysis)</h3>${peerTable(d.peers, d.company.ticker, thisMonth())}</div>
    <div class="card"><h3>20-trading-day expected return</h3><div class="chart-box"><canvas id="peerbars"></canvas></div></div>`;
  peerBars($("#peerbars"), d.peers, d.company.ticker);
}

function tabReliability(el, d) {
  el.innerHTML = `
    <div class="card"><h3>Walk-forward backtest</h3>
      <p class="small">The outlook was re-run every 10 trading days using only data available at the time. Compare its hit rate with simply assuming the stock goes up.</p>
      ${d.backtest.length ? table(["Horizon", "Tests", "Direction right", "“Always up” right", "Bull/Bear calls", "Calls right", "Avg error"],
        d.backtest.map((b) => [b.horizon, b.tests, pct(b.direction_hit_rate, false, 0), pct(b.always_up_hit_rate, false, 0), b.signal_calls, pct(b.signal_hit_rate, false, 0), `${b.mean_abs_error_pct.toFixed(1)} pts`])) : `<p class="small">Not enough history for a backtest.</p>`}
      ${d.backtest_verdict ? `<p style="margin-top:10px">${esc(d.backtest_verdict)}</p>` : ""}</div>
    <div class="card"><h3>Method</h3>
      <p><b>Seasonality:</b> monthly returns from adjusted closes. Months are ranked by the average of mean and median return. Bullish = up in ≥60% of years with a positive score; Bearish = up in ≤40% with a negative score.</p>
      <p><b>Outlook:</b> forward returns from three views — the same calendar window (±3 trading days) in prior years, periods on the same side of the 200-day average, and periods in the same macro regime (inflation trend, Fed direction, yield curve, VIX). Each view is shrunk toward the stock's overall average based on sample size, then blended 40/30/30.</p>
      <p><b>Strategy plan:</b> scores the 20-day outlook, trend, this month's seasonality and RSI from the point of view of the chosen strategy (+1 supportive, −1 against, ±0.5 for RSI extremes). Score ≥ 2 = favorable, ≤ −1 = unfavorable.</p>
      <p class="small">Educational analysis only, not investment advice. A few years of history means only a few samples per month.</p></div>`;
}

// ---------------------------------------------------------------- ask Claude
const ASK_EXAMPLES = (t) => [`Is now a good time to buy ${t}, based on this data?`, `Why is ${t}'s best month the best?`,
  "How reliable is the 20-day outlook?", "What would change the picture over the next month?"];

/** Minimal, safe Markdown: escape everything, then allow **bold**, `code`, bullets and paragraphs. */
function md(text) {
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
  return text.split(/\n{2,}/).map((block) => {
    const lines = block.split("\n");
    if (lines.every((l) => /^\s*([-*•]|\d+\.)\s+/.test(l))) {
      return `<ul>${lines.map((l) => `<li>${inline(l.replace(/^\s*([-*•]|\d+\.)\s+/, ""))}</li>`).join("")}</ul>`;
    }
    return `<p>${lines.map(inline).join("<br>")}</p>`;
  }).join("");
}

function tabAsk(el, d) {
  const t = d.company.ticker;
  el.innerHTML = `
    <div class="card chat">
      <h3>Ask Claude about ${esc(d.company.name)} (${esc(t)})</h3>
      <p class="small">Claude sees everything in this analysis (seasonality, outlook, plans, macro, peers, backtest) as of ${esc(d.fetched_at)}. Educational only, not investment advice.</p>
      <div id="chat-log" class="chat-log"></div>
      <div class="quick" id="chat-examples">${ASK_EXAMPLES(t).map((q) => `<button type="button" class="chip">${esc(q)}</button>`).join("")}</div>
      <form id="chat-form" class="chat-form" autocomplete="off">
        <textarea id="chat-q" rows="2" maxlength="2000" placeholder="Ask anything about ${esc(t)}… (Enter to send, Shift+Enter for a new line)"></textarea>
        <div class="row"><button class="primary" type="submit" id="chat-send">Ask</button>
          <button class="secondary" type="button" id="chat-clear">Clear chat</button></div>
      </form>
    </div>`;
  renderChat();
  $$("#chat-examples .chip").forEach((b) => (b.onclick = () => sendQuestion(b.textContent)));
  $("#chat-form").onsubmit = (e) => { e.preventDefault(); sendQuestion($("#chat-q").value); };
  $("#chat-q").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendQuestion($("#chat-q").value); } };
  $("#chat-clear").onclick = () => { if (!state.chat.busy) { state.chat.length = 0; renderChat(); } };
}

function renderChat() {
  const log = $("#chat-log");
  if (!log) return;  // user switched tabs; the answer keeps streaming into state.chat
  log.innerHTML = state.chat.length ? state.chat.map((m) => `<div class="msg ${m.role}">${
    m.role === "user" ? esc(m.content).replace(/\n/g, "<br>")
      : m.content ? md(m.content) : `<span class="small"><span class="spinner inline"></span>Claude is thinking…</span>`}</div>`).join("")
    : `<p class="small">No questions yet. Try one of the examples below.</p>`;
  log.scrollTop = log.scrollHeight;
  $("#chat-examples").hidden = state.chat.length > 0;
  $("#chat-send").disabled = !!state.chat.busy;
}

async function sendQuestion(text) {
  const question = text.trim();
  if (!question || state.chat.busy) return;
  const chat = state.chat, d = state.data;
  const history = chat.filter((m) => m.content && !m.error).map(({ role, content }) => ({ role, content }));
  const answer = { role: "assistant", content: "" };
  chat.push({ role: "user", content: question }, answer);
  chat.busy = true;
  if ($("#chat-q")) $("#chat-q").value = "";
  renderChat();
  try {
    const res = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ticker: d.company.ticker, years: state.years, question, history }) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`);
    const reader = res.body.getReader(), decoder = new TextDecoder();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      answer.content += decoder.decode(value, { stream: true });
      if (state.chat === chat) renderChat();
    }
    if (answer.content.startsWith("⚠️")) answer.error = true;
  } catch (e) {
    answer.content = `⚠️ ${e.message}`;
    answer.error = true;
  }
  if (!answer.content) { answer.content = "⚠️ Empty answer. Try asking again."; answer.error = true; }
  chat.busy = false;
  if (state.chat === chat) renderChat();
}

// ---------------------------------------------------------------- scan
let scanRun = 0;
async function runScan(refresh = $("#scan-refresh").checked) {
  const group = $("#group").value;
  destroyCharts();
  $("#scan-results").innerHTML = "";
  loading($("#scan-status"), "Downloading fresh prices for the group, plus CPI and rates…");
  try {
    const path = `/api/scan?group=${group}&years=${state.years}`, run = ++scanRun;
    if (refresh) drawScan(await api(`${path}&refresh=1`));
    else await fast(path, drawScan, () => run === scanRun && !$("#scan-mode").hidden);
  } catch (e) { errorBox($("#scan-status"), e.message); }
}
function drawScan(s) {
  const out = $("#scan-results");
  destroyCharts();
  $("#scan-status").innerHTML = "";
  const cur = thisMonth(), mi = s.months.indexOf(cur), ni = (mi + 1) % 12;
  const top = (j) => s.tickers.map((t, i) => [t, s.avg[i][j], s.win[i][j]]).filter((x) => isNum(x[1])).sort((a, b) => b[1] - a[1]).slice(0, 5)
    .map(([t, v, w]) => `${t} (${pct(v)}, up ${pct(w, false, 0)} of years)`).join(", ");
  out.innerHTML = `
    <div class="card"><div class="sub">Data fetched ${esc(s.fetched_at)}</div>
      <ul class="bullets" style="margin-top:8px"><li><b>Historically strongest in ${s.months[mi]}:</b> ${esc(top(mi))}</li>
      <li><b>Historically strongest in ${s.months[ni]}:</b> ${esc(top(ni))}</li></ul></div>
    <div class="card">${heatmap(s.tickers, s.months, s.avg, { title: "Average monthly return by ticker" })}</div>
    <div class="card">${heatmap(s.tickers, s.months, s.win, { title: "Share of years each month was up (green = usually up, red = usually down)", center: 50, fmt: (v) => pct(v, false, 0) })}</div>
    <div class="card"><h3>Current snapshot and 20-day outlook</h3>${peerTable([...s.peers].sort((a, b) => (b.outlook_20d ?? -99) - (a.outlook_20d ?? -99)), null, cur)}</div>
    <div class="card"><h3>20-trading-day expected return</h3><div class="chart-box"><canvas id="scanbars"></canvas></div></div>
    <div class="grid2">
      <div class="card"><h3>Macro backdrop</h3>${table(["Indicator", "Latest"], Object.entries(s.macro_now))}</div>
      <div class="card"><h3>Upcoming dates</h3>${table(["Date", "Event"], s.upcoming.map((u) => [fmtDate(u.date, { weekday: "short", month: "short", day: "numeric" }), u.event]), { numFrom: 9 })}</div>
    </div>`;
  peerBars($("#scanbars"), s.peers, null);
}

// ---------------------------------------------------------------- stock picks + Trading 212 paper account
const TONE = { good: "Favorable", bad: "Unfavorable", mixed: "Mixed" };
const ccy = (v, code) => (isNum(v) ? `${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${code || ""}`.trim() : "–");
// The budget is in dollars, or pounds for a stock quoted in pence.
const sharesFor = (budget, price, c) => (budget > 0 && price > 0 ? Math.floor((budget / (isPence(c) ? price / 100 : price)) * 100) / 100 : 0);
const budgetSign = () => (pickMarket() === "uk" ? "£" : "$");
const budget = () => parseFloat($("#budget").value) || 0;

async function loadAccount() {
  const el = $("#account");
  try {
    state.account = await api("/api/t212/account");
    renderAccount();
  } catch (e) { state.account = null; errorBox(el, e.message); }
}

function renderAccount() {
  const a = state.account, el = $("#account");
  if (!a.configured) {
    el.innerHTML = `<div class="card"><h3>Trading 212 paper account: not connected</h3>
      <p class="small">Picks still work, but without your Trading 212 instrument list or paper orders. In the Trading 212 app switch to
      <b>Practice</b>, open Settings → API (Beta), generate a key, then restart the server with
      <code>T212_API_KEY</code> and <code>T212_API_SECRET</code> set.</p></div>`;
    return;
  }
  const s = a.summary || {}, cur = s.currency, cash = s.cash || {}, inv = s.investments || {};
  const positions = a.positions.map((p) => {
    const pick = state.picks?.picks.find((x) => x.ticker === p.symbol), w = p.walletImpact || {};
    return [{ v: p.symbol || p.instrument?.ticker, num: false }, { v: p.instrument?.name, num: false }, p.quantity,
      money(p.averagePricePaid, p.instrument?.currency), money(p.currentPrice, p.instrument?.currency), { v: ccy(w.unrealizedProfitLoss, w.currency), cls: sgn(w.unrealizedProfitLoss) },
      pick ? { html: `<span class="badge ${pick.tone}">${TONE[pick.tone]}</span>`, num: false } : { v: "–", num: false },
      { html: `<button class="secondary sm" data-sell="${esc(p.symbol)}" data-qty="${p.quantityAvailableForTrading ?? p.quantity}">Sell all</button>`, num: false }];
  });
  const orders = a.orders.map((o) => [{ v: o.instrument?.ticker || o.ticker, num: false }, { v: o.side || (o.quantity > 0 ? "BUY" : "SELL"), num: false },
    { v: o.type || "", num: false }, Math.abs(o.quantity ?? 0), isNum(o.limitPrice) ? money(o.limitPrice) : "–", { v: o.status, num: false },
    { html: `<button class="secondary sm" data-cancel="${o.id}">Cancel</button>`, num: false }]);
  el.innerHTML = `<div class="card">
    <div class="result-head"><div><h2>Trading 212 paper account <span class="badge mixed">Practice · demo</span></h2>
      <div class="sub">Account ${esc(s.id ?? "")} · not real money</div></div>
      <button class="secondary" id="acct-refresh">↻ Refresh account</button></div>
    ${a.summary_error ? `<p class="small neg" style="margin-top:10px">Cash and totals unavailable: ${esc(a.summary_error)}</p>`
      : `<div class="tiles">${tile("Total value", ccy(s.totalValue, cur))}${tile("Cash to trade", ccy(cash.availableToTrade, cur))}
      ${tile("Invested", ccy(inv.totalCost, cur))}${tile("Unrealized P/L", ccy(inv.unrealizedProfitLoss, cur), sgn(inv.unrealizedProfitLoss))}
      ${tile("Realized P/L", ccy(inv.realizedProfitLoss, cur), sgn(inv.realizedProfitLoss))}</div>`}
    ${a.limits ? `<p class="small" style="margin-top:10px">Order limits: largest buy ${a.limits.limits.max_order ? ccy(a.limits.limits.max_order, cur) : "no limit"} ·
      no stock over ${a.limits.limits.max_position_pct || "–"}% · keep ${a.limits.limits.cash_buffer_pct}% cash ·
      ${a.limits.limits.max_orders_per_day ? `${a.limits.today} of ${a.limits.limits.max_orders_per_day} buys used today` : "no daily limit"}
      ${a.limits.limits.one_buy_per_day ? " · one buy per stock per day" : ""} · <a href="/settings">change</a></p>` : ""}
    <h3 style="margin-top:14px">Positions</h3>
    ${positions.length ? table(["Ticker", "Name", "Shares", "Avg paid", "Price", "Unrealized P/L", "Analysis now", ""], positions, { numFrom: 2 })
      : `<p class="small">No paper positions yet.</p>`}
    ${orders.length ? `<h3 style="margin-top:14px">Pending orders</h3>${table(["Instrument", "Side", "Type", "Shares", "Limit", "Status", ""], orders, { numFrom: 3 })}` : ""}
    </div>`;
  $("#acct-refresh").onclick = loadAccount;
  $$("[data-sell]", el).forEach((b) => (b.onclick = () => placeOrder(b.dataset.sell, -parseFloat(b.dataset.qty), b)));
  $$("[data-cancel]", el).forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api(`/api/t212/orders/${b.dataset.cancel}`, { method: "DELETE" }); toast("Order cancelled"); }
    catch (e) { toast(e.message, true); }
    setTimeout(loadAccount, 1200);
  }));
}

async function placeOrder(ticker, quantity, btn, { confirmFirst = true } = {}) {
  const side = quantity > 0 ? "Buy" : "Sell";
  if (confirmFirst && !confirm(`${side} ${Math.abs(quantity)} shares of ${ticker} at market in your Trading 212 PAPER account?\n\nIf the market is closed, the order is queued for the open.`)) return false;
  if (btn) btn.disabled = true;
  try {
    await api("/api/t212/order", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticker, quantity }) });
    toast(`Paper ${side.toLowerCase()} order placed: ${Math.abs(quantity)} ${ticker}`);
    return true;
  } catch (e) {
    toast(`${ticker}: ${e.message}`, true);
    if (btn) btn.disabled = false;
    return false;
  } finally { setTimeout(loadAccount, 1500); }
}

function toast(msg, bad = false) {
  const el = document.createElement("div");
  el.className = `toast ${bad ? "bad" : ""}`;
  el.textContent = msg;
  el.style.bottom = `${16 + $$(".toast").length * 56}px`;
  document.body.append(el);
  setTimeout(() => el.remove(), bad ? 7000 : 4000);
}

// ---------------------------------------------------------------- picks search: check one stock, keep your own list
const PICK_VERDICT = { good: "conditions support buying now.", bad: "wait for the trend or seasonality to turn.",
  mixed: "no strong edge; scale in over a few weeks rather than all at once." };
const pickOrder = (a, b) => (b.score - a.score) || ((b.expected_20d ?? -99) - (a.expected_20d ?? -99)) || ((b.prob_up_20d ?? 0) - (a.prob_up_20d ?? 0));

// Two pick styles, both scored by the server for every stock. "dip" rows carry their own score/tone/checks in p.dip.
const PICK_STYLES = {
  strength: { name: "Buy strength", checks: "Outlook · Trend · Month · RSI", favorable: "score ≥ 2",
    hint: "Stocks already rising: a bullish 20-day outlook, an uptrend, a strong month and RSI not overbought. The same checks as the Bullish plan.",
    note: "Same four checks as the Bullish plan." },
  dip: { name: "Buy the dip", checks: "Trend · Pullback · RSI · Month · SEC", favorable: "uptrend + 5–20% pullback + score ≥ 2.5, no SEC red flags",
    hint: "Stocks still above their 200-day average that have pulled back 5–20% from their 3-month high, best when RSI is low or the month is usually strong. Stocks below their 200-day average are excluded: those are falling, not dipping. For companies, the latest SEC filings must not show a shrinking business or a red-flag 8-K (needs your SEC contact in Settings).",
    note: "Buy the dip: a pullback inside a long-term uptrend." },
};
const DIP_VERDICT = { good: "a pullback in a long-term uptrend, with RSI or seasonality on its side.",
  bad: "it's below its 200-day average: a falling stock, not a dip.",
  mixed: "no proper dip right now (or nothing else agrees); wait for a 5–20% pullback." };
const TONE_RANK = { good: 2, mixed: 1, bad: 0 };
const pickMarket = () => state.pickMarket || "us";
const picksUrl = (refresh) => `/api/picks?years=${state.years}&market=${pickMarket()}${refresh ? "&refresh=1" : ""}`;
const pickStyle = () => state.pickStyle || "strength";
const styled = (p) => (pickStyle() === "dip" && p.dip ? { ...p, ...p.dip } : p);
const styledOrder = (a, b) => (pickStyle() === "dip" ? (TONE_RANK[b.tone] - TONE_RANK[a.tone]) : 0) || pickOrder(a, b);
const styledPicks = () => (state.picks ? state.picks.picks.map(styled).sort(styledOrder) : []);
function setPickStyle(style) {
  state.pickStyle = style; save("pickStyle", style);
  $$("#picks-form [data-style]").forEach((b) => { b.classList.toggle("active", b.dataset.style === style); b.setAttribute("aria-checked", b.dataset.style === style); });
  $("#picks-hint").innerHTML = `${esc(PICK_STYLES[style].hint)} Ranks ~60 large caps plus your paper holdings and your own tickers, keeping only stocks tradable on Trading 212. Orders go to your Trading 212 <b>Practice (paper) account only</b>.`;
  if (state.picks) renderPicks();
  if (state.pickCheck) renderPickCheck();
}

// Your list lives on the server (cache/my_picks.json), so the dashboard and the desktop widget share it.
const myPicks = () => state.mine || [];
function setMyPicks(list) { state.mine = list; renderMyPicks(); }

async function loadMyPicks() {
  try {
    setMyPicks((await api("/api/picks/mine")).tickers);
    // Lists saved in this browser by the earlier version move to the server once.
    let old = [];
    try { old = JSON.parse(load("myPicks", "[]")); } catch { /* ignore */ }
    if (Array.isArray(old) && old.length) {
      for (const t of old) if (typeof t === "string" && !myPicks().includes(t)) {
        try { setMyPicks((await postJSON("/api/picks/mine", { ticker: t, years: state.years })).tickers); } catch { /* skip bad ones */ }
      }
      try { localStorage.removeItem("myPicks"); } catch { /* ignore */ }
    }
  } catch { renderMyPicks(); }
}

/** Re-read the ranking after the list changed: the server has already merged the change in, so this is instant. */
async function reloadPicks() {
  if (!state.picks) return;
  try { state.picks = await api(picksUrl()); renderPicks(); } catch { /* keep the old table */ }
}

function renderMyPicks() {
  const list = myPicks();
  $("#my-picks").innerHTML = list.length
    ? `<span class="small">Your tickers (included in every “Find picks”):</span>` + list.map((t) => `<span class="chip mine">
        <button type="button" class="link" data-check="${esc(t)}" title="Check ${esc(t)}">${esc(t)}</button>
        <button type="button" class="link x" data-unpick="${esc(t)}" title="Remove ${esc(t)} from your list" aria-label="Remove ${esc(t)}">×</button></span>`).join("")
    : `<span class="small">Search a stock to see its verdict, then add it to your list so it's ranked with the picks.</span>`;
  $$("[data-check]", $("#my-picks")).forEach((b) => (b.onclick = () => checkPick(b.dataset.check)));
  $$("[data-unpick]", $("#my-picks")).forEach((b) => (b.onclick = () => removeMyPick(b.dataset.unpick)));
}

async function searchPick(q) {
  const el = $("#pick-search");
  loading(el, `Looking up “${q}”…`);
  try {
    const { match, alternatives } = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
    if (match) return checkPick(match.ticker, alternatives);
    el.innerHTML = alternatives.length
      ? `<div class="card confirm-card"><h3>Pick the company you meant</h3><div class="alt-list">${altButtons(alternatives)}</div></div>`
      : `<div class="card error">No stocks found for “${esc(q)}”.</div>`;
    $$(".alt", el).forEach((b) => (b.onclick = () => checkPick(b.dataset.ticker)));
  } catch (e) { errorBox(el, e.message); }
}
const altButtons = (alts) => alts.map((c) => `<button type="button" class="alt" data-ticker="${esc(c.ticker)}"><b>${esc(c.ticker)}</b> ${esc(c.name)} <span class="small">${esc(c.quote_type || "")}</span></button>`).join("");

async function checkPick(ticker, alternatives = []) {
  const el = $("#pick-search");
  loading(el, `Scoring ${ticker} on its 20-day outlook, trend, seasonality and RSI… about 5 seconds.`);
  try {
    state.pickCheck = { row: await api(`/api/picks/check?ticker=${encodeURIComponent(ticker)}&years=${state.years}`), alternatives };
    renderPickCheck();
  } catch (e) { errorBox(el, `${ticker}: ${e.message}`); }
}

function renderPickCheck() {
  const { alternatives } = state.pickCheck, p = styled(state.pickCheck.row), el = $("#pick-search"), st = PICK_STYLES[pickStyle()];
  const live = p.t212.configured && !p.t212.error, qty = sharesFor(budget(), p.price, p.currency), mine = myPicks().includes(p.ticker);
  const others = state.picks ? styledPicks().filter((x) => x.ticker !== p.ticker) : null;
  const rank = others ? others.filter((x) => styledOrder(x, p) < 0).length + 1 : null;
  const verdict = pickStyle() === "dip" ? DIP_VERDICT : PICK_VERDICT;
  const checks = p.checks.map((c) => {
    const [cls, sym] = c.score > 0 ? ["plus", "✓"] : c.score < 0 ? ["minus", "✗"] : ["zero", "·"];
    return `<li><span class="mark ${cls}" aria-label="${cls}">${sym}</span><span><b>${esc(c.label)}</b> — ${esc(c.detail)}</span></li>`;
  }).join("");
  const tradable = p.tradable === false ? `<p class="small neg">Not tradable on your Trading 212 account, so “Find picks” will skip it and paper orders are off.</p>` : "";
  el.innerHTML = `<div class="card plan ${p.tone}">
    <div class="result-head"><div>
        <div class="verdict"><span class="badge ${p.tone}">${TONE[p.tone]}</span>${esc(p.ticker)} · ${esc(p.name)}</div>
        <div class="sub">${esc(st.name)}? ${TONE[p.tone]}: ${esc(verdict[p.tone])} Score ${p.score.toFixed(1)} (favorable: ${esc(st.favorable)})
          ${rank ? ` · would rank #${rank} of ${others.length + 1} in the current picks` : ""} · data ${esc(p.fetched_at)}</div></div>
      <div class="row">
        ${mine ? `<span class="small">✓ In your list</span>` : `<button class="primary" id="pick-add">＋ Add to my list</button>`}
        ${live && p.t212_ticker ? `<button class="secondary" id="pick-buy" ${qty > 0 ? "" : "disabled"}>Paper buy ${qty}</button>` : ""}
        <button class="secondary" id="pick-close" aria-label="Close">✕</button></div></div>
    <div class="tiles">${tile("Price", money(p.price, p.currency))}${tile("20d expected", pct(p.expected_20d), sgn(p.expected_20d))}
      ${tile("Chance up (20d)", pct(p.prob_up_20d, false, 0))}${tile("20d target", money(p.target_20d, p.currency))}
      ${tile("Risk (10th pct)", money(p.risk_20d, p.currency))}${tile("YTD", pct(p.ytd), sgn(p.ytd))}${tile("Off 3-month high", pct(p.off_3m_high), sgn(p.off_3m_high))}</div>
    <div class="plan-grid" style="margin-top:12px">
      <div><h3>What supports or works against it</h3><ul class="checks">${checks}</ul></div>
      <div><h3>Timing</h3><p class="small"><b>Best entry in the next 45 days:</b> ${p.best_entry ? `${fmtDate(p.best_entry)} (${pct(p.best_entry_return)} avg after)` : "none clear"}<br>
        <b>Strongest months:</b> ${esc(p.best_months.join(", ") || "–")}<br><b>Trend:</b> ${esc(p.trend)}${p.held ? `<br><b>You hold:</b> ${p.held} shares` : ""}</p>
        ${tradable}</div></div>
    ${fundamentalsHtml(p.fundamentals)}
    ${alternatives.length ? `<details style="margin-top:10px"><summary class="small">Not the stock you meant?</summary><div class="alt-list">${altButtons(alternatives)}</div></details>` : ""}
    <p class="legend-note">${esc(st.note)} Switch the style above the search to see the other verdict. Five years gives only five samples per month: treat this as one input, not advice.</p></div>`;
  $("#pick-close").onclick = () => { el.innerHTML = ""; state.pickCheck = null; };
  $$(".alt", el).forEach((b) => (b.onclick = () => checkPick(b.dataset.ticker)));
  const add = $("#pick-add");
  if (add) add.onclick = () => addMyPick(p);
  const buy = $("#pick-buy");
  if (buy) buy.onclick = () => placeOrder(p.ticker, qty, buy);
}

/** The company's SEC numbers and recent 8-Ks under a pick (sec_data.fundamentals). `list` false: without the 8-Ks. */
function fundamentalsHtml(f, list = true) {
  if (!f) return "";
  if (f.status !== "ok") return `<p class="small" style="margin-top:10px"><b>SEC filings:</b> ${esc(f.note || "not available")}${f.rns ? ` <a href="${esc(f.rns)}" target="_blank" rel="noopener">RNS announcements ↗</a>` : ""}
    ${f.status === "no_contact" ? ` <a href="/settings">Open Settings</a>` : ""}</p>`;
  const flags = f.red_flags.map((x) => `<li class="neg"><b>${esc(x.flag)}</b> · 8-K filed ${esc(x.filed)} · <a href="${esc(x.url)}" target="_blank" rel="noopener">read it ↗</a></li>`).join("");
  const recent = f.filings.filter((x) => !x.red_flags.length).slice(0, 4).map((x) =>
    `<li>${esc(x.filed)} · ${esc(x.form)} ${esc((x.notable.length ? x.notable : x.items).join(", ") || "")} · <a href="${esc(x.url)}" target="_blank" rel="noopener">↗</a></li>`).join("");
  const om = isNum(f.operating_margin) ? `${f.operating_margin.toFixed(1)}%${isNum(f.operating_margin_year_ago) ? ` (${(f.operating_margin - f.operating_margin_year_ago) > 0 ? "+" : ""}${(f.operating_margin - f.operating_margin_year_ago).toFixed(1)} pts)` : ""}` : "–";
  return `<div style="margin-top:12px"><h3>${list ? "Company filings (SEC)" : "Latest quarter"} <span class="sub">${list ? `${esc(f.name || "")} · ` : ""}quarter to ${esc(f.period_end || "–")}${f.derived ? " (derived)" : ""}</span></h3>
    <div class="tiles">${tile("Revenue vs a year ago", pct(f.revenue_yoy), sgn(f.revenue_yoy))}${tile("EPS vs a year ago", pct(f.eps_yoy), sgn(f.eps_yoy))}
      ${tile("Operating margin", om)}${tile("Diluted EPS", isNum(f.eps) ? f.eps.toFixed(2) : "–")}</div>
    ${flags ? `<p class="small neg" style="margin:8px 0 2px"><b>Red flags in the last 120 days</b></p><ul class="small">${flags}</ul>` : ""}
    ${recent && list ? `<p class="small" style="margin:8px 0 2px">Recent 8-Ks</p><ul class="small">${recent}</ul>` : ""}
    <p class="legend-note">${esc(f.source)}. Read straight from the company's filings; numbers can trail a just-filed report.</p></div>`;
}

async function addMyPick(row) {
  try { setMyPicks((await postJSON("/api/picks/mine", { ticker: row.ticker, years: state.years })).tickers); }
  catch (e) { return toast(e.message, true); }
  await reloadPicks();
  toast(`${row.ticker} added to your list${state.picks ? " and the picks table" : ""}`);
  renderPickCheck();
}

async function removeMyPick(ticker) {
  try { setMyPicks((await api(`/api/picks/mine/${encodeURIComponent(ticker)}`, { method: "DELETE" })).tickers); }
  catch (e) { return toast(e.message, true); }
  await reloadPicks();
  if (state.pickCheck?.row.ticker === ticker) renderPickCheck();
}

/** US or UK stocks in the ranking, the backtest and the budget's currency. A ranking on screen is redone. */
function setPickMarket(m) {
  const changed = m !== pickMarket();
  state.pickMarket = m;
  save("pickMarket", m);
  $$("[data-market]").forEach((b) => { b.classList.toggle("active", b.dataset.market === m); b.setAttribute("aria-checked", b.dataset.market === m); });
  $("label[for=budget]").textContent = `Paper budget per pick (${budgetSign()})`;
  if (!changed) return;
  $("#picks-bt-out").innerHTML = "";
  if (state.picks) { state.picks = null; runPicks(); }
}

async function runPicks() {
  const refresh = $("#picks-refresh").checked;
  $("#picks-results").innerHTML = "";
  const market = pickMarket();
  loading($("#picks-status"), "Scoring ~60 stocks on seasonality, trend, macro and momentum… a few seconds.");
  try {
    // The last saved ranking first. Its prices and holdings can be old, so nothing can be bought until the live one is in.
    const draw = (d, saved) => { state.picks = { ...d, saved }; $("#picks-status").innerHTML = ""; renderPicks(); };
    if (!refresh) {
      const d = await api(`${picksUrl()}&fast=1`).catch(() => null);
      if (market !== pickMarket()) return;
      if (d) draw(d, true);
    }
    const live = await api(picksUrl(refresh));  // includes your saved list
    if (market !== pickMarket()) return;      // switched meanwhile: the newer request draws the table
    draw(live, false);
    if (state.account?.configured) renderAccount();
  } catch (e) { errorBox($("#picks-status"), e.message); }
}

function renderPicks() {
  const d = state.picks, live = d.t212.configured && !d.t212.error && !d.saved, list = styledPicks(), st = PICK_STYLES[pickStyle()];
  const fav = list.filter((p) => p.tone === "good"), toBuy = fav.filter((p) => !p.held).slice(0, 5);
  const marks = (p) => p.checks.map((c) => {
    const [cls, sym] = c.score > 0 ? ["plus", "✓"] : c.score < 0 ? ["minus", "✗"] : ["zero", "·"];
    return `<span class="mark ${cls}" title="${esc(`${c.label}: ${c.detail}`)}">${sym}</span>`;
  }).join("");
  const rows = list.map((p, i) => {
    const qty = sharesFor(budget(), p.price, p.currency);
    return [i + 1, { html: `${esc(p.ticker)}${p.mine ? ` <span class="tag mine" title="From your list">★</span>` : ""}`, num: false }, { v: p.name, num: false }, { html: `<span class="badge ${p.tone}">${TONE[p.tone]}</span>`, num: false },
      p.score.toFixed(1), { html: `<span class="marks">${marks(p)}</span>`, num: false }, money(p.price, p.currency), pc(p.expected_20d), pct(p.prob_up_20d, false, 0),
      money(p.target_20d, p.currency), money(p.risk_20d, p.currency), { v: p.trend, num: false }, pc(p.off_3m_high), isNum(p.rsi14) ? p.rsi14.toFixed(0) : "–",
      p.best_entry ? `${fmtDate(p.best_entry)} (${pct(p.best_entry_return)})` : "–", p.held ? `${p.held} sh` : "",
      live && p.t212_ticker ? { html: `<button class="${p.tone === "good" ? "primary sm" : "secondary sm"}" data-buy="${esc(p.ticker)}" data-qty="${qty}" ${qty > 0 ? "" : "disabled"}>Paper buy ${qty}</button>`, num: false } : ""];
  });
  const skipped = d.t212.skipped?.length ? `<p class="small">Not tradable on your Trading 212 account, so skipped: ${esc(d.t212.skipped.join(", "))}</p>` : "";
  const note = d.t212.error ? `<div class="card error">Trading 212: ${esc(d.t212.error)}. Showing picks without availability check.</div>`
    : !d.t212.configured ? `<p class="small">Trading 212 not connected: picks are not filtered by availability and orders are disabled.</p>` : "";
  $("#picks-results").innerHTML = `${note}
    <div class="card"><div class="result-head"><div><h2>${esc(st.name)}: ${fav.length} of ${list.length} favorable now</h2>
        <div class="sub">Data fetched ${esc(d.fetched_at)}${d.saved ? " · updating…" : ""} · favorable = ${esc(st.favorable)}</div></div>
        ${live && toBuy.length ? `<button class="primary" id="buy-all">Paper buy top ${toBuy.length} (~${budgetSign()}${budget().toLocaleString()} each)</button>` : ""}</div>
      ${fav.length ? `<div class="windows" style="margin-top:10px">${fav.slice(0, 10).map((p) => `<span class="window"><b>${esc(p.ticker)}</b> <span class="${sgn(p.expected_20d)}">${pct(p.expected_20d)}</span> · ${pct(p.prob_up_20d, false, 0)} up</span>`).join("")}</div>`
        : `<p class="small" style="margin-top:8px">${pickStyle() === "dip" ? "No stock in an uptrend has a proper dip right now; the closest are at the top below." : "Nothing scores as favorable right now; the best-ranked names below are the closest."}</p>`}
      ${skipped}</div>
    <div class="card"><h3>All candidates, best first</h3>
      ${table(["#", "Ticker", "Name", "Verdict", "Score", st.checks, "Price", "20d expected", "Chance up", "20d target", "Risk (10th pct)", "Trend", "Off 3m high", "RSI", "Best entry (45d)", "Held", ""],
        rows, { numFrom: 4, rowClass: (i) => (list[i].tone === "good" ? "fav" : "") })}
      <p class="legend-note">★ = from your list. Hover the ✓ ✗ · marks to see each check. Share counts use your budget per pick ÷ latest price, rounded down to 0.01 shares.
        Market orders placed while the ${d.market === "uk" ? "London" : "US"} market is closed are queued for the open.</p></div>
    <div class="card"><h3>Macro backdrop</h3>${table(["Indicator", "Latest"], Object.entries(d.macro_now))}</div>`;
  $$("[data-buy]").forEach((b) => (b.onclick = () => placeOrder(b.dataset.buy, parseFloat(b.dataset.qty), b)));
  const all = $("#buy-all");
  if (all) all.onclick = async () => {
    const list = toBuy.map((p) => [p.ticker, sharesFor(budget(), p.price, p.currency)]).filter(([, q]) => q > 0);
    if (!confirm(`Place PAPER market buys in your Trading 212 Practice account?\n\n${list.map(([t, q]) => `${t}: ${q} shares`).join("\n")}`)) return;
    all.disabled = true;
    for (const [t, q] of list) await placeOrder(t, q, $(`[data-buy="${t}"]`), { confirmFirst: false });
  };
}

const YMD = { month: "short", day: "numeric", year: "numeric" };
async function runPicksBacktest() {
  const el = $("#picks-bt-out");
  loading(el, "Replaying both styles every 10 trading days over the last two years… about 15–30 seconds the first time.");
  try { state.picksBt = await api(`/api/picks/backtest?years=${state.years}&market=${pickMarket()}`); renderPicksBacktest(); }
  catch (e) { errorBox(el, e.message); }
}

function renderPicksBacktest() {
  const b = state.picksBt, el = $("#picks-bt-out");
  const row = (name, s) => (s.signals ? [{ v: name, num: false }, s.signals.toLocaleString(), pc(s.avg_return), pc(s.median_return),
    pct(s.win_rate, false, 0), pc(s.worst)] : [{ v: name, num: false }, "0", "–", "–", "–", "–"]);
  const s = b.styles, edge = (x) => (x.signals ? x.avg_return - b.all.avg_return : NaN);
  el.innerHTML = `<div class="card"><div class="result-head"><div><h3>How each style did: ${fmtDate(b.start, YMD)} – ${fmtDate(b.end, YMD)}</h3>
      <div class="sub">Every ${b.step_days} trading days (${b.dates} dates) each of ${b.stocks} stocks was scored with only the data known that day,
        then held ${b.hold_days} trading days. Computed ${esc(b.fetched_at)}.</div></div>
      <button class="secondary" id="picks-bt-close" aria-label="Close">✕</button></div>
    ${table(["Picks", "Signals", `Avg ${b.hold_days}-day return`, "Median", "Rose", "Worst"],
      [row("▲ Buy strength: favorable", s.strength), row("↘ Buy the dip: favorable", s.dip), row("Every stock, every date (baseline)", b.all)])}
    <p class="small" style="margin-top:8px">Versus simply holding every stock: Buy strength <b class="${sgn(edge(s.strength))}">${pct(edge(s.strength))}</b>,
      Buy the dip <b class="${sgn(edge(s.dip))}">${pct(edge(s.dip))}</b> per ${b.hold_days}-day trade on average.</p>
    <p class="legend-note">Two years is a short test, and the signals overlap (the same stock is often picked on back-to-back dates), so small differences are noise.
      The stocks are today's large caps, which flatters every row: companies that shrank or disappeared aren't in the list. No trading costs.</p></div>`;
  $("#picks-bt-close").onclick = () => { el.innerHTML = ""; };
}

// ---------------------------------------------------------------- hedge: one-night leveraged ETF trades
const hedgeBudget = () => parseFloat($("#hedge-budget").value) || 0;
const postJSON = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const usd0 = (v) => (isNum(v) ? `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString(undefined, { maximumFractionDigits: 0 })}` : "–");

async function runHedge() {
  const refresh = $("#hedge-refresh").checked, n = $("#hedge-n").value;
  $("#hedge-results").innerHTML = "";
  loading($("#hedge-status"), "Scanning 21 leveraged ETFs, checking earnings dates and replaying the last year… about 5–10 seconds.");
  try {
    state.hedge = await api(`/api/hedge?budget=${hedgeBudget()}&n=${n}${refresh ? "&refresh=1" : ""}`);
    $("#hedge-status").innerHTML = "";
    renderHedge();
  } catch (e) { errorBox($("#hedge-status"), e.message); }
  loadHedgeTrades();
}

function hedgePick(p, live) {
  const e = p.t212;
  const etp = !e ? `<p class="small">No London-listed ETP on ${esc(p.name)} on Trading 212. Use a US broker for ${esc(p.etf)}.</p>`
    : e.unquoted ? `<p class="small">Trading 212: ${esc(e.name)}, but no recent London price to size the order.</p>`
    : `<div class="etp"><div><b>Trading 212:</b> ${esc(e.name)} <span class="sub">(${esc(e.ticker)}, ${e.leverage}x, London, ${esc(e.currency)})</span><br>
        <span class="small">${e.quantity} shares @ ${ccy(e.price, e.currency === "GBX" ? "GBX" : "USD")} ≈ ${usd0(p.alloc)} ·
        stop −${e.stop_pct.toFixed(1)}% · target +${e.target_pct.toFixed(1)}%${e.ratio !== 1 ? ` (scaled for ${e.leverage}x vs ${p.leverage}x)` : ""}</span></div>
        ${live ? `<button class="primary sm" data-hbuy="${esc(p.etf)}" ${e.quantity > 0 ? "" : "disabled"}>Paper buy ${e.quantity}</button>` : ""}</div>`;
  return `<div class="pick">
    <div class="result-head"><div><h3>${esc(p.etf)} <span class="sub">${p.leverage}x ${esc(p.name)} (${esc(p.underlying)})</span></h3>
      <div class="sub">Heat ${p.heat.toFixed(0)}/100 · today <span class="${sgn(p.ret1)}">${pct(p.ret1)}</span> · 5 days <span class="${sgn(p.ret5)}">${pct(p.ret5)}</span>
        · volume ${p.rvol.toFixed(1)}× normal · daily swing ±${p.sigma.toFixed(1)}%</div></div></div>
    <div class="tiles">${tile("Buy", `${p.shares} sh @ ${money(p.price)}`)}${tile("Amount", usd0(p.alloc))}
      ${tile("Stop", `${money(p.stop)} (−${p.stop_pct.toFixed(1)}%)`, "neg")}${tile("Target", `${money(p.target)} (+${p.target_pct.toFixed(1)}%)`, "pos")}
      ${tile("Risk at stop", usd0(-p.alloc * p.stop_pct / 100), "neg")}
      ${tile("Past year, this ETF", p.hist_trades ? `${p.hist_trades} trades · ${pct(p.hist_win_rate, false, 0)} won` : "no trades")}</div>
    ${etp}</div>`;
}

function renderHedge() {
  const d = state.hedge, m = d.market, s = d.backtest.summary, live = d.t212.configured && !d.t212.error;
  const exitDay = fmtDate(m.next_day, { weekday: "short", month: "short", day: "numeric" });
  const gate = `${tile("Nasdaq (QQQ)", `${money(m.qqq)} vs 50d ${money(m.qqq_ma50)}`, m.qqq_ok ? "pos" : "neg")}
    ${tile("VIX", `${isNum(m.vix) ? m.vix.toFixed(1) : "–"} (limit ${m.vix_max})`, m.vix_ok ? "pos" : "neg")}
    ${tile("Budget", usd0(d.settings.budget))}${tile("Sell by", `${exitDay} close`)}`;
  const reason = [!m.qqq_ok && "the Nasdaq is below its 50-day average", !m.vix_ok && `VIX is above ${m.vix_max}`].filter(Boolean).join(" and ");
  const body = d.picks.length ? d.picks.map((p) => hedgePick(p, live)).join("")
    : !m.risk_on ? `<p><b>Stay in cash tonight:</b> ${esc(reason)}. In the backtest, skipping these days avoided most of the worst overnight losses.</p>
        ${m.would_pick.length ? `<p class="small">If the filter were on, it would pick ${esc(m.would_pick.join(", "))}.</p>` : ""}`
    : `<p><b>Nothing qualifies right now.</b> No leveraged ETF is up today on above-normal volume while above its 20-day average. See the watchlist below.</p>`;
  const note = d.t212.error ? `<div class="card error">Trading 212: ${esc(d.t212.error)}</div>`
    : !d.t212.configured ? `<p class="small">Trading 212 not connected, so paper orders are disabled. The plan is still valid for any US broker.</p>` : "";

  const w = d.watchlist.map((r) => [{ v: r.etf, num: false }, { v: `${r.leverage}x ${r.name}`, num: false }, isNum(r.heat) ? r.heat.toFixed(0) : "–",
    pc(r.ret1), pc(r.ret5), isNum(r.rvol) ? `${r.rvol.toFixed(1)}×` : "–", money(r.price), isNum(r.sigma) ? `±${r.sigma.toFixed(1)}%` : "–",
    r.hist_trades ? `${r.hist_trades} · ${pct(r.hist_win_rate, false, 0)}` : "–",
    { html: r.eligible ? `<span class="badge good">Hot</span>` : `<span class="small">${esc(r.why_not.join(", "))}</span>`, num: false },
    { v: r.t212 ? `${r.t212.ticker.replace(/l_EQ$/, "")} (${r.t212.leverage}x)` : "–", num: false }]);
  const recent = d.backtest.recent.map((t) => [fmtDate(t.date), fmtDate(t.exit_date), { v: t.etf, num: false }, money(t.entry), money(t.exit),
    { v: t.how, num: false }, pc(t.ret_pct), { v: usd0(t.pnl), cls: sgn(t.pnl) }]);
  const ex = s.exits || {};

  destroyCharts();
  $("#hedge-results").innerHTML = `${note}${d.warnings.map((x) => `<p class="small">${esc(x)}</p>`).join("")}
    <div class="card"><div class="result-head"><div><h2>Tonight's plan <span class="badge ${m.risk_on ? "good" : "bad"}">${m.risk_on ? "Risk on" : "Risk off"}</span></h2>
      <div class="sub">Prices as of ${fmtDate(d.as_of, { weekday: "short", month: "short", day: "numeric" })}${d.partial_day ? " (live, market open)" : " close"} · fetched ${esc(d.fetched_at)} · ${esc(d.clock.now_et)} / ${esc(d.clock.now_uk)}</div></div>
      ${live ? `<button class="primary" id="hedge-exec" title="Sell positions bought on an earlier day, then buy tonight's picks">▶ Execute strategy</button>` : ""}</div>
      <div class="tiles">${gate}</div>
      <div style="margin-top:14px">${body}</div>
      <p class="legend-note">${esc(d.clock.advice)} ${esc(d.clock.t212_advice)}</p></div>
    <div class="card"><h3>Has this rule made money? Last ${s.days_tested} trading days, ${usd0(d.settings.budget)} a night</h3>
      <div class="tiles">${tile("Total P/L", usd0(s.total_pnl), sgn(s.total_pnl))}${tile(`Buy ${s.baseline} every night`, usd0(s.baseline_total_pnl), sgn(s.baseline_total_pnl))}
        ${tile("Nights traded", `${s.days_traded} of ${s.days_tested}`)}${tile("Winning nights", pct(s.day_win_rate, false, 0))}
        ${tile("Avg trade", pct(s.avg_trade_pct, true, 2), sgn(s.avg_trade_pct))}${tile("Best night", usd0(s.best_day), "pos")}${tile("Worst night", usd0(s.worst_day), "neg")}
        ${tile("Max drawdown", usd0(s.max_drawdown), "neg")}${tile("Profit factor", isNum(s.profit_factor) ? s.profit_factor.toFixed(2) : "–")}</div>
      <div class="chart-box" style="height:260px;margin-top:14px"><canvas id="hedge-equity"></canvas></div>
      <p class="legend-note">Same rules as today, using only data known on each day: buy at the close, sell the next day at the stop
        (${ex.stop || 0} times, plus ${ex["gap below stop"] || 0} gaps through it), the target (${(ex.target || 0) + (ex["gap above target"] || 0)} times) or the close
        (${ex.close || 0} times). Includes ${d.settings.cost_pct}% cost per side. When a day's bar touches both levels it counts the stop. Measured on the US ETFs;
        London ETPs track them, but with wider spreads and a different leverage on some names. Past results don't guarantee anything, and one year is a small sample.</p></div>
    <div class="card"><h3>Watchlist: all 21 leveraged ETFs, hottest first</h3>
      ${table(["ETF", "Tracks", "Heat", "Today", "5 days", "Volume", "Price", "Daily swing", "Past year trades · won", "Status", "Trading 212"], w,
        { numFrom: 2, rowClass: (i) => (d.watchlist[i].eligible ? "fav" : "") })}
      <p class="legend-note">Heat = average rank of today's move, 5-day move and volume vs its 20-day average. "Hot" = passes every check:
        above its 20-day average, up today, volume ≥ normal, not already up more than 2.5× its daily swing, ≥ $10M traded a day, no earnings before the exit.</p></div>
    <div class="card"><h3>Recent backtest trades</h3>${recent.length ? table(["Bought", "Sold", "ETF", "Entry", "Exit", "Exit by", "Return", "P/L"], recent, { numFrom: 3 }) : `<p class="small">No trades.</p>`}</div>`;

  const eq = d.backtest.equity;
  chart($("#hedge-equity"), {
    type: "line",
    data: { labels: eq.dates, datasets: [
      { label: "Overnight rule", data: eq.strategy, borderColor: css("--s1"), borderWidth: 2, pointRadius: 0 },
      { label: `${d.backtest.summary.baseline} every night`, data: eq.baseline, borderColor: css("--muted"), borderWidth: 1.5, borderDash: [4, 3], pointRadius: 0 }] },
    options: { interaction: { mode: "index", intersect: false },
      scales: { x: { ticks: dateTicks(8, { month: "short" }), grid: { display: false } }, y: { ticks: { callback: (v) => usd0(v) } } },
      plugins: { tooltip: { callbacks: { title: (i) => fmtDate(i[0].label), label: (c) => `${c.dataset.label}: ${usd0(c.raw)}` } } } },
  });
  $$("[data-hbuy]").forEach((b) => (b.onclick = () => hedgeBuy(d.picks.find((p) => p.etf === b.dataset.hbuy), b)));
  if ($("#hedge-exec")) $("#hedge-exec").onclick = () => executeHedge($("#hedge-exec"));
}

/** One click: sell overnight positions bought on an earlier day, then buy tonight's picks (paper account). */
async function executeHedge(btn) {
  const d = state.hedge, c = d.clock, trades = state.hedgeTrades || [];
  const due = trades.filter((t) => t.due && t.filled);
  const today = new Set(trades.filter((t) => !t.due).map((t) => t.t212_ticker));
  const buys = d.picks.filter((p) => p.t212 && !p.t212.unquoted && p.t212.quantity > 0 && !today.has(p.t212.ticker));
  const lines = [
    ...due.map((t) => `SELL all ${t.t212_ticker.replace(/l_EQ$/, "")} (bought ${fmtDate(t.bought_on)})`),
    ...buys.map((p) => `BUY ${p.t212.quantity} × ${p.t212.name} ≈ ${usd0(p.alloc)}`),
  ];
  if (!lines.length) {
    toast(!d.market.risk_on ? "Nothing to do: the market filter is off and no positions are due to sell."
      : "Nothing to do: tonight's picks are already bought and nothing is due to sell.");
    return;
  }
  const timing = c.overlap ? "" : `\n\nHeads-up: it's ${c.now_uk}. London ETPs track live US prices only 14:30–16:30 UK${c.lse_open ? "" : "; London is closed, so orders queue for the next open"}.`;
  const cash = d.market.risk_on ? "" : "\n\nThe market filter is off, so there are no new buys tonight.";
  if (!confirm(`Execute the Overnight strategy in your Trading 212 PRACTICE account?\n\n${lines.join("\n")}${cash}${timing}`)) return;
  btn.disabled = true;
  btn.textContent = "Executing…";
  try {
    const r = await postJSON("/api/hedge/execute", { budget: d.settings.budget, n: d.settings.n });
    r.sold.forEach((x) => toast(x.error ? `Sell ${x.ticker}: ${x.error}` : `Sold ${x.quantity} ${x.ticker}`, !!x.error));
    r.bought.forEach((x) => toast(x.error ? `Buy ${x.ticker}: ${x.error}` : `Bought ${x.quantity} ${x.ticker}; sell it next trading day`, !!x.error));
    if (!r.sold.length && !r.bought.length) toast(r.skipped.map((x) => x.reason).join("; ") || "Nothing to do");
  } catch (e) { toast(e.message, true); }
  btn.disabled = false;
  btn.textContent = "▶ Execute strategy";
  setTimeout(loadHedgeTrades, 1500);
}

async function hedgeBuy(p, btn) {
  const e = p.t212, c = state.hedge.clock;
  const timing = c.overlap ? "" : `\n\nHeads-up: it's ${c.now_uk}. London ETPs track live US prices only between 14:30 and 16:30 UK${c.lse_open ? "" : ", and London is closed, so the order will queue for the next open"}.`;
  if (!confirm(`Paper BUY ${e.quantity} × ${e.name} (${e.ticker}) at market in your Trading 212 PRACTICE account?\n\n≈ ${usd0(p.alloc)} · stop −${e.stop_pct.toFixed(1)}% · target +${e.target_pct.toFixed(1)}%\nPlan: sell it next trading day.${timing}`)) return;
  btn.disabled = true;
  try {
    const r = await postJSON("/api/hedge/buy", { t212_ticker: e.ticker, quantity: e.quantity, etf: p.etf, ref_price: e.price, stop_pct: e.stop_pct, target_pct: e.target_pct });
    toast(`Paper buy placed: ${r.trade.quantity} ${e.ticker.replace(/l_EQ$/, "")}`);
  } catch (err) { toast(`${e.ticker}: ${err.message}`, true); btn.disabled = false; }
  setTimeout(loadHedgeTrades, 1500);
}

async function loadHedgeTrades() {
  const el = $("#hedge-trades");
  let d;
  try { d = await api("/api/hedge/trades"); } catch (e) { errorBox(el, e.message); return; }
  state.hedgeTrades = d.trades;
  if (!d.configured || !d.trades.length) { el.innerHTML = ""; return; }
  const due = d.trades.filter((t) => t.due && t.filled);
  const rows = d.trades.map((t) => {
    const st = t.status || (!t.filled ? "order queued" : t.due ? "Sell today" : "Hold overnight");
    return [{ v: t.t212_ticker.replace(/l_EQ$/, ""), num: false }, { v: t.etf, num: false }, t.position_quantity ?? t.quantity, fmtDate(t.bought_on),
      isNum(t.avg_price) ? t.avg_price.toFixed(3) : "–", isNum(t.current_price) ? t.current_price.toFixed(3) : "–", pc(t.change_pct),
      { v: isNum(t.unrealized) ? t.unrealized.toFixed(2) : "–", cls: sgn(t.unrealized) },
      `−${t.stop_pct.toFixed(1)}% / +${t.target_pct.toFixed(1)}%`,
      { html: `<span class="badge ${t.status === "target hit" ? "good" : t.status === "stop hit" || t.due ? "bad" : "mixed"}">${esc(st)}</span>`, num: false },
      t.filled ? { html: `<button class="${t.due || t.status ? "primary" : "secondary"} sm" data-hsell="${esc(t.t212_ticker)}">Sell</button>`, num: false } : ""];
  });
  el.innerHTML = `<div class="card"><div class="result-head"><div><h2>Open overnight trades <span class="badge mixed">Practice · demo</span></h2>
      <div class="sub">Bought from this tab. Sell each one the trading day after you bought it, or earlier if it hits the stop or target.</div></div>
      <div>${due.length ? `<button class="primary" id="hedge-sell-due">Sell ${due.length} due</button> ` : ""}<button class="secondary" id="hedge-trades-refresh">↻</button></div></div>
    ${table(["ETP", "Signal", "Shares", "Bought", "Avg paid", "Now", "Change", "Unrealized P/L", "Stop / target", "Status", ""], rows, { numFrom: 2 })}</div>`;
  $("#hedge-trades-refresh").onclick = loadHedgeTrades;
  $$("[data-hsell]", el).forEach((b) => (b.onclick = async () => {
    if (!confirm(`Paper SELL your whole ${b.dataset.hsell} position at market (Trading 212 Practice)?`)) return;
    b.disabled = true;
    try { await postJSON("/api/hedge/sell", { t212_ticker: b.dataset.hsell }); toast(`Paper sell placed: ${b.dataset.hsell}`); }
    catch (e) { toast(e.message, true); b.disabled = false; }
    setTimeout(loadHedgeTrades, 1500);
  }));
  const all = $("#hedge-sell-due");
  if (all) all.onclick = async () => {
    if (!confirm(`Paper SELL all ${due.length} positions held since an earlier day?\n\n${due.map((t) => t.t212_ticker).join("\n")}`)) return;
    all.disabled = true;
    try {
      const r = await postJSON("/api/hedge/sell", { all_due: true });
      r.results.forEach((x) => toast(x.error ? `${x.ticker}: ${x.error}` : `Paper sell placed: ${x.ticker}`, !!x.error));
    } catch (e) { toast(e.message, true); }
    setTimeout(loadHedgeTrades, 1500);
  };
}

// ---------------------------------------------------------------- pages
const PAGES = {
  today: ["Today"],
  analyze: ["Analyze a stock", "How each month has looked, a 10, 20 and 30 day outlook, and how often that outlook was right."],
  scan: ["Scan groups", "Compare the seasons of a whole group side by side."],
  picks: ["Stock picks", "About 60 large companies ranked on outlook, trend, season and momentum."],
  hot: ["Hot stocks", "Where today's volume is going."],
  hedge: ["Overnight", "One-night trades in leveraged ETFs, on paper."],
  investors: ["Investors", "Who the big investors are, what they own and what they bought lately."],
  news: ["News", "Ask what happened, and see where each answer came from."],
};
function showMode(mode) {
  document.documentElement.dataset.view = mode;      // today.css lays out the first page
  $("site-shell").select(mode);
  themeCharts();
  Object.keys(PAGES).forEach((m) => ($(`#${m}-mode`).hidden = m !== mode));
  $("main").hidden = $("#band").hidden = mode === "today";
  [$("#band-title").textContent, $("#band-text").textContent] = [PAGES[mode][0], PAGES[mode][1] || ""];
  document.title = mode === "today" ? "Stock Seasonality" : `${PAGES[mode][0]} · Stock Seasonality`;
  history.replaceState(null, "", mode === "analyze" && state.data ? `#${state.data.company.ticker}` : `#/${mode}`);
  window.onModeShown?.(mode);  // research.js: Investors and News
  destroyCharts();
  if (mode === "today") window.showToday?.();
  if (mode === "analyze" && state.data) renderTab();
  if (mode === "picks" && !state.account) loadAccount();
  if (mode === "hedge") { loadHedgeTrades(); if (state.hedge) renderHedge(); }
  if (mode === "hot") loadHot();
  if (mode === "scan") runScan(false);
  if (mode === "picks" && !state.picks) runPicks();
}
/** The address opens a page (#/picks) or a stock (#NVDA, the links the widget uses); nothing opens Today. */
function openHash() {
  let h = location.hash.slice(1);
  try { h = decodeURIComponent(h); } catch { /* a stray % */ }
  if (!h || h.startsWith("/")) return showMode(PAGES[h.slice(1)] ? h.slice(1) : "today");
  showMode("analyze");
  $("#q").value = h;
  runAnalyze(h.toUpperCase());
}

// ---------------------------------------------------------------- wiring
function init() {
  themeCharts();
  $("#years").value = state.years;
  $("#years").onchange = (e) => { state.years = e.target.value; save("years", state.years); };
  $$("#analyze-form [data-strategy]").forEach((b) => (b.onclick = () => setStrategy(b.dataset.strategy)));
  setStrategy(state.strategy);
  $("#quick").innerHTML = `<span class="small">Quick pick:</span>` + MAG7.map((t) => `<button type="button" class="chip" data-t="${t}">${t}</button>`).join("");
  $$("#quick .chip").forEach((b) => (b.onclick = () => { $("#q").value = b.dataset.t; runAnalyze(b.dataset.t); }));
  $("#analyze-form").onsubmit = (e) => { e.preventDefault(); startLookup($("#q").value.trim()); };
  $("#scan-form").onsubmit = (e) => { e.preventDefault(); runScan(); };
  $("#budget").value = load("budget", "1000");
  $$("[data-market]").forEach((b) => (b.onclick = () => setPickMarket(b.dataset.market)));
  setPickMarket(load("pickMarket", "us") === "uk" ? "uk" : "us");
  $("#budget").onchange = () => { save("budget", $("#budget").value); if (state.picks) renderPicks(); if (state.pickCheck) renderPickCheck(); };
  $("#picks-form").onsubmit = (e) => { e.preventDefault(); runPicks(); };
  $$("#picks-form [data-style]").forEach((b) => (b.onclick = () => setPickStyle(b.dataset.style)));
  setPickStyle(PICK_STYLES[load("pickStyle", "strength")] ? load("pickStyle", "strength") : "strength");
  $("#picks-bt").onclick = runPicksBacktest;
  $("#pick-search-form").onsubmit = (e) => { e.preventDefault(); const q = $("#pick-q").value.trim(); if (q) searchPick(q); };
  loadMyPicks();
  $("#hedge-budget").value = load("hedgeBudget", "1000");
  $("#hedge-n").value = load("hedgeN", "2");
  $("#hedge-budget").onchange = () => save("hedgeBudget", $("#hedge-budget").value);
  $("#hedge-n").onchange = () => save("hedgeN", $("#hedge-n").value);
  $("#hedge-form").onsubmit = (e) => { e.preventDefault(); runHedge(); };
  $$(".mode[data-mode]").forEach((b) => (b.onclick = () => showMode(b.dataset.mode)));
  $$("button.group").forEach((b) => (b.onclick = () => showMode(SHELL_GROUPS.find((g) => g.id === b.dataset.group).pages[0][0])));
  setHotFilter(load("hotDir", "all"));
  $$("#hot-filter [data-dir]").forEach((b) => (b.onclick = () => setHotFilter(b.dataset.dir)));
  $("#hot-only").onchange = $("#hot-t212").onchange = () => state.hot && renderHot();
  $("#hot-refresh").onclick = () => loadHot(true);
  const onTheme = () => {
    themeCharts();
    if (state.data && !$("#analyze-mode").hidden) renderResults();
    else charts.forEach((c) => c.update());
  };
  window.addEventListener("themechange", onTheme);
  openHash();
  window.addEventListener("hashchange", openHash);
  startTicker();
}

// ---------------------------------------------------------------- hot stocks by activity
const hotState = { timer: null, dir: "all" };
const big = (v, c) => {      // company-sized amounts: a pence stock's market cap is in pounds
  if (!isNum(v)) return "–";
  const cur = isPence(c) ? "GBP" : c, s = v >= 1e12 ? `${(v / 1e12).toFixed(1)}T` : v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : `${(v / 1e6).toFixed(0)}M`;
  return cur == null || SIGN[cur] ? `${SIGN[cur] || "$"}${s}` : `${s} ${cur}`.trim();
};
const shares = (v) => (!isNum(v) ? "–" : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : `${(v / 1e3).toFixed(0)}K`);

function setHotFilter(dir) {
  hotState.dir = dir;
  save("hotDir", dir);
  $$("#hot-filter [data-dir]").forEach((b) => b.classList.toggle("active", b.dataset.dir === dir));
  if (state.hot) renderHot();
}

async function loadHot(refresh = false) {
  clearTimeout(hotState.timer);
  if (!state.hot) loading($("#hot-status"), "Reading Yahoo's most-active, gainer and loser lists… a few seconds.");
  const draw = (d) => { state.hot = d; $("#hot-status").innerHTML = ""; renderHot(); };
  try {
    if (state.hot || refresh) draw(await api(`/api/hot${refresh ? "?refresh=1" : ""}`));
    else await fast("/api/hot", draw, () => !$("#hot-mode").hidden);
  } catch (e) { errorBox($("#hot-status"), e.message); }
  // Keep refreshing while this tab is open: every minute during US hours, every 10 minutes otherwise.
  if (!$("#hot-mode").hidden) hotState.timer = setTimeout(loadHot, state.hot?.clock.us_open || state.hot?.clock.ext_session ? 60_000 : 600_000);
}

function renderHot() {
  const d = state.hot, today = d.clock.today;
  const near = (iso) => iso && Math.abs((new Date(iso) - new Date(today)) / 864e5) <= 3;
  let rows = d.stocks.filter((s) => hotState.dir === "all" || s.direction === hotState.dir);
  if ($("#hot-only").checked) rows = rows.filter((s) => s.hot);
  if ($("#hot-t212").checked) rows = rows.filter((s) => s.t212);
  const hot = d.stocks.filter((s) => s.hot), up = hot.filter((s) => s.direction === "up").length;
  const top = [...hot].sort((a, b) => b.rvol - a.rvol)[0];
  const tbl = rows.map((s, i) => [i + 1,
    { html: `<b>${esc(s.symbol)}</b>${s.hot ? ' <span class="hot-dot" title="Hot: 1.5×+ volume and a 2%+ move"></span>' : ""}`, num: false }, { v: s.name, num: false },
    money(s.price), pc(s.change_pct),
    s.ext ? { html: `${money(s.ext.price)} <span class="${sgn(s.ext.change_pct)}">${pct(s.ext.change_pct)}</span><div class="small">${s.ext.session === "pre" ? "pre" : "post"} · ${esc(s.ext.time_et)}</div>` } : "–",
    { v: `${s.rvol.toFixed(1)}×`, cls: s.rvol >= 2 ? "strong" : "" }, shares(s.volume), big(s.dollar_volume),
    big(s.market_cap), pc(s.from_50d), isNum(s.score) ? s.score.toFixed(0) : "–",
    { html: s.hedge ? `<span class="${s.hedge.hot ? "badge good" : "small"}" title="Leveraged ETF in the Overnight strategy">${esc(s.hedge.etf)} ${s.hedge.leverage}x${s.hedge.hot ? " · hot" : ""}</span>` : "", num: false },
    { v: near(s.earnings) ? `Earnings ${fmtDate(s.earnings)}` : "", num: false, cls: "small" },
    { v: s.t212 === null ? "" : s.t212 ? "✓" : "–", num: false }]);
  $("#hot-results").innerHTML = `<div class="card"><div class="result-head"><div>
      <h2>${hot.length} hot stocks <span class="sub">· ${up} up, ${hot.length - up} down</span></h2>
      <div class="sub">${d.clock.us_open ? "Live" : d.clock.ext_session === "pre" ? "Last session · pre-market quotes live" : d.clock.ext_session ? "Last session · after-hours quotes live" : "Last session"} · updated ${esc(d.updated)} · ${esc(d.clock.now_et)} · ${d.stocks.length} active stocks scanned
        ${d.clock.us_open ? "· volume scaled up for the time of day" : ""}</div></div>
      <span class="badge ${d.hedge_risk_on ? "good" : "bad"}" title="Overnight strategy market filter">Overnight: ${d.hedge_risk_on ? "risk on" : "risk off"}</span></div>
      ${top ? `<div class="windows" style="margin-top:10px">${hot.slice(0, 10).map((s) => `<span class="window"><b>${esc(s.symbol)}</b>
        <span class="${sgn(s.change_pct)}">${pct(s.change_pct)}</span> · ${s.rvol.toFixed(1)}× vol</span>`).join("")}</div>` : ""}</div>
    <div class="card"><h3>${rows.length} stocks${$("#hot-only").checked ? ", hot only" : ""}</h3>
      ${rows.length ? table(["#", "Ticker", "Name", "Price", "Today", "Pre/after hours", "Volume vs normal", "Volume", "$ traded", "Market cap", "vs 50-day", "Activity",
        "Overnight ETF", "Catalyst", "T212"], tbl, { numFrom: 3, rowClass: (i) => (rows[i].hot ? "fav clickable" : "clickable") })
        : `<p class="small">Nothing matches these filters right now.</p>`}
      <p class="legend-note">Activity = average rank of volume vs normal, dollar volume and the size of today's move (0–100).
        "Overnight ETF" shows the leveraged ETF the Overnight tab trades on that stock; "hot" there means it passes the Overnight checks tonight.
        Big moves on earnings are common; check the catalyst before chasing one.</p></div>`;
  $$("#hot-results tbody tr").forEach((tr, i) => (tr.onclick = () => {
    showMode("analyze");
    $("#q").value = rows[i].symbol;
    runAnalyze(rows[i].symbol);
  }));
}

// ---------------------------------------------------------------- live ticker (hot names from the Overnight strategy)
const tickerState = { timer: null, last: {} };

async function refreshTicker() {
  clearTimeout(tickerState.timer);
  let d = null;
  try { d = await api("/api/hedge/ticker?n=10"); renderTicker(d); } catch { renderTicker(tickerState.data); /* keep the last strip; retry below */ }
  // Every 30s while the US market is open, every 5 min otherwise. Paused while the tab is hidden.
  tickerState.timer = setTimeout(refreshTicker, d?.clock?.us_open ? 30_000 : 300_000);
}

function renderTicker(d) {
  // The market board (today.js) comes first, then the Overnight names. Either may still be loading.
  const el = $("#ticker"), board = (state.board || []).filter((q) => isNum(q.price));
  if (d) tickerState.data = d;
  if (!d?.items.length && !board.length) return;
  const item = (t) => {
    const prev = tickerState.last[t.etf], flash = isNum(prev) && isNum(t.etf_price) && t.etf_price !== prev ? (t.etf_price > prev ? "flash-up" : "flash-down") : "";
    const tag = t.pick ? `<span class="tag pick" title="Tonight's pick">★</span>` : t.hot ? `<span class="tag hot-dot" title="Passes every Overnight check"></span>` : "";
    return `<button class="tick ${flash}" data-und="${esc(t.underlying)}" title="${esc(`${t.leverage}x ${t.name} · heat ${isNum(t.heat) ? t.heat.toFixed(0) : "–"} · click to analyze ${t.underlying}`)}">
      ${tag}<b>${esc(t.underlying)}</b> ${isNum(t.price) ? money(t.price) : ""} <span class="${sgn(t.change)}">${pct(t.change)}</span>
      <span class="lev">${esc(t.etf)} <span class="${sgn(t.etf_change)}">${pct(t.etf_change)}</span></span></button>`;
  };
  const items = board.map((q) => `<button class="tick" data-und="${esc(q.symbol)}" title="Analyze ${esc(q.name)}"><b>${esc(q.name)}</b> ${quotePrice(q)}
    <span class="${sgn(q.change_pct)}">${pct(q.change_pct, true, 2)}</span></button>`).join("") + (d?.items || []).map(item).join("");
  const status = !d ? "" : `<span class="tick-status"><span class="badge ${d.risk_on ? "good" : "bad"}" title="The Overnight strategy's market filter">${d.risk_on ? "Risk on" : "Risk off"}</span>
    ${d.clock.us_open ? "live" : "closed"} · ${esc(d.updated)}</span>`;
  el.innerHTML = `${status}<div class="ticker-viewport"><div class="ticker-track">${items}${items}</div></div>`;
  (d?.items || []).forEach((t) => (tickerState.last[t.etf] = t.etf_price));
  $$(".tick", el).forEach((b) => (b.onclick = () => {
    showMode("analyze");
    $("#q").value = b.dataset.und;
    runAnalyze(b.dataset.und);
  }));
}

function startTicker() {
  refreshTicker();
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clearTimeout(tickerState.timer);
    else refreshTicker();
  });
}
init();
