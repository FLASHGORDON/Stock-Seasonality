"use strict";
// Dashboard tabs added after app.js: Investors (13F holdings from SEC EDGAR, via trader-copycat's reader) and News
// (stories read by the local model, brokers and SEC 8-K filings, for any stock, currency or commodity). Uses app.js's helpers ($, api, esc, table...).

const INVESTOR_QUICK = ["Berkshire", "Pershing Square", "Bridgewater", "ARK", "Scion", "Duquesne", "Appaloosa", "Baupost"];
const inv = { results: null, holdings: null, scores: null };
const newsState = { sym: null, name: null };

window.onModeShown = (mode) => {
  if (mode === "investors" && !$("#inv-known").innerHTML) renderInvestorQuick();
  if (mode === "news" && !newsState.sym) renderNewsQuick();
  if (mode === "news") { loadNewsletters(); newsMode().catch(() => {}); hostTree("news"); }
};
// The 3D tree (news-tree.js) brings three.js with it, so it's loaded the first time the News tab opens.
// There's one, and it moves to the page being shown: small on Today, for the chosen market, or whole on News.
let treeOn = "";
function hostTree(page) {
  if (treeOn === page) return newsTree((t) => t.open());
  treeOn = page;
  $(page === "today" ? "#today-tree" : "#news-split").append($("#news-tree"));
  newsTree((t) => t.host(page === "today", page === "today" ? today.sym : $("#news-split").classList.contains("on") ? newsState.sym : null));
}
const newsTree = (use) => import("/static/news-tree.js").then(use).catch((e) => console.error("News tree:", e));

// ---------------------------------------------------------------- investors
function renderInvestorQuick() {
  $("#inv-known").innerHTML = `<span class="small">Well-known:</span>` +
    INVESTOR_QUICK.map((q) => `<button type="button" class="chip" data-invq="${esc(q)}">${esc(q)}</button>`).join("");
}

async function searchInvestors(q) {
  const el = $("#inv-results");
  loading(el, `Looking for “${q}” among SEC 13F filers…`);
  try {
    inv.results = await api(`/api/investors?q=${encodeURIComponent(q)}`);
    const rows = inv.results.results;
    if (rows.length === 1) return loadInvestor(rows[0].cik);
    el.innerHTML = `<div class="card"><h3>${rows.length ? "Pick the filer" : `No 13F filers match “${esc(q)}”`}</h3>
      ${inv.results.note ? `<p class="small">${esc(inv.results.note)} <a href="/settings">Open Settings</a></p>` : ""}
      <div class="alt-list">${rows.map((r) => `<button type="button" class="alt" data-cik="${esc(r.cik)}"><b>${esc(r.name)}</b>
        ${r.person ? `<span class="small">${esc(r.person)}</span>` : ""} <span class="small">CIK ${esc(r.cik.replace(/^0+/, ""))}</span></button>`).join("")}</div></div>`;
  } catch (e) { errorBox(el, e.message); }
}

async function loadInvestor(cik) {
  const el = $("#inv-holdings");
  $("#inv-results").innerHTML = "";
  inv.scores = null;
  loading(el, "Reading the latest 13F-HR from SEC EDGAR… about 5 seconds the first time.");
  try {
    inv.holdings = await api(`/api/investors/${encodeURIComponent(cik)}`);
    renderInvestor();
  } catch (e) {
    errorBox(el, e.message);
    if (/settings|name and email/i.test(e.message)) el.insertAdjacentHTML("beforeend", `<p class="small"><a href="/settings">Open Settings</a> to add your SEC contact.</p>`);
  }
}

function invChangeChips(label, rows, cls) {
  if (!rows.length) return "";
  return `<p class="small" style="margin:6px 0 2px"><b class="${cls}">${label}</b> ${rows.map((r) =>
    `<button type="button" class="chip" ${r.ticker ? `data-pick="${esc(r.ticker)}"` : "disabled"} title="${esc(r.name)}${isNum(r.change_pct) ? ` · ${r.change_pct > 0 ? "+" : ""}${r.change_pct}% shares` : ""}">${esc(r.ticker || r.name)}</button>`).join(" ")}</p>`;
}

function renderInvestor() {
  const h = inv.holdings, m = h.meta, el = $("#inv-holdings");
  const ageDays = Math.round((Date.now() - Date.parse(`${m.period}T00:00:00`)) / 86_400_000);
  const score = inv.scores && new Map(inv.scores.map((r) => [r.ticker, r]));
  const mine = myPicks();
  const rows = h.positions.map((p, i) => {
    const s = score?.get(p.ticker), d = s?.dip;
    return [i + 1,
      { html: p.ticker ? `<button type="button" class="link" data-pick="${esc(p.ticker)}" title="Check it with your picks rules">${esc(p.ticker)}</button>${p.ticker_check ? " *" : ""}` : "–", num: false },
      { v: p.name, num: false }, `${p.pct.toFixed(2)}%`, big(p.value), shares(p.shares),
      s ? { html: `<span class="badge ${s.tone}">${TONE[s.tone]}</span>`, num: false } : "",
      d ? { html: `<span class="badge ${d.tone}">${TONE[d.tone]}</span>`, num: false } : "",
      s ? (s.tradable === false ? { v: "no", num: false, cls: "neg" } : s.tradable ? "yes" : "–") : "",
      p.ticker ? { html: mine.includes(p.ticker) ? `<span class="small">✓ listed</span>`
        : `<button type="button" class="secondary sm" data-addpick="${esc(p.ticker)}" title="Add to my list: ranked with the picks every time">＋ My list</button>`, num: false } : ""];
  });
  const c = h.changes;
  el.innerHTML = `<div class="card">
    <div class="result-head"><div><h2>${esc(m.filer)} <span class="sub">CIK ${esc(m.cik.replace(/^0+/, ""))}</span></h2>
      <div class="sub">Holdings as of <b>${fmtDate(m.period, YMD)}</b> (${ageDays} days ago), filed ${fmtDate(m.filed, YMD)} ·
        ${h.positions_count} positions worth ${big(h.total)} · <a href="${esc(m.info_table_url)}" target="_blank" rel="noopener">13F ${esc(m.accession)} ↗</a></div></div>
      <button class="primary" id="inv-score" ${h.positions.some((p) => p.ticker) ? "" : "disabled"}>${inv.scores ? "↻ Re-score" : "Score with my picks rules"}</button></div>
    ${m.prior_period ? `<h3 style="margin-top:12px">Since ${fmtDate(m.prior_period, YMD)}</h3>
      ${invChangeChips("New", c.NEW, "pos")}${invChangeChips("Sold out", c["SOLD OUT"], "neg")}${invChangeChips("Added", c.ADDED, "")}${invChangeChips("Trimmed", c.TRIMMED, "")}` : ""}
    ${m.notes?.length ? `<p class="small">${m.notes.map(esc).join("<br>")}</p>` : ""}</div>
    <div class="card"><h3>Top ${h.positions.length} stock holdings</h3>
      ${table(["#", "Ticker", "Name", "% of 13F", "Value", "Shares", "Buy strength", "Buy the dip", "On T212", ""], rows, { numFrom: 3 })}
      <p class="legend-note">${inv.scores ? `Scored ${esc(inv.scores_at)} with the same checks as Stock picks. ` : ""}* = ticker matched by name; check it.
        Click a ticker to see its full verdict. ${h.options.length ? `Options and other rows (not copied): ${h.options.map((o) => `${esc(o.name)} ${esc(o.kind)}`).join(", ")}.` : ""}</p>
      <ul class="small">${h.caveats.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`;
}

async function scoreInvestor(btn) {
  const tickers = inv.holdings.positions.map((p) => p.ticker).filter(Boolean).slice(0, 30);
  btn.disabled = true;
  btn.textContent = `Scoring ${tickers.length} stocks… a few seconds`;
  try {
    const d = await api(`/api/picks/score?tickers=${encodeURIComponent(tickers.join(","))}&years=${state.years}`);
    inv.scores = d.rows;
    inv.scores_at = d.fetched_at;
    renderInvestor();
  } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Score with my picks rules"; }
}

function showPick(ticker) {
  showMode("picks");
  $("#pick-q").value = ticker;
  checkPick(ticker);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

$("#inv-form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#inv-q").value.trim(); if (q) searchInvestors(q); });
$("#investors-mode").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-invq], [data-cik], [data-pick], [data-addpick], #inv-score");
  if (!b) return;
  if (b.dataset.invq) { $("#inv-q").value = b.dataset.invq; searchInvestors(b.dataset.invq); }
  else if (b.dataset.cik) loadInvestor(b.dataset.cik);
  else if (b.dataset.pick) showPick(b.dataset.pick);
  else if (b.dataset.addpick) {
    b.disabled = true;
    try { setMyPicks((await postJSON("/api/picks/mine", { ticker: b.dataset.addpick, years: state.years })).tickers); toast(`${b.dataset.addpick} added to your list`); renderInvestor(); }
    catch (err) { toast(err.message, true); b.disabled = false; }
  } else if (b.id === "inv-score") scoreInvestor(b);
});

// ---------------------------------------------------------------- news
function renderNewsQuick() {
  const fav = (state.picks ? styledPicks().filter((p) => p.tone === "good").map((p) => p.ticker) : []).slice(0, 6);
  const syms = [...new Set([...myPicks(), ...fav])].slice(0, 10);
  const extra = [["^FTSE", "FTSE 100"], ["GC=F", "Gold"], ["SI=F", "Silver"], ["CL=F", "Oil"], ["GBPINR=X", "GBP/INR"], ["EURUSD=X", "EUR/USD"]];
  $("#news-quick").innerHTML = `<span class="small">Quick:</span>` +
    [...syms.map((t) => [t, t]), ...extra].map(([t, l]) => `<button type="button" class="chip" data-newsym="${esc(t)}">${esc(l)}</button>`).join("");
}

// The search box takes a stock or a question. Stories are read by the news desk (seasonality/newsdesk): the page shows
// what's stored straight away, waits while the stock's unread stories are read, then asks for the brief or the answer.
let newsRun = 0;   // a newer search makes an older one stop polling
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const DESK_WAIT = 90 * 1000;   // answer from what's been read by then

// ---- Without the local model (Ollama not running, model missing, or NEWSDESK=off): the original news tab, headlines and
// broker actions for one stock. deskOff says why; "" while the model is there.
let deskOff = "";
const HINT = {
  desk: "A model on this computer reads each story and keeps what happened, with its source. Opinion, predictions and stock lists are set aside. It can misread a story, so open the source before acting on it.",
  plain: "Yahoo Finance headlines, plus the company's SEC 8-K filings from the last 120 days when it files with the SEC (red flags such as restatements or delisting notices are marked). UK stocks also get BBC, City AM and This is Money stories.",
};
async function newsMode() {
  const s = await api("/api/newsdesk/status");
  deskOff = s.ok ? "" : s.note;
  $("#news-hint").textContent = s.ok ? HINT.desk : HINT.plain;
  $('label[for="news-q"]').textContent = s.ok ? "Ask the news, or name a stock" : "News for a stock, currency or commodity";
  $("#news-q").placeholder = s.ok ? "NVDA, gold, or a question: why is Nvidia falling?" : "Ticker, company, currency or commodity, e.g. NVDA, GBP to INR, gold";
  return s.ok;
}

// ---- The page is split. With a stock: brokers and company filings on the left, the news tree turned to it on the right, and
// the brief underneath. Without one: the latest news on the left, each story showing its company on the tree, and the
// answer to a question on top.
function splitNews(on) {
  const split = $("#news-split"), out = $("#news-out");
  if (on === split.classList.contains("on")) return;
  split.classList.toggle("on", on);
  $("#news-company").classList.toggle("latest", !on);
  $("#news-company").setAttribute("aria-label", on ? "Brokers and company filings" : "Latest news");
  if (on) {
    split.after(out);
    $("#news-form").scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });     // both panes in the window
  } else { split.before(out); companyShown = ""; latestShown = ""; latestPane(); }
}
let stories = null, latestShown = "";
/** news-tree.js: the stories on the tree, on every load. */
window.onTreeStories = (d) => { stories = d; latestPane(); };
function latestPane() {
  const pane = $("#news-company");
  if (!stories || !pane.classList.contains("latest")) return;
  const names = new Map(stories.companies.map((c) => [c.ticker, c.name || c.ticker])), rows = stories.items.filter((i) => i.type !== "broker" && !i.aside);
  const html = `<div class="result-head"><h2>Latest news</h2></div>
    <p class="small">Point at a story to find its company on the tree. Click to open it there.</p>
    <div class="late-list">${rows.map((i) => `<button type="button" class="late ${esc(i.effect)}" data-late="${esc(i.id)}" data-on="${esc(i.tickers.join(" "))}">
      <small><b>${esc(i.tickers.map((t) => names.get(t)).join(", "))}</b> · ${whenHtml(i.published)}</small><span>${i.effect === "neutral" ? "" : `<span class="arrow">${ARROW[i.effect]}</span> `}${esc(i.finding)}</span></button>`).join("")
      || `<p class="small">No stories yet. They come in while the app runs; <code>main.py news</code> fetches the last 7 days.</p>`}</div>`;
  if (html !== latestShown) {                    // leave the reader's place alone when nothing changed
    const at = $(".late-list", pane)?.scrollTop || 0;
    pane.innerHTML = latestShown = html;
    $(".late-list", pane).scrollTop = at;
  }
  if (!rows.some((i) => i.id === pointing)) pointAt(rows[0]?.id);        // the newest, until the reader points at another
  else markLate();
}
let pointing = null, turned = { sym: null, sel: null };
function pointAt(id) {
  pointing = id || null;
  markLate();
  newsTree((t) => t.point(pointing));
}
/** The row the tree is showing: the open story, or the one pointed at. With a company chosen there, its other stories too. */
function markLate() {
  $$("#news-company .late").forEach((b) => {
    b.classList.toggle("sel", b.dataset.late === (turned.sym ? turned.sel : pointing));
    b.classList.toggle("here", !!turned.sym && b.dataset.on.split(" ").includes(turned.sym));
  });
}
/** news-tree.js: what the tree is turned to. */
window.onTreeTurn = (sym, sel) => {
  const other = sym !== turned.sym;
  turned = { sym, sel };
  markLate();
  const box = $("#news-company .late-list"), row = box && sym && (box.querySelector(".sel") || (other && box.querySelector(".here")));
  if (row && (row.offsetTop < box.scrollTop || row.offsetTop + row.offsetHeight > box.scrollTop + box.clientHeight)) box.scrollTop = row.offsetTop - 40;
};
for (const type of ["mouseover", "focusin"]) $("#news-company").addEventListener(type, (e) => { const b = e.target.closest("[data-late]"); if (b && b.dataset.late !== pointing) pointAt(b.dataset.late); });
$("#news-company").addEventListener("click", (e) => { const b = e.target.closest("[data-late]"); if (b) { pointAt(b.dataset.late); newsTree((t) => t.pick(b.dataset.late)); } });
let companyShown = "";
async function companyPane(sym, name) {
  splitNews(true);
  newsTree((t) => t.show(sym));
  if (companyShown === sym) return;              // already there, e.g. the model went away while the page was filling
  companyShown = sym;
  const pane = $("#news-company"), q = encodeURIComponent(sym), here = () => companyShown === sym;
  pane.innerHTML = `<div class="result-head"><h2>${esc(name || sym)} <span class="sub">${name ? esc(sym) : ""}</span></h2>
      <button type="button" class="secondary sm" data-unsplit>Close</button></div>
    <div class="row"><button type="button" class="secondary sm" data-pick="${esc(sym)}">Check it in Stock picks</button>
      <button type="button" class="secondary sm" data-analyze="${esc(sym)}">Full analysis</button></div>
    <div id="company-brokers"><p class="desk-status"><span class="spinner inline"></span>What brokers are saying…</p></div>
    <div id="company-filings"><p class="desk-status"><span class="spinner inline"></span>Company filings…</p></div>`;
  const none = (title, text) => `<section class="brokers"><h3>${title}</h3><p class="small">${esc(text)}</p></section>`;
  // Each fills in as it arrives: brokers don't wait for the SEC
  api(`/api/brokers/${q}`).then((b) => (b.status === "ok" ? brokersHtml(b) : none("What brokers are saying", b.note || "No analyst coverage.")),
    (e) => none("What brokers are saying", e.message)).then((html) => { if (here()) $("#company-brokers").innerHTML = html; });
  api(`/api/filings/${q}`).then((f) => (f.status === "ok" ? `<section class="brokers">${fundamentalsHtml(f)}</section>` : f.rns || f.status === "no_contact"
    ? `<section class="brokers"><h3>Company filings</h3>${fundamentalsHtml(f)}</section>` : none("Company filings", f.note || "Not available.")),
    (e) => none("Company filings", e.message)).then((html) => { if (here()) $("#company-filings").innerHTML = html; });
}
/** news-tree.js: another company was chosen in the tree. A stock's page beside it follows. */
window.onTreeCompany = (sym, name) => {
  if (sym && sym !== newsState.sym && $("#news-split").classList.contains("on")) { $("#news-q").value = sym; loadNews(sym, name); }
};

async function plainSearch(q) {
  const out = $("#news-out"), run = ++newsRun;
  loading(out, `Looking up “${q}”…`);
  try {
    const { match, alternatives } = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
    if (run !== newsRun) return;
    if (match) return plainNews(match.ticker, match.name);
    if (alternatives.length === 1) return plainNews(alternatives[0].ticker, alternatives[0].name);
    splitNews(false);
    out.innerHTML = alternatives.length
      ? `<div class="card confirm-card"><h3>Which one?</h3><div class="alt-list">${altButtons(alternatives)}</div></div>`
      : `<div class="card error">Nothing found for “${esc(q)}”.</div>`;
  } catch (e) { errorBox(out, e.message); }
}

async function plainNews(sym, name) {
  const out = $("#news-out"), run = ++newsRun;
  Object.assign(newsState, { sym, name });
  companyPane(sym, name);
  loading(out, `Headlines for ${sym}…`);
  try {
    const n = await api(`/api/news?limit=50&brokers=1&symbols=${encodeURIComponent(sym)}`);
    if (run !== newsRun) return;
    const items = n.items.map((it) => it.type === "broker" ? brokerItemHtml(it) : `<li style="margin-bottom:8px"><a href="${esc(it.url)}" target="_blank" rel="noopener"><b>${esc(it.title)}</b></a>
        <div class="small">${esc(it.publisher)}${it.published ? ` · ${esc(new Date(it.published).toLocaleString())}` : ""}
        ${it.symbols.filter((s) => s !== sym).slice(0, 4).map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("")}</div>
        ${it.summary ? `<div class="small">${esc(it.summary.slice(0, 240))}${it.summary.length > 240 ? "…" : ""}</div>` : ""}
        <button type="button" class="secondary sm" data-read="${esc(it.url)}" aria-expanded="false" style="margin-top:4px">Read ▾</button>
        <div class="article" hidden></div></li>`).join("");
    out.innerHTML = `<div class="card">${deskOff ? `<p class="desk-status warn">${esc(deskOff)} Showing the plain headlines.</p>` : ""}<h2>Headlines and broker actions <span class="sub">${esc(sym)}</span></h2>
        <div class="sub">Yahoo Finance · updated ${esc(n.updated)}</div>
      ${items ? `<ul style="list-style:none;padding:0;margin:12px 0 0">${items}</ul>` : `<p class="small">No recent headlines.</p>`}</div>`;
  } catch (e) { errorBox(out, e.message); }
}

async function searchNews(q) {
  const out = $("#news-out"), run = ++newsRun;
  const t0 = performance.now();
  if (/[\s?]/.test(q)) splitNews(false);         // a question, most likely: its answer goes on top
  loading(out, `Looking up “${q}”…`);
  try {
    if (!(await newsMode())) return run === newsRun ? plainSearch(q) : undefined;
    if (run !== newsRun) return;
    const d = await api(`/api/newsdesk/find?q=${encodeURIComponent(q)}&on=${encodeURIComponent(newsState.sym || "")}`);
    if (run !== newsRun) return;
    if (d.question) return askNews(d.question, d.symbols, t0);
    if (d.symbols.length) return loadNews(d.symbols[0].ticker, d.symbols[0].name, t0);
    splitNews(false);
    out.innerHTML = d.alternatives.length
      ? `<div class="card confirm-card"><h3>Which one?</h3><div class="alt-list">${altButtons(d.alternatives)}</div></div>`
      : `<div class="card error">Nothing found for “${esc(q)}”.</div>`;
  } catch (e) { if (run === newsRun) { splitNews(false); errorBox(out, e.message); } }
}

const leftHtml = (d) => (d && d.counts.waiting ? `<p class="desk-status">${d.counts.waiting} ${d.counts.waiting === 1 ? "story is" : "stories are"} still being read; search again in a minute to include them.</p>` : "");
const since = (t0) => Math.round(performance.now() - t0) / 1000;      // for Settings → Metrics
const postAsk = (body) => api("/api/newsdesk/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const chipsHtml = (syms, skip) => syms.filter((s) => s !== skip).slice(0, 5).map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("");
const whenHtml = (iso) => (iso ? esc(new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleString([], iso.length === 10 ? { dateStyle: "medium" } : { dateStyle: "medium", timeStyle: "short" })) : "");
const sourceLink = (s, text) => (s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)}">${esc(text)}</a>` : `<span title="${esc(s.title)}">${esc(text)}</span>`);

function pointsHtml(a, asked) {
  const by = new Map(a.sources.map((s) => [s.n, s]));
  const note = asked && !a.answered ? `<p class="small">The stored news doesn't answer that${a.points.length ? ". The closest it has:" : "."}</p>`
    : !a.points.length ? `<p class="small">Nothing worth reporting in the stored news.</p>` : "";
  return `${note}${a.points.length ? `<ul class="bullets desk-points">${a.points.map((p) => `<li>${esc(p.text)}
    <span class="cites">${p.sources.map((n) => by.get(n)).filter(Boolean).map((s) => sourceLink(s, s.publisher || "source")).join(" · ")}</span></li>`).join("")}</ul>` : ""}`;
}
function itemHtml(it, sym) {
  return `<li class="desk-item ${esc(it.effect)}"><div><b><span class="arrow" title="${it.effect === "good" ? "Rating or target raised" : it.effect === "bad" ? "Rating or target cut" : ""}">${ARROW[it.effect] || "•"}</span> ${esc(it.finding)}</b></div>
    ${it.facts.length ? `<ul class="desk-facts">${it.facts.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
    <div class="small">${sourceLink(it, it.publisher || "source")} · ${whenHtml(it.published)}${it.also.length ? ` · also ${it.also.map((s) => sourceLink(s, s.publisher || "source")).join(", ")}` : ""}${it.basis === "summary" ? " · from the feed's summary, the page couldn't be read" : ""}${chipsHtml(it.tickers, sym)}
    ${it.url ? `<button type="button" class="secondary sm" data-read="${esc(it.url)}" aria-expanded="false">Read ▾</button><div class="article" hidden></div>` : ""}</div></li>`;
}
function skippedHtml(rows) {
  return rows.length ? `<details class="desk-skipped"><summary>${rows.length} ${rows.length === 1 ? "story" : "stories"} set aside</summary><ul>${rows.map((r) =>
    `<li>${sourceLink(r, r.title)} <span class="small">${esc(r.publisher)} · ${esc(r.reason)}</span></li>`).join("")}</ul></details>` : "";
}
function deskNote(d) {
  if (!d.status.ok) return "";
  const n = d.counts.waiting;
  return n ? `<p class="desk-status"><span class="spinner inline"></span>Reading ${n} new ${n === 1 ? "story" : "stories"} (about ${Math.max(10, Math.ceil(n * 9 / 10) * 10)} seconds)…</p>` : "";
}

// Poll one stock until its stories are read; draw(d) after every answer. Returns the last answer, or null if superseded.
async function readUp(sym, run, draw) {
  const until = Date.now() + DESK_WAIT;
  for (;;) {
    const d = await api(`/api/newsdesk/stock/${encodeURIComponent(sym)}`);
    if (run !== newsRun) return null;
    draw(d);
    if (!d.status.ok || !d.counts.waiting || Date.now() > until) return d;
    await pause(3000);
    if (run !== newsRun) return null;
  }
}

async function askNews(question, symbols, t0 = performance.now()) {
  const out = $("#news-out"), run = ++newsRun, syms = symbols.map((s) => s.ticker);
  splitNews(false);
  if (syms.length === 1) Object.assign(newsState, { sym: syms[0], name: symbols[0].name });
  out.innerHTML = `<div class="card"><h2>${esc(question)}</h2>
    <div class="sub">${syms.length ? `From stored news on${chipsHtml(syms)}` : "From the stored news on every stock you follow"}</div>
    <div id="desk-wait"></div><div id="desk-answer"></div></div>`;
  let last = null;
  try {
    for (const s of syms) {
      last = await readUp(s, run, (d) => { $("#desk-wait").innerHTML = deskNote(d); });
      if (!last) return;
      if (!last.status.ok) return loadNews(s, "");      // the model went away meanwhile: the plain headlines
    }
    $("#desk-answer").innerHTML = `<p class="desk-status"><span class="spinner inline"></span>Writing the answer…</p>`;
    const a = await postAsk({ symbols: syms, question, waited: since(t0) });
    if (run !== newsRun) return;
    $("#desk-wait").innerHTML = leftHtml(last);
    $("#desk-answer").innerHTML = pointsHtml(a, true);
  } catch (e) { if (run === newsRun) $("#desk-answer").innerHTML = `<p class="desk-status warn">${esc(e.message)}</p>`; }
}

async function loadNews(sym, name, t0 = performance.now()) {
  const out = $("#news-out"), run = ++newsRun;
  try { if (!(await newsMode())) return run === newsRun ? plainNews(sym, name) : undefined; }
  catch (e) { return errorBox(out, e.message); }
  if (run !== newsRun) return;
  Object.assign(newsState, { sym, name });
  companyPane(sym, name);
  out.innerHTML = `<div class="card"><h2>Brief <span class="sub">${esc(name || sym)}</span></h2>
    <div id="desk-wait"><p class="desk-status"><span class="spinner inline"></span>Fetching the latest…</p></div>
    <div id="desk-answer"></div><div id="desk-items"></div></div>`;
  let shown = "";
  const draw = (d) => {
    $("#desk-wait").innerHTML = deskNote(d);
    const html = (d.items.length ? `<h3 style="margin-top:16px">What happened</h3><ul class="desk-list">${d.items.map((it) => itemHtml(it, sym)).join("")}</ul>` : "") + skippedHtml(d.skipped)
      + (d.found || d.items.length || d.skipped.length ? "" : `<p class="small">Yahoo Finance has no stories for ${esc(sym)}.</p>`);
    if (html !== shown) { $("#desk-items").innerHTML = html; shown = html; }   // leaves an opened story alone when nothing changed
  };
  try {
    const d = await readUp(sym, run, draw);
    if (!d) return;
    if (!d.status.ok) return loadNews(sym, name);      // the model went away meanwhile: the plain headlines
    $("#desk-answer").innerHTML = `<p class="desk-status"><span class="spinner inline"></span>Writing the brief…</p>`;
    const a = await postAsk({ symbols: [sym], name: name || "", waited: since(t0) });
    if (run !== newsRun) return;
    $("#desk-wait").innerHTML = leftHtml(d);
    $("#desk-answer").innerHTML = pointsHtml(a, false);
  } catch (e) { if (run === newsRun) $("#desk-answer").innerHTML = `<p class="desk-status warn">${esc(e.message)}</p>`; }
}

// ---------------------------------------------------------------- investors' own newsletters (/api/newsletters)
// Michael Burry's Cassandra Unchained: since Scion stopped filing 13Fs, it's where he says what he's buying and shorting.
let lettersAt = 0;
async function loadNewsletters() {
  if (Date.now() - lettersAt < 15 * 60 * 1000) return;
  lettersAt = Date.now();
  try {
    const d = await api("/api/newsletters");
    const f = d.feeds[0];
    $("#news-letters").innerHTML = `<div class="card"><div class="result-head"><div><h2>${esc(f.author)} <span class="sub">${esc(f.name)}</span></h2>
        <div class="sub">His Substack, newest posts first · paid posts open at Substack · updated ${esc(d.updated)}</div></div>
        <div class="row"><a class="secondary" href="${esc(f.home)}" target="_blank" rel="noopener">Open the newsletter ↗</a></div></div>
      ${d.items.length ? `<ul style="list-style:none;padding:0;margin:8px 0 0">${d.items.map((it) => `<li style="margin-bottom:8px">
        <a href="${esc(it.url)}" target="_blank" rel="noopener"><b>${esc(it.title)}</b></a>
        <div class="small">${it.published ? esc(new Date(it.published).toLocaleString()) : ""}${it.symbols.map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("")}</div>
        ${it.summary ? `<div class="small">${esc(it.summary)}</div>` : ""}
        <button type="button" class="secondary sm" data-read="${esc(it.url)}" aria-expanded="false" style="margin-top:4px">Read ▾</button>
        <div class="article" hidden></div></li>`).join("")}</ul>` : `<p class="small">No posts in the last 30 days, or the feed couldn't be read.</p>`}</div>`;
  } catch (e) {
    lettersAt = 0;
    $("#news-letters").innerHTML = "";
  }
}

// ---------------------------------------------------------------- what brokers are saying (/api/brokers)
const MOOD = { warming: ["good", "Warming"], cooling: ["bad", "Cooling"], mixed: ["mixed", "Mixed"], quiet: ["mixed", "Quiet"] };
const ARROW = { good: "▲", bad: "▼", neutral: "•" };
function brokerItemHtml(it) {
  return `<li style="margin-bottom:8px" class="broker-item ${esc(it.tone)}"><b><span class="arrow">${ARROW[it.tone] || "•"}</span> ${esc(it.title)}</b>
    <div class="small"><span class="tag-broker">Broker</span> ${it.published ? esc(new Date(it.published).toLocaleString()) : ""}</div></li>`;
}
function brokersHtml(b) {
  const [cls, label] = MOOD[b.mood] || MOOD.quiet;
  const pct = (x, d = 1) => (isNum(x) ? `${x > 0 ? "+" : ""}${x.toFixed(d)}%` : "–");
  const c = b.consensus || [];
  const bar = (r) => `<div class="cons-bar" title="${r.strongBuy + r.buy} buy · ${r.hold} hold · ${r.sell + r.strongSell} sell">
      <span class="buy" style="flex:${r.strongBuy + r.buy}"></span><span class="hold" style="flex:${r.hold}"></span><span class="sell" style="flex:${r.sell + r.strongSell || 0.0001}"></span></div>`;
  const when = { "0m": "Now", "-1m": "1 month ago", "-2m": "2 months ago", "-3m": "3 months ago" };
  const cur = b.currency === "USD" ? "$" : "";     // a London company may report in pounds, dollars or euros
  const est = (b.estimates || []).map((e) => `<tr><td>${esc(e.label)}</td><td>${cur}${e.eps.toFixed(2)}</td>
      <td class="${e.change_30d_pct > 0 ? "pos" : e.change_30d_pct < 0 ? "neg" : ""}">${pct(e.change_30d_pct)}</td>
      <td class="${e.change_90d_pct > 0 ? "pos" : e.change_90d_pct < 0 ? "neg" : ""}">${pct(e.change_90d_pct)}</td>
      <td>${e.up_30d ?? "–"} / ${e.down_30d ?? "–"}</td></tr>`).join("");
  const sur = (b.surprises || []).map((s) => `<tr><td>${esc(s.quarter)}</td><td>${cur}${s.estimate.toFixed(2)}</td><td>${cur}${s.actual.toFixed(2)}</td>
      <td class="${s.surprise_pct > 0 ? "pos" : s.surprise_pct < 0 ? "neg" : ""}">${pct(s.surprise_pct)}</td></tr>`).join("");
  return `<section class="brokers">
    <div class="result-head"><h3>What brokers are saying</h3><span class="badge ${cls}">${label}</span></div>
    <ul class="takeaways">${b.takeaways.map((l) => `<li class="${esc(l.tone)}">${esc(l.text)}</li>`).join("")}</ul>
    <div class="broker-grid">
      ${c.length ? `<div><h4>Ratings</h4>${c.map((r) => `<div class="cons-row"><span>${when[r.period] || esc(r.period)}</span>${bar(r)}<span>${r.buy_pct.toFixed(0)}% buy</span></div>`).join("")}</div>` : ""}
      ${est ? `<div><h4>EPS estimates</h4><table class="mini"><tr><th></th><th>Now</th><th>30 days</th><th>90 days</th><th>Raised / cut</th></tr>${est}</table></div>` : ""}
      ${sur ? `<div><h4>Earnings surprises</h4><table class="mini"><tr><th>Quarter</th><th>Estimate</th><th>Actual</th><th>Surprise</th></tr>${sur}</table></div>` : ""}
    </div>
    ${(b.actions || []).length ? `<details><summary>All ${b.actions.length} broker actions in the last 90 days</summary>
      <ul style="list-style:none;padding:0;margin:8px 0 0">${b.actions.map(brokerItemHtml).join("")}</ul></details>` : ""}
    <p class="legend-note">${esc(b.source)}. Ratings and targets are the firms' public calls, not their research notes; targets are often wrong.</p>
  </section>`;
}

// Expand a headline with the story's opening 300-400 words (/api/article), and collapse it again.
const articles = new Map();  // url -> article response
async function toggleArticle(btn) {
  const box = btn.nextElementSibling, open = btn.getAttribute("aria-expanded") === "true";
  btn.setAttribute("aria-expanded", String(!open));
  btn.textContent = open ? "Read ▾" : "Hide ▴";
  box.hidden = open;
  if (open || box.dataset.loaded) return;
  box.textContent = "Reading the article…";
  let a = articles.get(btn.dataset.read);
  if (!a) {
    try { a = await api(`/api/article?url=${encodeURIComponent(btn.dataset.read)}`); articles.set(btn.dataset.read, a); }
    catch (e) { a = { status: "unavailable", reason: e.message }; }
  }
  box.dataset.loaded = a.status === "ok" ? "1" : "";
  box.innerHTML = a.status === "ok"
    ? `${a.text.split(/\n+/).map((p) => `<p class="story-text">${esc(p)}</p>`).join("")}
       <p class="legend-note">${a.words} words${a.truncated ? ", the opening of the story" : ""} · <a href="${esc(a.url)}" target="_blank" rel="noopener">Continue at the source ↗</a></p>`
    : `<p class="legend-note">${esc(a.reason || "Couldn't read this one")}. <a href="${esc(btn.dataset.read)}" target="_blank" rel="noopener">Open it at the source ↗</a></p>`;
}

$("#news-form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#news-q").value.trim(); if (q) searchNews(q); });
$("#news-mode").addEventListener("click", (e) => {
  const r = e.target.closest("[data-read]");
  if (r) return toggleArticle(r);
  if (e.target.closest("[data-unsplit]")) {
    newsRun++;                                   // stop filling the page that's being closed
    Object.assign(newsState, { sym: null, name: null });
    $("#news-q").value = $("#news-out").innerHTML = "";
    splitNews(false);
    return newsTree((t) => t.all());
  }
  const b = e.target.closest("[data-newsym], .alt[data-ticker], [data-pick], [data-analyze]");
  if (!b) return;
  if (b.dataset.newsym) { $("#news-q").value = b.dataset.newsym; loadNews(b.dataset.newsym); }
  else if (b.dataset.ticker) loadNews(b.dataset.ticker);
  else if (b.dataset.pick) showPick(b.dataset.pick);
  else if (b.dataset.analyze) { showMode("analyze"); $("#q").value = b.dataset.analyze; runAnalyze(b.dataset.analyze); }
});

// ---------------------------------------------------------------- Ideas link: open cases from the background analyst
async function refreshIdeasLink() {
  const a = document.getElementById("ideas-link");
  if (!a) return;
  try {
    const d = await (await fetch("/api/ideas")).json();
    a.innerHTML = d.open ? `Ideas <span class="count">${Number(d.open)}</span>` : "Ideas";
    a.classList.toggle("new", d.new > 0);
    a.title = d.new ? `${d.new} new case${d.new === 1 ? "" : "s"} from the background analyst`
      : "Opportunities the background analyst found";
  } catch { /* server restarting */ }
}
refreshIdeasLink();
setInterval(refreshIdeasLink, 2 * 60 * 1000);

// app.js opened the page in the address before this file had loaded.
window.onModeShown(document.documentElement.dataset.view);
