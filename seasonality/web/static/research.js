"use strict";
// Dashboard tabs added after app.js: Investors (13F holdings from SEC EDGAR, via trader-copycat's reader) and News
// (headlines plus SEC 8-K filings for any stock, currency or commodity). Uses app.js's helpers ($, api, esc, table...).

const INVESTOR_QUICK = ["Berkshire", "Pershing Square", "Bridgewater", "ARK", "Scion", "Duquesne", "Appaloosa", "Baupost"];
const inv = { results: null, holdings: null, scores: null };
const newsState = { sym: null, name: null };

window.onModeShown = (mode) => {
  if (mode === "investors" && !$("#inv-known").innerHTML) renderInvestorQuick();
  if (mode === "news" && !newsState.sym) renderNewsQuick();
  if (mode === "news") loadNewsletters();
};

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
  $('.mode[data-mode="picks"]').click();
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
  const extra = [["GC=F", "Gold"], ["SI=F", "Silver"], ["CL=F", "Oil"], ["GBPINR=X", "GBP/INR"], ["EURUSD=X", "EUR/USD"]];
  $("#news-quick").innerHTML = `<span class="small">Quick:</span>` +
    [...syms.map((t) => [t, t]), ...extra].map(([t, l]) => `<button type="button" class="chip" data-newsym="${esc(t)}">${esc(l)}</button>`).join("");
}

async function searchNews(q) {
  const out = $("#news-out");
  loading(out, `Looking up “${q}”…`);
  try {
    const { match, alternatives } = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
    if (match) return loadNews(match.ticker, match.name);
    if (alternatives.length === 1) return loadNews(alternatives[0].ticker, alternatives[0].name);
    out.innerHTML = alternatives.length
      ? `<div class="card confirm-card"><h3>Which one?</h3><div class="alt-list">${altButtons(alternatives)}</div></div>`
      : `<div class="card error">Nothing found for “${esc(q)}”.</div>`;
  } catch (e) { errorBox(out, e.message); }
}

async function loadNews(sym, name) {
  const out = $("#news-out");
  Object.assign(newsState, { sym, name });
  loading(out, `Headlines${/[=^.]/.test(sym) ? "" : " and SEC filings"} for ${sym}…`);
  try {
    const [n, f, b] = await Promise.all([api(`/api/news?limit=50&brokers=1&symbols=${encodeURIComponent(sym)}`),
                                         api(`/api/filings/${encodeURIComponent(sym)}`).catch(() => null),
                                         api(`/api/brokers/${encodeURIComponent(sym)}`).catch(() => null)]);
    const items = n.items.map((it) => it.type === "broker" ? brokerItemHtml(it) : `<li style="margin-bottom:8px"><a href="${esc(it.url)}" target="_blank" rel="noopener"><b>${esc(it.title)}</b></a>
        <div class="small">${esc(it.publisher)}${it.published ? ` · ${esc(new Date(it.published).toLocaleString())}` : ""}
        ${it.symbols.filter((s) => s !== sym).slice(0, 4).map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("")}</div>
        ${it.summary ? `<div class="small">${esc(it.summary.slice(0, 240))}${it.summary.length > 240 ? "…" : ""}</div>` : ""}
        <button type="button" class="secondary sm" data-read="${esc(it.url)}" aria-expanded="false" style="margin-top:4px">Read ▾</button>
        <div class="article" hidden></div></li>`).join("");
    out.innerHTML = `<div class="card"><div class="result-head"><div><h2>${esc(name || sym)} <span class="sub">${esc(sym)}</span></h2>
        <div class="sub">Yahoo Finance headlines and broker actions · updated ${esc(n.updated)}</div></div>
        <div class="row"><button class="secondary" data-pick="${esc(sym)}">Check it in Stock picks</button>
          <button class="secondary" data-analyze="${esc(sym)}">Full analysis</button></div></div>
      ${b && b.status === "ok" ? brokersHtml(b) : ""}
      ${items ? `<h3 style="margin-top:16px">Headlines and broker actions</h3><ul style="list-style:none;padding:0;margin:8px 0 0">${items}</ul>` : `<p class="small">No recent headlines.</p>`}
      ${f && f.status !== "not_company" ? fundamentalsHtml(f) : ""}</div>`;
  } catch (e) { errorBox(out, e.message); }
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
  const est = (b.estimates || []).map((e) => `<tr><td>${esc(e.label)}</td><td>$${e.eps.toFixed(2)}</td>
      <td class="${e.change_30d_pct > 0 ? "pos" : e.change_30d_pct < 0 ? "neg" : ""}">${pct(e.change_30d_pct)}</td>
      <td class="${e.change_90d_pct > 0 ? "pos" : e.change_90d_pct < 0 ? "neg" : ""}">${pct(e.change_90d_pct)}</td>
      <td>${e.up_30d ?? "–"} / ${e.down_30d ?? "–"}</td></tr>`).join("");
  const sur = (b.surprises || []).map((s) => `<tr><td>${esc(s.quarter)}</td><td>$${s.estimate.toFixed(2)}</td><td>$${s.actual.toFixed(2)}</td>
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
    ? `<p style="margin:8px 0;font-size:15px;line-height:1.6;max-width:72ch">${esc(a.text)}</p>
       <p class="legend-note">${a.words} words${a.truncated ? ", the opening of the story" : ""} · <a href="${esc(a.url)}" target="_blank" rel="noopener">Continue at the source ↗</a></p>`
    : `<p class="legend-note">${esc(a.reason || "Couldn't read this one")}. <a href="${esc(btn.dataset.read)}" target="_blank" rel="noopener">Open it at the source ↗</a></p>`;
}

$("#news-form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#news-q").value.trim(); if (q) searchNews(q); });
$("#news-mode").addEventListener("click", (e) => {
  const r = e.target.closest("[data-read]");
  if (r) return toggleArticle(r);
  const b = e.target.closest("[data-newsym], .alt[data-ticker], [data-pick], [data-analyze]");
  if (!b) return;
  if (b.dataset.newsym) { $("#news-q").value = b.dataset.newsym; loadNews(b.dataset.newsym); }
  else if (b.dataset.ticker) loadNews(b.dataset.ticker);
  else if (b.dataset.pick) showPick(b.dataset.pick);
  else if (b.dataset.analyze) { $('.mode[data-mode="analyze"]').click(); $("#q").value = b.dataset.analyze; runAnalyze(b.dataset.analyze); }
});

// ---------------------------------------------------------------- Ideas link: open cases from the background analyst
async function refreshIdeasLink() {
  const a = document.getElementById("ideas-link");
  if (!a) return;
  try {
    const d = await (await fetch("/api/ideas")).json();
    a.textContent = d.open ? `💡 Ideas ${d.open}` : "💡 Ideas";
    a.classList.toggle("new", d.new > 0);
    a.title = d.new ? `${d.new} new case${d.new === 1 ? "" : "s"} from the background analyst`
      : "Opportunities the background analyst found";
  } catch { /* server restarting */ }
}
refreshIdeasLink();
setInterval(refreshIdeasLink, 2 * 60 * 1000);
