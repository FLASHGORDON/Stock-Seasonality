"use strict";
// The Investors tab (13F holdings from SEC EDGAR, via trader-copycat's reader), and what only the dashboard's News tab has: news-page.js is the
// rest of it. Uses app.js's helpers ($, api, esc, table...).

const inv = { results: null, holdings: null, scores: null };

const loadLiveNotes = liveNotes($("#news-live"), () => !$("#news-mode").hidden && !document.hidden);
const loadInvestors = investorsView($("#inv-analysis"), () => !$("#investors-mode").hidden && !document.hidden, { fund: (cik) => { loadInvestor(cik); window.scrollTo({ top: 0, behavior: "smooth" }); }, stock: (t) => showPick(t) });
/** One fund's page takes the place of the analysis, until it's closed. */
function fundOpen(on) {
  $("#inv-analysis").hidden = on;
  if (!on) $("#inv-holdings").innerHTML = $("#inv-results").innerHTML = "";
}
window.onModeShown = (mode) => {
  if (mode === "investors") loadInvestors();
  if (mode === "news" && !newsState.sym) renderNewsQuick();
  if (mode === "news") { loadLiveNotes(); loadNewsletters(); newsMode().catch(() => {}); newsStock($("#news-split").classList.contains("on") ? newsState.sym : null, newsState.name || ""); }
};

// ---------------------------------------------------------------- investors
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
  fundOpen(true);
  $("#inv-results").innerHTML = "";
  inv.scores = null;
  loading(el, "Reading the latest 13F-HR from SEC EDGAR… about 5 seconds the first time.");
  try {
    inv.holdings = await api(`/api/investors/${encodeURIComponent(cik)}`);
    renderInvestor();
  } catch (e) {
    errorBox(el, e.message);
    $("#inv-analysis").hidden = false;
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
  el.innerHTML = `<button type="button" class="link iv-back" id="inv-back">← All investors</button><div class="card">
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
  const b = e.target.closest("[data-cik], [data-pick], [data-addpick], #inv-score, #inv-back");
  if (!b) return;
  if (b.id === "inv-back") fundOpen(false);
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
