"use strict";
// The Today page: the desktop widget grown to a full window. A market list on the left; on the right the chosen market,
// with its price up to today and the range past years covered from this date on. Click any stock on the page to load it.
// Every request goes through fast(): the last saved answer at once, then the fresh one when it's ready.
// Uses app.js's helpers ($, api, esc, pct, money, showMode...).

const MONTH_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const AHEAD = ["1 month", "3 months", "6 months"];
// How far back the chart goes, per button: [which AHEAD follows it, times that length]. It never looks further ahead than 6 months.
const SPANS = [[0, 1], [1, 1], [2, 1], [2, 2], [2, 4], [2, 8]];
const back = (i) => today.season.horizons[SPANS[i][0]] * SPANS[i][1];
/** Is there more to see at this length than at the one before it? A young stock has nothing for the longer ones. */
const reaches = (i) => !i || !today.season || !!today.season.error || today.season.recent.values.length - 1 > back(i - 1);
/** The length on screen: the one chosen, or the longest this stock has. */
const spanNow = () => { let i = today.span; while (!reaches(i)) i--; return i; };
const ahead = () => SPANS[spanNow()][0];
const today = { sym: load("heroSym", "^GSPC"), span: Math.min(5, Number(load("heroSpan", "1")) || 0), list: "board", edit: false, dir: "up", year: null, board: null, seen: {}, outlooks: {}, season: null, sectors: null, hot: null, line: null, timer: null, started: false, run: 0 };
try { Object.assign(today.seen, JSON.parse(load("heroSeen", "{}"))); } catch { /* old or damaged: names fill in again */ }

const quoteOf = (sym) => [...(today.board?.board || []), ...(today.board?.mine || [])].find((x) => x.symbol === sym) || today.seen[sym];
const nameOf = (sym) => quoteOf(sym)?.name || { "^GSPC": "S&P 500" }[sym] || sym;
const theName = (sym) => (/^\^(GSPC|IXIC|DJI|FTSE|GDAXI|VIX)$/.test(sym) ? `the ${nameOf(sym)}` : nameOf(sym));
const quotePrice = (q, v = q?.price) => (!isNum(v) ? "–" : /=X$/.test(q?.symbol || "") ? v.toFixed(4)
  : /=F$|-USD$/.test(q?.symbol || "") || q?.currency === "" ? v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : money(v, q?.currency));
const move = (v, d = 2) => `<span class="${sgn(v)}">${pct(v, true, d)}</span>`;
const dir = (v) => `<i class="dir ${sgn(v)}">${!isNum(v) || v === 0 ? "" : v > 0 ? "▲" : "▼"}</i>`;
const none = (msg) => `<p class="quiet">${esc(msg)}</p>`;
const at = (sorted, q) => { const i = (sorted.length - 1) * q, lo = Math.floor(i); return sorted[lo] + (sorted[Math.ceil(i)] - sorted[lo]) * (i - lo); };
const up = (a, b) => a - b;

// ---------------------------------------------------------------- market list
function renderList() {
  if (!today.board) return;
  $$("#lists button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.list === today.list));
  const mine = today.list === "mine", rows = mine ? mineRows() : today.board.board, box = $("#markets"), was = box.contains(document.activeElement) ? { ...document.activeElement.dataset } : null;
  $("#edit-mine").setAttribute("aria-pressed", mine && today.edit);
  $("#add-mine").hidden = !mine;
  if (mine && today.edit && rows.length) {
    box.innerHTML = rows.map((q, i) => `<div class="m-row edit"><b>${esc(q.name)}</b>${q.name === q.symbol ? "" : `<small>${esc(q.symbol)}</small>`}
      ${[["up", "↑", "Move up", !i], ["down", "↓", "Move down", i === rows.length - 1], ["drop", "×", "Remove", false]].map(([act, sign, say, off]) => `<button type="button" data-mine="${act}" data-of="${esc(q.symbol)}" aria-label="${say}: ${esc(q.name)}" title="${say}" ${off ? "disabled" : ""}>${sign}</button>`).join("")}</div>`).join("");
    if (was) (box.querySelector(`[data-mine="${was.mine}"][data-of="${CSS.escape(was.of || "")}"]:not(:disabled)`) || $("#edit-mine")).focus({ preventScroll: true });
    return;
  }
  box.innerHTML = rows.length ? rows.map((q) => {
    const o = today.outlooks[q.symbol];
    return `<button type="button" class="m-row" data-sym="${esc(q.symbol)}" aria-pressed="${q.symbol === today.sym}" title="${esc(q.name)}${isNum(o?.up) ? `. Month ahead: up ${o.up} of ${o.years} years` : ""}">${dir(q.change_pct)}
      <b>${esc(q.name)}</b><span class="n">${quotePrice(q)}</span><span class="n">${move(q.change_pct)}</span>
      <small>${isNum(o?.up) ? `Month ahead: up ${o.up} of ${o.years} years` : o ? "Too new for past years" : "&nbsp;"}</small></button>`;
  }).join("") : `<div class="empty">${none("Keep stocks here to follow them.")}</div>`;
  if (was?.sym) box.querySelector(`[data-sym="${CSS.escape(was.sym)}"]`)?.focus({ preventScroll: true });
}

// ---- your stocks: add, remove, reorder. The list is the one Stock picks and the desktop widget use.
/** In your list's own order, which is newer than the last prices when it has just been changed. */
const mineRows = () => (state.mine ? state.mine.map((t) => today.board.mine.find((q) => q.symbol === t) || { symbol: t, name: t, ...today.seen[t] }) : today.board.mine);
function mineChanged(tickers) {
  setMyPicks(tickers);
  renderList();
  reloadPicks();
  loadBoard();
  fast("/api/outlooks", (o) => { today.outlooks = o; renderList(); }).catch(() => { /* the list works without them */ });
}
async function addMine(ticker, name) {
  if (myPicks().includes(ticker)) { shutAdd(); return toast(`${name || ticker} is already on your list`); }
  try {
    const { tickers } = await postJSON("/api/picks/mine", { ticker, years: state.years });
    if (name) today.seen[ticker] = { symbol: ticker, name, ...today.seen[ticker] };
    shutAdd();
    mineChanged(tickers);
    $("#markets").scrollTop = 1e6;
  } catch (e) { toast(e.message, true); }
}
async function editMine(act, ticker) {
  const list = [...myPicks()], i = list.indexOf(ticker), to = i + (act === "up" ? -1 : 1);
  try {
    if (act === "drop") return mineChanged((await api(`/api/picks/mine/${encodeURIComponent(ticker)}`, { method: "DELETE" })).tickers);
    if (i < 0 || !list[to]) return;
    [list[i], list[to]] = [list[to], list[i]];
    const { tickers } = await api("/api/picks/mine", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tickers: list }) });
    setMyPicks(tickers);
    renderList();
  } catch (e) { toast(e.message, true); }
}
const adding = { hits: [], at: -1, run: 0 };
const addForm = $("#add-mine form"), addInput = $("#add-mine input");
function openAdd() { $("#add-mine .add-row").hidden = true; addForm.hidden = false; addInput.value = ""; addInput.focus(); }
function shutAdd() {
  const had = addForm.contains(document.activeElement);
  adding.run++; adding.hits = []; drawAdd();
  addForm.hidden = true; $("#add-mine .add-row").hidden = false;
  if (had) $("#add-mine .add-row").focus({ preventScroll: true });
}
function drawAdd(say = "") {
  const el = $("#add-sug");
  el.hidden = !adding.hits.length && !say;
  addInput.setAttribute("aria-expanded", !el.hidden);
  el.innerHTML = say ? `<p>${esc(say)}</p>` : adding.hits.map((x, i) => `<div role="option" id="add-${i}" class="${i === adding.at ? "on" : ""}" aria-selected="${i === adding.at}" data-i="${i}"><b>${esc(x.ticker)}</b> ${esc(x.name)}</div>`).join("");
  if (adding.at >= 0) addInput.setAttribute("aria-activedescendant", `add-${adding.at}`); else addInput.removeAttribute("aria-activedescendant");
}
addInput.addEventListener("input", async () => {
  const run = ++adding.run, hits = await matches(addInput.value);
  if (run !== adding.run) return;
  Object.assign(adding, { hits: hits.filter((x) => !myPicks().includes(x.ticker)).slice(0, 6), at: -1 });
  drawAdd();
});
addInput.addEventListener("keydown", (e) => {
  if (e.key === "Escape") return shutAdd();
  if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || !adding.hits.length) return;
  e.preventDefault();
  const n = adding.hits.length;
  adding.at = e.key === "ArrowDown" ? (adding.at + 1) % n : (adding.at <= 0 ? n : adding.at) - 1;
  drawAdd();
});
$("#add-sug").addEventListener("mousedown", (e) => { const o = e.target.closest("[data-i]"); if (o) { e.preventDefault(); const x = adding.hits[o.dataset.i]; addMine(x.ticker, x.name); } });
addForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = addInput.value.trim();
  if (!q) return;
  const known = adding.hits[adding.at] || adding.hits.find((x) => x.ticker.toLowerCase() === q.toLowerCase());
  if (known) return addMine(known.ticker, known.name);
  const run = ++adding.run;                       // not one we know by heart: ask Yahoo, and let the reader choose
  drawAdd("Looking it up…");
  try {
    const { match, alternatives } = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
    if (run !== adding.run) return;
    if (match?.ticker.toLowerCase() === q.toLowerCase()) return addMine(match.ticker, match.name);
    Object.assign(adding, { hits: [match, ...alternatives].filter(Boolean).slice(0, 6), at: -1 });
    drawAdd(adding.hits.length ? "" : `Nothing found for “${q}”`);
  } catch (err) { if (run === adding.run) drawAdd(err.message); }
});

// ---------------------------------------------------------------- the chosen market
/** What the chart and the facts say about a span, worked out from the past years' paths. Null without past years. */
function outlook(span = ahead()) {
  const s = today.season;
  if (!s || s.error || !s.years.length) return null;
  const h = s.horizons[span], paths = s.paths.map((p) => p.slice(0, h + 1)), ends = paths.map((p) => p[h]);
  const steps = Array.from({ length: h + 1 }, (_, i) => paths.map((p) => p[i]).sort(up)), band = (q) => steps.map((v) => at(v, q));
  return { h, paths, ends, steps, p10: band(0.1), p25: band(0.25), p50: band(0.5), p75: band(0.75), p90: band(0.9), up: ends.filter((v) => v > 0).length, n: ends.length,
    base: s.base_up_pct[span], dip: at(paths.map((p) => Math.min(...p)).sort(up), 0.5), best: ends.indexOf(Math.max(...ends)), worst: ends.indexOf(Math.min(...ends)) };
}
/** Session dates after `iso`: weekdays, or every day for crypto. */
function nextDates(iso, n, everyDay) {
  const out = [], d = new Date(`${iso}T00:00:00Z`);
  while (out.length < n) { d.setUTCDate(d.getUTCDate() + 1); if (everyDay || d.getUTCDay() % 6) out.push(d.toISOString().slice(0, 10)); }
  return out;
}
const axisPrice = (v) => (Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 }) : String(+v.toFixed(4)));
const paint = {
  id: "paint",
  beforeDatasetsDraw(c) {
    const { ctx, chartArea: a, scales: { x, y } } = c, now = x.getPixelForValue(c.$now), base = y.getPixelForValue(c.$last);
    ctx.save();
    ctx.lineWidth = 1; ctx.strokeStyle = css("--dash"); ctx.setLineDash([4, 5]);
    ctx.beginPath(); ctx.moveTo(a.left, base); ctx.lineTo(a.right, base); ctx.stroke();
    ctx.setLineDash([]); ctx.strokeStyle = css("--line-2");
    if (c.$ends) { ctx.beginPath(); ctx.moveTo(now, a.top); ctx.lineTo(now, a.bottom); ctx.stroke(); }
    ctx.restore();
  },
  afterDatasetsDraw(c) {
    const { ctx, chartArea: a, scales: { x, y } } = c, font = Chart.defaults.font.family;
    ctx.save();
    if (c.$ends) {
      const now = x.getPixelForValue(c.$now), py = y.getPixelForValue(c.$last);
      ctx.fillStyle = css("--ink"); ctx.beginPath(); ctx.arc(now, py, 4, 0, 7); ctx.fill();
      ctx.fillStyle = css("--muted"); ctx.font = `600 11px ${font}`; ctx.textBaseline = "top"; const tight = a.right - now < 48;
      ctx.textAlign = tight ? "right" : "left"; ctx.fillText("Today", now + (tight ? -8 : 8), a.top); ctx.textAlign = "left";
      // Where the range ends, named and pushed apart when the lines finish close together.
      const l = c.$ends.map(([k, v]) => ({ k, v, y: y.getPixelForValue(c.$last * (1 + v / 100)) })).sort((p, q) => p.y - q.y);
      l[0].y = Math.min(l[0].y, l[1].y - 36); l[2].y = Math.max(l[2].y, l[1].y + 36);
      const low = Math.max(0, a.top + 8 - l[0].y);      // a short chart: keep the top one in the picture, and the others clear of it
      l[0].y += low; l[1].y = Math.max(l[1].y, l[0].y + 34); l[2].y = Math.max(l[2].y, l[1].y + 34);
      ctx.textBaseline = "middle";
      for (const e of l) {
        ctx.fillStyle = css(e.v >= 0 ? "--pos-text" : "--neg-text"); ctx.font = `650 14px ${font}`; ctx.fillText(pct(e.v), a.right + 12, e.y - 7);
        ctx.fillStyle = css("--muted"); ctx.font = `500 11px ${font}`; ctx.fillText(e.k, a.right + 12, e.y + 9);
      }
    }
    const on = c.getActiveElements()[0];
    if (on) { const px = x.getPixelForValue(on.index); ctx.strokeStyle = css("--dash"); ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke(); }
    ctx.restore();
  },
};
function drawChart() {
  today.line?.destroy(); today.line = null;
  const s = today.season;
  if (!s || s.error || $("#today-mode").hidden) return;
  const o = outlook(), far = back(spanNow()), dates = s.recent.dates.slice(-far - 1), real = s.recent.values.slice(-far - 1), now = real.length - 1, last = real[now];
  const labels = o ? [...dates, ...nextDates(dates[now], o.h, s.every_day)] : dates, lead = Array(now).fill(null), next = (p) => [...lead, ...p.map((v) => last * (1 + v / 100))];
  const color = css(last >= real[0] ? "--pos" : "--neg"), blue = css("--accent"), clear = "transparent", year = o && today.year !== null ? s.years.indexOf(today.year) : -1, small = $("#chart").parentElement.clientWidth < 520;
  const fade = ({ chart: c }) => { if (!c.chartArea) return clear; const g = c.ctx.createLinearGradient(0, c.chartArea.top, 0, c.chartArea.bottom); g.addColorStop(0, `${color}59`); g.addColorStop(1, `${color}00`); return g; };
  const c = today.line = new Chart($("#chart"), {
    type: "line", plugins: [paint],
    data: { labels, datasets: [
      { data: real, borderColor: color, borderWidth: 2, fill: "start", backgroundColor: fade },
      ...(o ? [{ data: next(o.p90), borderColor: clear, fill: "+1", backgroundColor: `${blue}1f` }, { data: next(o.p10), borderColor: clear },
        { data: next(o.p75), borderColor: clear, fill: "+1", backgroundColor: `${blue}38` }, { data: next(o.p25), borderColor: clear },
        { data: next(o.p50), borderColor: blue, borderWidth: 2.5 }] : []),
      ...(year >= 0 ? [{ data: next(o.paths[year]), borderColor: css("--ink"), borderWidth: 1.5 }] : []),
    ].map((d) => ({ pointRadius: 0, pointHoverRadius: 0, borderJoinStyle: "round", ...d })) },
    options: {
      layout: { padding: { right: o ? 78 : 0 } }, interaction: { mode: "index", intersect: false },
      scales: { x: { grid: { display: false }, border: { display: false }, ticks: { ...dateTicks(small ? 4 : 8, spanNow() > 2 ? { month: "short", year: "numeric" } : { month: "short", day: "numeric" }), color: css("--muted") } },
        y: { grid: { color: css("--line") }, border: { display: false }, ticks: { color: css("--muted"), maxTicksLimit: 6, callback: axisPrice } } },
      plugins: { legend: { display: false }, tooltip: { enabled: false, external: ({ tooltip: t }) => readChart(t.opacity ? t.dataPoints?.[0]?.dataIndex : null) } },
    },
  });
  Object.assign(c, { $now: now, $last: last, $ends: o && [["good year", o.p90[o.h]], ["middle", o.p50[o.h]], ["bad year", o.p10[o.h]]] });
  c.$read = { real, now, last, labels, o, year };
  c.update();
  readChart(null);
}
/** The line above the chart: what's under the pointer, or how to read the picture when nothing is. */
function readChart(i) {
  const r = today.line?.$read, el = $("#read"), q = quoteOf(today.sym) || { symbol: today.sym, currency: today.sym.startsWith("^") ? "" : undefined };
  if (!r) return void (el.textContent = "");
  const day = (k) => fmtDate(r.labels[k], { month: "short", day: "numeric", year: "numeric" });
  if (!isNum(i)) el.innerHTML = r.year >= 0 ? `<b>${today.year}</b> ended ${move(r.o.ends[r.year], 1)}` : r.o ? `Blue: the next ${AHEAD[ahead()].replace(/^1 /, "")} in past years` : `Too new to have past years`;
  else if (i <= r.now) el.innerHTML = `<b>${quotePrice(q, r.real[i])}</b> ${move((r.real[i] / r.real[0] - 1) * 100)} · ${day(i)}`;
  else {
    const k = i - r.now, v = r.year >= 0 ? r.o.paths[r.year][k] : r.o.p50[k];
    el.innerHTML = `${r.year >= 0 ? today.year : "Middle"} <b>${quotePrice(q, r.last * (1 + v / 100))}</b> ${move(v, 1)} · higher in ${r.o.steps[k].filter((x) => x > 0).length} of ${r.o.n} years · ${day(i)}`;
  }
}
function renderMain() {
  const s = today.season, o = outlook(), q = quoteOf(today.sym);
  $$("#spans button").forEach((b) => {
    const i = Number(b.dataset.span);
    b.setAttribute("aria-pressed", i === spanNow());
    b.disabled = !reaches(i);
    b.title = b.disabled ? `Prices for ${nameOf(today.sym)} only go back to ${fmtDate(s.recent.dates[0], { month: "short", year: "numeric" })}` : "";
  });
  const last = s && !s.error ? s.recent.values[s.recent.values.length - 1] : null, price = isNum(q?.price) ? q.price : last;
  $("#main-head").innerHTML = `<div><h1>${esc(nameOf(today.sym))}</h1><p class="quiet">${q?.live ? "Live" : q?.as_of ? `Closed ${fmtDate(q.as_of, { weekday: "short", month: "short", day: "numeric" })}` : /^[A-Z.]+$/.test(today.sym) ? esc(today.sym) : "&nbsp;"}</p></div>
    <div class="big"><b>${quotePrice(q || { symbol: today.sym }, price)}</b>${isNum(q?.change_pct) ? `<span>${dir(q.change_pct)}${move(q.change_pct)}</span>` : ""}</div>`;
  $("#main").classList.toggle("wait", !s);
  $("#chart-msg").textContent = s?.error || "";
  const box = $("#verdict"), bars = $("#year-bars");
  if (!o) {
    bars.innerHTML = "";
    box.innerHTML = !s ? `<div class="bone tall"></div><div class="bone"></div><div class="bone"></div><div class="bone"></div>` : `<h2>Past years</h2>${none(s.error || "This one hasn't traded long enough to compare with past years.")}<button type="button" class="btn-g" data-analyze="${esc(today.sym)}">Full analysis</button>`;
    return;
  }
  const share = (o.up / o.n) * 100, edge = share - o.base, date = new Date(`${s.date}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  const say = Math.abs(edge) < 10 ? "About the usual odds." : `${edge > 0 ? "Better" : "Worse"} than the usual odds.`;
  const row = (k, v) => `<div><dt>${k}</dt><dd>${v}</dd></div>`;
  box.innerHTML = `<h2>${AHEAD[ahead()]} from ${date}</h2>
    <p class="score"><b>${o.up}</b> of ${o.n} years</p><p class="say">${esc(theName(today.sym)).replace(/^t/, "T")} was higher. ${say}</p>
    <div class="gauge" role="img" aria-label="${share.toFixed(0)}% from this date, ${o.base.toFixed(0)}% from any date"><i style="width:${share.toFixed(1)}%"></i><u style="left:${o.base.toFixed(1)}%"></u></div>
    <div class="ends"><span>This date <b>${share.toFixed(0)}%</b></span><span>Any date <b>${o.base.toFixed(0)}%</b></span></div>
    <dl>${row("Middle year", move(o.p50[o.h], 1))}${row("Best", `${move(o.ends[o.best], 1)} <small>${s.years[o.best]}</small>`)}${row("Worst", `${move(o.ends[o.worst], 1)} <small>${s.years[o.worst]}</small>`)}${row("Usual dip on the way", move(o.dip, 1))}</dl>
    <h2>Years higher after</h2>
    <div class="odds">${AHEAD.map((label, i) => { const x = outlook(i); return `<div class="${i === ahead() ? "on" : ""}"><span>${label}</span><span class="track"><i style="width:${((x.up / x.n) * 100).toFixed(0)}%"></i></span><b>${x.up}/${x.n}</b></div>`; }).join("")}</div>
    <button type="button" class="btn-g main-btn" data-analyze="${esc(today.sym)}">Full analysis</button>
    <p class="quiet">A small sample: context, not a forecast.</p>`;
  const top = Math.max(0.1, ...o.ends), low = Math.max(0.1, ...o.ends.map((v) => -v)), unit = 100 / (top + low);
  bars.innerHTML = `<h2>Each year, ${AHEAD[ahead()]} on</h2><div class="bars" style="--n:${o.n};--zero:${(top * unit).toFixed(1)}%">${s.years.map((y, i) => { const v = o.ends[i];
    return `<button type="button" data-year="${y}" aria-pressed="${y === today.year}" aria-label="${y}: ${pct(v)}" title="${y}: ${pct(v)}"><span><i class="${v > 0 ? "up" : "down"}" style="${v > 0 ? `bottom:${(low * unit).toFixed(1)}%` : `top:${(top * unit).toFixed(1)}%`};height:${Math.max(1.5, Math.abs(v) * unit).toFixed(1)}%"></i></span><small>${String(y).slice(2)}</small></button>`; }).join("")}</div>`;
}

// ---------------------------------------------------------------- the calendar, movers, picks, headlines
function renderCalendar() {
  const d = today.sectors, el = $("#sectors"), s = today.season;
  if (!d) return;
  if (d.error) return void (el.innerHTML = none(d.error));
  const m = d.this_month, order = d.months.map((_, i) => (m + i) % 12);
  const flat = d.rows.flatMap((r) => r.mean).filter(isNum).map(Math.abs).sort(up), lim = flat[Math.floor(flat.length * 0.97)] || 1;
  const line = (r, cls = "") => `<tr class="${cls}"><th class="rowhead"><button type="button" class="link" data-sym="${esc(r.symbol)}" data-name="${esc(r.name)}">${esc(r.name)}</button></th>${order.map((j) => {
    const v = r.mean[j], a = isNum(v) ? Math.min(1, Math.abs(v) / lim) : 0;
    return `<td style="--a:${(a * 72).toFixed(0)}%;--c:var(${v >= 0 ? "--pos" : "--neg"})" title="${esc(r.name)}, ${MONTH_FULL[j]}: ${pct(v)} on average, up ${pct(r.win_rate[j], false, 0)} of years">${pct(v)}</td>`;
  }).join("")}</tr>`;
  const own = s && !s.error && s.years.length && !d.rows.some((r) => r.symbol === today.sym) ? line({ symbol: today.sym, name: nameOf(today.sym), mean: s.months.map((x) => x.mean), win_rate: s.months.map((x) => x.win_rate) }, "own") : "";
  el.innerHTML = `<div class="table-wrap"><table class="heatmap cal"><thead><tr><th></th>${order.map((j, k) => `<th class="${k ? "" : "now"}">${esc(d.months[j])}</th>`).join("")}</tr></thead><tbody>${own}${d.rows.map((r) => line(r)).join("")}</tbody></table></div>`;
}
const stockRow = (sym, name, a, b, mark, small = "") => `<button type="button" class="s-row" data-sym="${esc(sym)}" data-name="${esc(name || sym)}">${mark}<span class="who"><b>${esc(sym)}</b> ${name && name !== sym ? esc(name) : ""}</span><span class="n">${a}</span><span class="n">${b}</span>${small}</button>`;
function renderMovers() {
  $$("#dirs button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.dir === today.dir));
  if (!today.hot) return;
  const rows = today.hot.stocks.filter((s) => s.direction === today.dir).sort((a, b) => Math.abs(b.change_pct) - Math.abs(a.change_pct)).slice(0, 7);
  for (const s of rows) today.seen[s.symbol] = { symbol: s.symbol, name: s.name, price: s.price, change_pct: s.change_pct };
  $("#movers").innerHTML = rows.length ? rows.map((s) => stockRow(s.symbol, s.name, money(s.price), move(s.change_pct, 1), dir(s.change_pct))).join("") : none("None right now.");
}
function renderTodayPicks(d) {
  const good = d.picks.filter((p) => p.tone === "good").slice(0, 7);
  for (const p of good) today.seen[p.ticker] = { ...today.seen[p.ticker], symbol: p.ticker, name: p.name, price: p.price, currency: p.currency };
  $("#today-picks").innerHTML = good.length ? good.map((p) => stockRow(p.ticker, p.name, `${pct(p.prob_up_20d, false, 0)}`, move(p.expected_20d, 1), `<i class="dot-g"></i>`)).join("") : none("Nothing scores as favorable right now.");
}
function renderHeadlines(d) {
  const url = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  $("#headlines").innerHTML = d.items.length ? `<ul class="heads">${d.items.slice(0, 4).map((n) => `<li><a href="${esc(url(n.url))}" target="_blank" rel="noopener">${esc(n.title)}</a>
    <small>${esc([n.publisher, n.symbols?.slice(0, 2).join(", ")].filter(Boolean).join(" · "))}</small></li>`).join("")}</ul>` : none("No headlines right now.");
}

// ---------------------------------------------------------------- loading
function redraw() { renderMain(); drawChart(); }
async function show(sym, name) {
  const run = ++today.run, still = () => run === today.run;
  if (name && !quoteOf(sym)) today.seen[sym] = { symbol: sym, name };
  today.sym = sym; today.season = today.year = null;
  save("heroSym", sym);
  if (today.seen[sym]) save("heroSeen", JSON.stringify({ [sym]: { symbol: sym, name: today.seen[sym].name } }));
  renderList(); redraw();
  if (!$("#today-mode").hidden) newsTree((t) => t.show(sym));
  try { await fast(`/api/season?symbol=${encodeURIComponent(sym)}`, (s) => { today.season = s; redraw(); renderCalendar(); }, still); }
  catch (e) { if (still() && !today.season) { today.season = { error: e.message }; redraw(); renderCalendar(); } }
}
/** Board prices, for the tape on the other pages and the list on this one: every minute in market hours, else every 10. */
async function loadBoard() {
  clearTimeout(today.timer);
  try {
    await fast("/api/today", (b) => {
      const first = !today.board;
      today.board = b; state.board = b.board;
      renderTicker(tickerState.data);
      if (today.started) { renderList(); renderMain(); if (first) drawChart(); }
      $("#clock").textContent = b.clock.us_open ? "US market open" : b.clock.lse_open ? "London open" : "Markets closed";
    });
  } catch (e) { if (!today.board) $("#markets").innerHTML = none(`Prices unavailable: ${e.message}`); }
  const c = today.board?.clock;
  if (!document.hidden) today.timer = setTimeout(loadBoard, c && (c.us_open || c.lse_open) ? 60_000 : 600_000);
}
async function startToday() {
  today.started = true;
  const fail = (id) => (e) => { $(id).innerHTML = none(e.message); };
  show(today.sym);
  fast("/api/outlooks", (o) => { today.outlooks = o; renderList(); }).catch(() => { /* the list works without them */ });
  fast("/api/sectors", (d) => { today.sectors = d; renderCalendar(); }).catch(fail("#sectors"));
  fast("/api/hot", (d) => { today.hot = d; renderMovers(); }).catch(fail("#movers"));
  fast("/api/picks?years=5&market=us", renderTodayPicks).catch(fail("#today-picks"));
  const syms = [...new Set([...myPicks().slice(0, 6), "SPY", "QQQ"])];
  api(`/api/news?limit=12&symbols=${syms.map(encodeURIComponent).join(",")}`).then(renderHeadlines).catch(fail("#headlines"));
}
function showToday() {
  hostTree("today");                             // research.js: the news tree, for the chosen market
  if (!today.started) return startToday();
  renderList(); redraw();
  if (today.board && myPicks().some((t) => !today.board.mine.some((q) => q.symbol === t))) loadBoard();      // one was added on another page
}

// ---------------------------------------------------------------- header search: "/" to focus, then a ticker or a name
const search = { all: null, hits: [], at: -1 };
/** The stocks we know by heart that fit what's typed, best first. */
async function matches(text) {
  const q = text.trim().toLowerCase();
  if (!search.all) {
    try { search.all = Object.values(await api("/api/universe")).flat().filter((x, i, a) => a.findIndex((y) => y.ticker === x.ticker) === i); } catch { return []; }
  }
  const rank = (x) => { const t = x.ticker.toLowerCase(), n = x.name.toLowerCase(); return t === q ? 0 : t.startsWith(q) ? 1 : n.startsWith(q) ? 2 : n.includes(q) ? 3 : 9; };
  return q ? search.all.map((x) => [rank(x), x]).filter(([r]) => r < 9).sort((a, b) => a[0] - b[0]).map(([, x]) => x) : [];
}
async function suggest() {
  const typed = $("#site-q").value, hits = await matches(typed);
  if (typed !== $("#site-q").value) return;
  search.hits = hits.slice(0, 7);
  search.at = -1;
  drawSuggest();
}
function drawSuggest() {
  const el = $("#site-sug"), input = $("#site-q");
  el.hidden = !search.hits.length;
  input.setAttribute("aria-expanded", !el.hidden);
  el.innerHTML = search.hits.map((x, i) => `<div role="option" id="sug-${i}" class="${i === search.at ? "on" : ""}" aria-selected="${i === search.at}" data-ticker="${esc(x.ticker)}"><b>${esc(x.ticker)}</b><span>${esc(x.name)}</span><span class="small">${esc(x.sector || "")}</span></div>`).join("");
  if (search.at >= 0) input.setAttribute("aria-activedescendant", `sug-${search.at}`); else input.removeAttribute("aria-activedescendant");
}
function closeSuggest() { search.hits = []; search.at = -1; drawSuggest(); }
function openStock(ticker) {
  closeSuggest();
  $("#site-q").value = ""; $("#site-q").blur();
  showMode("analyze");
  $("#q").value = ticker;
  window.scrollTo({ top: 0 });
  runAnalyze(ticker);
}

/** From the header search: on this page a stock opens in the main panel, elsewhere in Analyze. */
function pickStock(ticker) {
  if ($("#today-mode").hidden) return openStock(ticker);
  const known = search.all?.find((x) => x.ticker === ticker);
  closeSuggest();
  $("#site-q").value = ""; $("#site-q").blur();
  show(ticker, known?.name);
}

$("#site-q").addEventListener("input", suggest);
$("#site-q").addEventListener("blur", () => setTimeout(closeSuggest, 150));
$("#site-q").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeSuggest(); e.target.blur(); }
  if ((e.key === "ArrowDown" || e.key === "ArrowUp") && search.hits.length) {
    e.preventDefault();
    const n = search.hits.length;
    search.at = e.key === "ArrowDown" ? (search.at + 1) % n : (search.at <= 0 ? n : search.at) - 1;
    drawSuggest();
  }
});
$("#site-sug").addEventListener("mousedown", (e) => { const o = e.target.closest("[data-ticker]"); if (o) { e.preventDefault(); pickStock(o.dataset.ticker); } });
$("#site-search").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#site-q").value.trim();
  if (!q) return;
  const hit = search.hits[search.at] || search.all?.find((x) => x.ticker.toLowerCase() === q.toLowerCase());
  if (hit) return pickStock(hit.ticker);
  closeSuggest();
  $("#site-q").value = ""; $("#site-q").blur();
  showMode("analyze");
  $("#q").value = q;
  startLookup(q);        // not one we know by heart: the usual "did you mean" step
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey || e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  e.preventDefault();
  $("#site-q").focus();
});

// ---------------------------------------------------------------- wiring
$("#today-mode").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.read) return toggleArticle(b);
  if (d.mine === "edit") { today.edit = !(today.edit && today.list === "mine"); today.list = "mine"; return renderList(); }
  if (d.mine === "add") return openAdd();
  if (d.mine === "shut") return shutAdd();
  if (d.mine) return editMine(d.mine, d.of);
  if (d.newsym && b.id === "tree-brief") { showMode("news"); window.scrollTo({ top: 0 }); $("#news-q").value = d.newsym; return loadNews(d.newsym, nameOf(d.newsym)); }
  if (d.newsym) return show(d.newsym);
  if (d.sym) { const beside = b.closest(".side"); show(d.sym, d.name); if (!beside) $("#main").scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); }
  else if (d.list) { today.list = d.list; today.edit = false; shutAdd(); renderList(); $("#markets").scrollTop = 0; }
  else if (d.span) { today.span = Number(d.span); save("heroSpan", d.span); redraw(); }
  else if (d.dir) { today.dir = d.dir; renderMovers(); }
  else if (d.year) {
    today.year = today.year === Number(d.year) ? null : Number(d.year);
    $$("#year-bars button").forEach((x) => x.setAttribute("aria-pressed", Number(x.dataset.year) === today.year));
    drawChart();
  }
  else if (d.analyze) openStock(d.analyze);
  else if (d.goto) { showMode(d.goto); window.scrollTo({ top: 0 }); }
});
window.addEventListener("themechange", () => { if (!$("#today-mode").hidden) drawChart(); });
document.addEventListener("visibilitychange", () => { if (document.hidden) clearTimeout(today.timer); else loadBoard(); });
loadBoard();
if (!$("#today-mode").hidden) showToday();
