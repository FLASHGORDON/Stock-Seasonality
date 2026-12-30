"use strict";
// The News page: search for a stock or ask a question, the answer as it's written, the Filings and News briefs, investors' newsletters. The
// dashboard and the desktop widget (widget.html) share it, with news-view.js, news-view.css and the same markup. Each brings its own helpers
// ($, $$, api, esc, isNum, pct, fmtDate, quotePrice, axisPrice, loading, errorBox, altButtons, fundamentalsHtml) and newsHost, what differs.
const newsState = { sym: null, name: null };

// The search box takes a stock or a question. Stories are read by the news desk (seasonality/newsdesk): the page shows
// what's stored straight away, waits while the stock's unread stories are read, then asks for the brief or the answer.
let newsRun = 0;   // a newer search makes an older one stop polling
let asking = null; // the question being answered: aborting it stops the model as well
function nextRun() { asking?.abort(); asking = null; return ++newsRun; }
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const DESK_WAIT = 90 * 1000;   // answer from what's been read by then

// ---- Without the local model (Ollama not running, model missing, or NEWSDESK=off): the original news tab, headlines and
// broker actions for one stock. deskOff says why; "" while the model is there.
let deskOff = "";
const HINT = {
  desk: "A model on this computer reads each story and keeps what happened, with its source. Opinion, predictions and stock lists are set aside. Filings answers come from the company's own SEC filings of the last year. With live notes on, what was said on Bloomberg in the last 24 hours is used too. The model can misread either, so open the source before acting on it.",
  plain: "Yahoo Finance headlines, and the company's SEC filings of the last year when it files with the SEC (red flags such as restatements or delisting notices are marked). UK stocks also get BBC, City AM and This is Money stories.",
};
async function newsMode() {
  const s = await api("/api/newsdesk/status");
  deskOff = s.ok ? "" : s.note;
  $("#news-hint").textContent = s.ok ? HINT.desk : HINT.plain;
  $('label[for="news-q"]').textContent = s.ok ? "Ask the filings and the news, or name a stock" : "Filings and news for a stock, currency or commodity";
  $("#news-q").placeholder = s.ok ? "NVDA, gold, or a question: how much debt does Nvidia have?" : "Ticker, company, currency or commodity, e.g. NVDA, GBP to INR, gold";
  return s.ok;
}

// ---- The page (news-view.js). With a stock: its price with the broker ratings, and what happened beside it. Without one: what happened to
// every stock you follow. An answer opens above What happened, which slides down. #news-out is under a stock, with the Filings and News
// panes and a brief in each; without one it's on top, for "Which one?" and errors.
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let waiting = null;    // the changes to make once the old layout has faded
/** Change the page's layout: everything under the search box fades out, changes, and fades in. What's changed meanwhile joins it, in order. */
function crossFade(change, moves = true) {
  if (waiting) return void waiting.push(change);
  if (!moves || still() || document.hidden) return change();
  const all = waiting = [change], box = $("#news-below"), out = box.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 160, easing: "ease", fill: "forwards" });
  setTimeout(() => {
    waiting = null;
    out.cancel();
    box.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 450, easing: "ease" });
    all.forEach((c) => c());
  }, 170);
}
function splitNews(on) { crossFade(() => setSplit(on), on !== $("#news-split").classList.contains("on")); }
function setSplit(on) {
  const split = $("#news-split"), out = $("#news-out");
  if (on === split.classList.contains("on")) return;
  split.classList.toggle("on", on);
  if (on) {
    split.after(out);
    $("#news-form").scrollIntoView({ block: "nearest", behavior: still() ? "auto" : "smooth" });     // both panes in the window
  } else { split.before(out); newsStock(null); }
}
function companyPane(sym, name) { crossFade(() => { setSplit(true); newsStock(sym, name || ""); }, !$("#news-split").classList.contains("on")); }
// ---- The Filings pane (seasonality/filings): a year of the company's SEC filings, stored here, that the model answers from
/** The two panes, side by side: what the filings say, and what the news says. */
const panesHtml = (sub, news) => `<div class="panes">
  <section class="card" id="filings-pane" aria-labelledby="filings-h"><h2 id="filings-h">Filings <span class="sub">${sub}</span></h2>
    <div id="file-wait"></div><div id="file-answer" aria-live="polite"></div><div id="file-numbers"></div><div id="file-items"></div></section>
  <section class="card" id="news-pane" aria-labelledby="news-h"><h2 id="news-h">News <span class="sub">${sub}</span></h2>${news}</section></div>`;
const waitHtml = (text) => `<p class="desk-status"><span class="spinner inline"></span>${esc(text)}</p>`;
function filingHtml(f) {
  return `<li class="desk-item"><div><b>${esc(f.title)}</b> <span class="tag-form">${esc(f.form)}</span></div>
    <div class="small"><a href="${esc(f.url)}" target="_blank" rel="noopener">SEC</a> · ${whenHtml(f.filed)}${f.state === "stored" ? "" : ` · ${esc(f.note || "not read yet")}`}
    ${f.state === "stored" ? `<button type="button" class="secondary sm" data-filing="${esc(f.accession)}" aria-expanded="false">Read ▾</button><div class="article filing" hidden></div>` : ""}</div></li>`;
}
const filingList = (rows) => `<ul class="desk-list">${rows.map(filingHtml).join("")}</ul>`;
function filingsHtml(d) {
  const list = filingList, first = d.filings.slice(0, 8), more = d.filings.slice(8);
  return (d.insiders ? `<h3>Insiders</h3>${d.insiders.text.split(/ (?=In the last 12 months)/).map((x) => `<p class="small insiders">${esc(x)}</p>`).join("")}` : "")
    + (d.insider_filings.length ? `<details class="desk-skipped"><summary>Latest insider filings</summary>${list(d.insider_filings)}</details>` : "")
    + (first.length ? `<h3 style="margin-top:16px">Filed in the last year</h3>${list(first)}` : "")
    + (more.length ? `<details class="desk-skipped"><summary>${more.length} earlier ${more.length === 1 ? "filing" : "filings"}</summary>${list(more)}</details>` : "");
}
/** Have each company's new filings read; say(text) while it waits, each(d) after every look. -> {have: the companies with filings, notes: what
 *  went wrong or is unfinished, none: none of them files with the SEC}, or null once another search has started. */
async function readFilings(syms, question, run, say, each = () => {}) {
  const have = [], notes = [];
  let left = 0, none = 0;
  for (const s of syms) {
    const until = Date.now() + DESK_WAIT;
    for (;;) {
      const d = await api(`/api/library/stock/${encodeURIComponent(s)}?q=${encodeURIComponent(question)}`);
      if (run !== newsRun) return null;
      if (d.status === "none") { none++; break; }
      if (d.status !== "ok") { notes.push(`${esc(d.note)}${d.status === "no_contact" ? ` <a href="/settings">Open Settings</a>` : ""}`); break; }
      each(d);
      const n = d.counts.waiting, wait = !d.listed || n;
      if (!wait || Date.now() > until || d.last_error) {
        have.push(s);
        left += n;
        if (d.last_error && wait) notes.push(esc(d.last_error));
        break;
      }
      say(d.listed ? `Reading ${n} ${s} ${n === 1 ? "filing" : "filings"} (about ${Math.max(10, Math.ceil(n * 0.5 / 10) * 10)} seconds)…` : `Asking SEC what ${s} has filed…`);
      await pause(1500);
      if (run !== newsRun) return null;
    }
  }
  if (left) notes.push(`${left} ${left === 1 ? "filing is" : "filings are"} still being read; search again in a minute to include ${left === 1 ? "it" : "them"}.`);
  return { have, notes: [...new Set(notes)], none: !!syms.length && none === syms.length };
}
/** Fill a stock's Filings pane: read what's new, list it, then the brief. Runs beside the news. `ask`: is the model there? */
async function filingsPane(sym, name, run, t0, ask = true) {
  const current = () => run === newsRun;
  try {
    let shown = "";
    const got = await readFilings([sym], "", run, (text) => { $("#file-wait").innerHTML = waitHtml(text); }, (d) => {
      const html = filingsHtml(d);
      if (html !== shown) $("#file-items").innerHTML = shown = html;
    });
    if (!got) return;
    if (got.none) {             // an index, a currency: nothing to show here. A UK company: where it announces its news
      const f = await api(`/api/filings/${encodeURIComponent(sym)}`).catch(() => ({}));
      if (!current()) return;
      if (!f.rns) return $("#filings-pane").remove();
      $("#file-wait").innerHTML = "";
      $("#file-items").innerHTML = `<p class="small">${esc(f.note)} <a href="${esc(f.rns)}" target="_blank" rel="noopener">RNS on Investegate ↗</a></p>`;
      return;
    }
    api(`/api/filings/${encodeURIComponent(sym)}`).then((f) => { if (current() && f.status === "ok") $("#file-numbers").innerHTML = fundamentalsHtml(f, false); }).catch(() => {});
    $("#file-wait").innerHTML = got.notes.map((n) => `<p class="desk-status">${n}</p>`).join("");
    if (!ask || !got.have.length) return;
    $("#file-answer").innerHTML = waitHtml("Writing the brief…");
    const a = await postAsk({ symbols: got.have, name: name || "", scope: "filings", waited: since(t0) });
    if (current()) $("#file-answer").innerHTML = pointsHtml(a, "filings");
  } catch (e) { if (current()) { $("#file-answer").innerHTML = `<p class="desk-status warn">${esc(e.message)}</p>`; } }
}
const filingTexts = new Map();
async function toggleFiling(btn) {
  const box = btn.nextElementSibling, open = btn.getAttribute("aria-expanded") === "true";
  btn.setAttribute("aria-expanded", String(!open));
  btn.textContent = open ? "Read ▾" : "Hide ▴";
  box.hidden = open;
  if (open || box.dataset.loaded) return;
  box.textContent = "Opening the filing…";
  try {
    const id = btn.dataset.filing, f = filingTexts.get(id) || await api(`/api/library/filing/${encodeURIComponent(id)}`);
    filingTexts.set(id, f);
    let section = "";
    box.innerHTML = `<div class="filing-text">${f.passages.map((p) => {
      const head = p.section && p.section !== section ? `<h4>${esc(p.section)}</h4>` : "";
      section = p.section;
      return `${head}<p>${esc(p.text)}</p>`;
    }).join("")}</div><p class="legend-note">${f.total > f.passages.length ? `The first ${f.passages.length} of ${f.total} parts; the model can search them all. ` : ""}<a href="${esc(f.url)}" target="_blank" rel="noopener">Read it at SEC ↗</a></p>`;
    box.dataset.loaded = "1";
  } catch (e) { box.innerHTML = `<p class="legend-note">${esc(e.message)}</p>`; }
}
async function plainSearch(q) {
  const out = $("#news-out"), run = nextRun();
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
  const out = $("#news-out"), run = nextRun();
  closeAnswer();
  Object.assign(newsState, { sym, name });
  companyPane(sym, name);
  out.innerHTML = panesHtml(esc(name || sym), `<div id="plain-news">${waitHtml("Headlines…")}</div>`);
  filingsPane(sym, name, run, performance.now(), false);
  try {
    const n = await api(`/api/news?limit=50&brokers=1&symbols=${encodeURIComponent(sym)}`);
    if (run !== newsRun) return;
    const items = n.items.map((it) => it.type === "broker" ? brokerItemHtml(it) : `<li style="margin-bottom:8px"><a href="${esc(it.url)}" target="_blank" rel="noopener"><b>${esc(it.title)}</b></a>
        <div class="small">${esc(it.publisher)}${it.published ? ` · ${esc(new Date(it.published).toLocaleString())}` : ""}
        ${it.symbols.filter((s) => s !== sym).slice(0, 4).map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("")}</div>
        ${it.summary ? `<div class="small">${esc(it.summary.slice(0, 240))}${it.summary.length > 240 ? "…" : ""}</div>` : ""}
        <button type="button" class="secondary sm" data-read="${esc(it.url)}" aria-expanded="false" style="margin-top:4px">Read ▾</button>
        <div class="article" hidden></div></li>`).join("");
    $("#plain-news").innerHTML = `${deskOff ? `<p class="desk-status warn">${esc(deskOff)} Showing the plain headlines.</p>` : ""}
        <div class="sub">Headlines and broker actions · Yahoo Finance · updated ${esc(n.updated)}</div>
      ${items ? `<ul style="list-style:none;padding:0;margin:12px 0 0">${items}</ul>` : `<p class="small">No recent headlines.</p>`}`;
  } catch (e) { if (run === newsRun) $("#plain-news").innerHTML = `<p class="desk-status warn">${esc(e.message)}</p>`; }
}

/** Typed like a question. The server decides; this only says whether to open the answer's card while it does. */
const asksSomething = (q) => /\?\s*$|^(what|whats|why|how|when|who|which|where|is|are|was|were|did|does|do|has|have|had|will|can|could|should|any)\s/i.test(q);
let searches = 0;
async function searchNews(q) {
  const out = $("#news-out"), run = nextRun(), mine = ++searches, go = $("#news-form .primary");
  const t0 = performance.now(), failed = (html) => { closeAnswer(); splitNews(false); out.innerHTML = html; };
  if (!asksSomething(q)) closeAnswer();
  else if ($("#news-split").classList.contains("on")) openAnswer(q, "Finding the stock it's about…");     // otherwise once the page has made room for it
  go.setAttribute("aria-busy", "true"); go.textContent = "Searching…";
  try {
    if (!(await newsMode())) { if (run === newsRun) { closeAnswer(); plainSearch(q); } return; }
    if (run !== newsRun) return;
    const d = await api(`/api/newsdesk/find?q=${encodeURIComponent(q)}&on=${encodeURIComponent(newsState.sym || "")}`);
    if (run !== newsRun) return;
    if (d.question) return askNews(d.question, d.symbols, t0, "", d.tv);
    if (d.symbols.length) return loadNews(d.symbols[0].ticker, d.symbols[0].name, t0);
    failed(d.alternatives.length
      ? `<div class="card confirm-card"><h3>Which one?</h3><div class="alt-list">${altButtons(d.alternatives)}</div></div>`
      : `<div class="card error">Nothing found for “${esc(q)}”.</div>`);
  } catch (e) { if (run === newsRun) { failed(""); errorBox(out, e.message); } }
  finally { if (mine === searches) { go.removeAttribute("aria-busy"); go.textContent = "Search"; } }
}

const leftHtml = (d) => (d && d.counts.waiting ? `<p class="desk-status">${d.counts.waiting} ${d.counts.waiting === 1 ? "story is" : "stories are"} still being read; search again in a minute to include them.</p>` : "");
const since = (t0) => Math.round(performance.now() - t0) / 1000;      // for Settings → Metrics
const postAsk = (body) => api("/api/newsdesk/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const chipsHtml = (syms, skip) => syms.filter((s) => s !== skip).slice(0, 5).map((s) => ` <button type="button" class="chip" data-newsym="${esc(s)}">${esc(s)}</button>`).join("");
const whenHtml = (iso) => (iso ? esc(new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleString([], iso.length === 10 ? { dateStyle: "medium" } : { dateStyle: "medium", timeStyle: "short" })) : "");
const sourceLink = (s, text) => (s.kind === "live" ? `<button type="button" class="ln-link" data-tv="${esc(s.text)}" aria-expanded="false" title="Show what was said">${esc(text)}, ${esc(new Date(s.published).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }))}</button>` : s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)}">${esc(text)}</a>` : `<span title="${esc(s.title)}">${esc(text)}</span>`);

function pointsHtml(a, from = "news") {
  const by = new Map(a.sources.map((s) => [s.n, s]));
  return a.points.length ? `<ul class="bullets desk-points">${a.points.map((p) => `<li>${esc(p.text)}
    <span class="cites">${p.sources.map((n) => by.get(n)).filter(Boolean).map((s) => sourceLink(s, s.publisher || "source")).join(" · ")}</span></li>`).join("")}</ul>`
    : `<p class="small">Nothing worth reporting in the stored ${from}.</p>`;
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

// ---- A question's answer, above What happened. Everything in it opens by growing (.unfold), so what's below slides instead of jumping.
function grow(inside, into) {
  const box = document.createElement("div");
  box.className = "unfold";
  box.innerHTML = `<div>${inside}</div>`;
  into.append(box);
  box.offsetHeight;                              // drawn closed first, or there's nothing to open from
  box.classList.add("in");
  return box.firstElementChild;
}
// The answer can go on as a conversation: each follow-up is a turn under the last, and the bar to ask from stays at the end. The server keeps
// what was said (by chat.id, in Settings → Metrics), so a follow-up can say "that". A search from the box on top starts a new one.
let chat = null;       // {id, turn, on: the tickers it's about}
const turnBox = () => $("#news-answer .ask-turn:last-child");
const TURN = `<div class="ask-about"></div><div class="ask-found" aria-live="polite"></div><div class="ask-status" role="status"></div>`;
function openAnswer(question, status) {
  const box = $("#news-answer"), open = box.classList.contains("in");
  box.firstElementChild.innerHTML = `<section class="card asked${open ? " swap" : ""}" aria-label="Answer"><div class="ask-head"><h2>${esc(question)}</h2><button type="button" class="ask-close" data-unask aria-label="Close the answer">×</button></div>
    <div class="ask-log"><div><div class="ask-turn">${TURN}</div></div></div></section>`;
  chat = { id: [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join(""), turn: 1, on: [] };
  askStatus(status, true);
  nv.byHand = false;
  crossFade(() => { box.offsetHeight; box.classList.add("in"); }, false);
}
function closeAnswer() { crossFade(() => $("#news-answer").classList.remove("in"), false); }
$("#news-answer").addEventListener("transitionend", (e) => { if (e.target.id === "news-answer" && !e.target.classList.contains("in")) e.target.firstElementChild.innerHTML = ""; });
/** One line that changes its words in place while it waits; what's left to say when it's done. */
function askStatus(text, busy, notes = []) {
  const box = $(".ask-status", turnBox()), line = $(".in .ask-wait span", box);
  if (busy && line) { if (line.textContent !== text) line.textContent = text; return; }
  if (busy) { box.innerHTML = `<div class="unfold in"><div><p class="ask-wait"><i></i><span>${esc(text)}</span></p></div></div>`; return; }
  const old = line?.closest(".unfold");
  if (old) { old.classList.remove("in"); setTimeout(() => old.remove(), 700); }
  if (!busy && (text || notes.length)) grow(`${text ? `<p>${esc(text)}</p>` : ""}${notes.map((n) => `<p class="small">${n}</p>`).join("")}`, box);
}
/** Ask, and hear each sentence as soon as it's written and checked. -> the whole answer */
async function streamAsk(body, signal, onPoint) {
  const res = await fetch("/api/newsdesk/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, stream: true }), signal });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`);
  const read = res.body.getReader(), text = new TextDecoder();
  for (let held = ""; ;) {
    const { done, value } = await read.read();
    held += done ? text.decode() : text.decode(value, { stream: true });
    const lines = held.split("\n");
    held = lines.pop();
    for (const l of lines) {
      if (!l.trim()) continue;
      const d = JSON.parse(l);
      if (d.error) throw new Error(d.error);
      if (d.done) return d.done;
      onPoint(d.point, d.sources);
    }
    if (done) throw new Error("The answer was cut off.");
  }
}
/** A sentence, a word after the other. */
const wordsHtml = (text) => { const w = text.split(" "), gap = Math.min(28, 1100 / w.length); return w.map((x, i) => `<span class="word" style="animation-delay:${Math.round(150 + i * gap)}ms">${esc(x)}</span>`).join(" "); };

/** The bar under the answer. It comes with the first one, and waits while the next is written; you can already type. */
function askBar(ready) {
  const bar = $("#news-answer .ask-more");
  if (bar) return void ($("button", bar).disabled = !ready);
  if (ready) grow(`<form class="ask-more"><input name="more" type="text" maxlength="500" autocomplete="off" placeholder="Ask a follow-up…" aria-label="Ask a follow-up"><button type="submit" class="btn primary">Ask</button></form>`, $("#news-answer .asked"));
}
/** Where there are two columns, a conversation scrolls inside its card, so the columns stay together. Elsewhere the page scrolls to the new question. */
function followTurn(log) {
  const turn = turnBox();
  let moved = false;
  if (!matchMedia("(min-width: 1081px)").matches) return turn.scrollIntoView({ block: "start", behavior: still() ? "auto" : "smooth" });
  if (!log.classList.contains("long")) { log.style.maxHeight = `${log.offsetHeight}px`; log.offsetHeight; log.classList.add("long"); log.style.maxHeight = ""; }
  const stop = () => { moved = true; watch.disconnect(); }, watch = new ResizeObserver(() => {
    if (!turn.isConnected || turn !== turnBox()) return watch.disconnect();
    if (!moved) log.scrollTop = Math.min(turn.offsetTop, log.scrollHeight - log.clientHeight);
  });
  for (const e of ["wheel", "touchmove", "pointerdown", "keydown"]) log.addEventListener(e, stop, { once: true, passive: true });
  watch.observe(log);
  watch.observe(log.firstElementChild);
}
async function askMore(question) {
  const run = nextRun(), t0 = performance.now(), log = $("#news-answer .ask-log"), turn = document.createElement("div");
  turn.className = "ask-turn";
  turn.innerHTML = `<h2>${esc(question)}</h2>${TURN}`;
  log.firstElementChild.append(turn);
  chat.turn++;
  nv.byHand = false;
  askBar(false);
  askStatus("Finding the stock it's about…", true);
  followTurn(log);
  try {
    if (!(await newsMode())) throw new Error(deskOff);
    const d = await api(`/api/newsdesk/find?chat=${chat.id}&turn=${chat.turn}&q=${encodeURIComponent(question)}&on=${encodeURIComponent(chat.on.join(","))}`);
    if (run === newsRun) await askNews(question, d.symbols, t0, d.means || question, d.tv);
  } catch (e) { if (run === newsRun) { askStatus("", false, [esc(e.message)]); askBar(true); } }
}

/** A question: the filings and the news are asked separately, and each gets a part of the card only once it has something to say. The stock it's about is on the page around it. */
async function askNews(question, symbols, t0 = performance.now(), more = "", tv = false) {      // more: a follow-up, as a full question; tv: only what was said on Bloomberg
  const run = nextRun(), syms = symbols.map((s) => s.ticker), first = symbols[0], current = () => run === newsRun, { signal } = (asking = new AbortController());
  if (!more) {
    if (first) companyPane(first.ticker, first.name); else splitNews(false);
    const card = $("#news-answer.in .asked h2");
    if (card?.textContent !== question || $$("#news-answer .ask-turn").length > 1 || $("#news-answer .ask-found").childElementCount || $("#news-answer .ask-about").childElementCount) openAnswer(question, "Looking in the filings and the news…");
  } else if (first && !syms.includes(nv.sym)) companyPane(first.ticker, first.name);      // a follow-up about another stock: the page goes along
  const mine = turnBox(), { id, turn } = chat, shown = more && syms.includes(nv.sym) ? nv.sym : first?.ticker, same = syms.join() === chat.on.join();
  chat.on = syms;
  $("#news-out").innerHTML = "";
  if (!more || shown !== nv.sym) Object.assign(newsState, { sym: first?.ticker || null, name: first?.name || null });
  if (!more || !same) $(".ask-about", mine).innerHTML = !first ? "About every stock you follow" : syms.length === 1 ? `About ${esc(first.name || first.ticker)}` : `About ${symbols.map((s) => `<button type="button" class="chip" data-about="${esc(s.ticker)}" data-name="${esc(s.name)}" aria-pressed="${s.ticker === shown}">${esc(s.name || s.ticker)}</button>`).join(" ")}`;

  if (more && more !== question) grow(`<p>Read as: ${esc(more)}</p>`, $(".ask-about", mine));
  const ask = { question, chat: id, turn, ...(more ? { means: more } : {}) };

  const doing = { filings: "Looking in the SEC filings…", news: tv ? "Looking in what was said on Bloomberg…" : "Looking in the news…" }, parts = {}, notes = [];
  if (tv) delete doing.filings;
  let noFilings = false;
  const draw = () => {
    const busy = Object.values(doing).filter(Boolean);
    if (busy.length) return askStatus(busy.length === 2 && Object.keys(parts).length === 0 ? "Looking in the filings and the news…" : busy[0], true);
    askStatus(Object.keys(parts).length ? "" : notes.length ? "No answer found in what could be checked." : tv ? "That wasn't in what Bloomberg said in the last 24 hours while live notes were on." : more ? "Nothing new on that in the SEC filings or the stored news." : first && noFilings ? "The stored news doesn't answer that." : "Neither the SEC filings nor the stored news answer that.", false, notes);
  };
  const say = (from, text) => { doing[from] = text; draw(); };
  const tell = (from, title) => (p, sources) => {
    if (!current()) return;
    parts[from] ||= $("ul", grow(`<h3>${title}</h3><ul class="ask-points"></ul>`, $(".ask-found", mine)));
    const li = document.createElement("li"), by = new Map(sources.map((s) => [s.n, s]));
    parts[from].append(li);
    grow(`${wordsHtml(p.text)} <span class="cites">${p.sources.map((n) => by.get(n)).filter(Boolean).map((s) => sourceLink(s, s.publisher || "source")).join(" · ")}</span>`, li);
  };
  const filings = async () => {
    let latest = [];
    const got = await readFilings(syms, more || question, run, (text) => say("filings", text), (d) => { if (syms.length === 1) latest = d.filings; });
    if (!got) return;
    notes.push(...got.notes);
    noFilings = got.none;
    if (syms.length && !got.have.length) return;
    say("filings", "Looking for an answer in the SEC filings…");
    await streamAsk({ ...ask, symbols: got.have, scope: "filings", waited: since(t0) }, signal, tell("filings", "From the filings"));
    if (current() && !more && parts.filings && latest.length) grow(`<details class="desk-skipped"><summary>${latest.length} latest filings</summary>${filingList(latest)}</details>`, parts.filings.parentElement);
  };
  const news = async () => {
    let left = 0;
    for (const s of tv ? [] : syms) {
      const d = await readUp(s, run, (d) => { const n = d.counts.waiting; if (d.status.ok && n) say("news", `Reading ${n} new ${n === 1 ? "story" : "stories"} (about ${Math.max(10, Math.ceil(n * 9 / 10) * 10)} seconds)…`); });
      if (!d) return;
      if (!d.status.ok) throw new Error(d.status.note || "The news reader isn't available.");
      left += d.counts.waiting;
    }
    if (left) notes.push(`${left} ${left === 1 ? "story is" : "stories are"} still being read; ask again in a minute to include ${left === 1 ? "it" : "them"}.`);
    say("news", tv ? "Looking for an answer in what was said on Bloomberg…" : "Looking for an answer in the news…");
    await streamAsk({ ...ask, symbols: syms, scope: "news", waited: since(t0) }, signal, tell("news", tv ? "Said on Bloomberg" : "From the news"));
  };
  draw();
  await Promise.all([...(tv ? [] : [["filings", filings]]), ["news", news]].map(async ([from, look]) => {
    try { await look(); } catch (e) { if (current()) notes.push(`${parts[from] ? `The rest from the ${from} didn't arrive` : `Couldn't check the ${from}`}: ${esc(e.message)}`); }
    if (current()) say(from, "");
  }));
  if (current()) askBar(true);
}
// A source from live TV has no page to open: it shows the words under the sentence.
$("#news-answer").addEventListener("click", (e) => {
  const b = e.target.closest("[data-tv]"), at = b?.closest("li");
  if (!b) return;
  const shown = b.getAttribute("aria-expanded") === "true", old = $(".tv-said", at)?.closest(".unfold");
  $$("[data-tv]", at).forEach((x) => x.setAttribute("aria-expanded", "false"));
  if (old) { old.classList.remove("in"); setTimeout(() => old.remove(), 700); $(".tv-said", old).classList.remove("tv-said"); }
  if (!shown) { b.setAttribute("aria-expanded", "true"); grow(`<p class="ln-said tv-said">${esc(b.dataset.tv)}</p>`, at); }
});

async function loadNews(sym, name, t0 = performance.now()) {
  const out = $("#news-out"), run = nextRun();
  closeAnswer();
  try { if (!(await newsMode())) return run === newsRun ? plainNews(sym, name) : undefined; }
  catch (e) { return errorBox(out, e.message); }
  if (run !== newsRun) return;
  Object.assign(newsState, { sym, name });
  companyPane(sym, name);
  out.innerHTML = panesHtml(esc(name || sym), `<div id="desk-wait">${waitHtml("Fetching the latest…")}</div>
    <div id="desk-answer" aria-live="polite"></div><div id="desk-items"></div>`);
  filingsPane(sym, name, run, t0);
  let shown = "";
  const draw = (d) => {
    $("#desk-wait").innerHTML = deskNote(d);
    const html = (d.items.length ? `<details class="desk-skipped"><summary>${d.items.length} ${d.items.length === 1 ? "story" : "stories"} it read</summary><ul class="desk-list">${d.items.map((it) => itemHtml(it, sym)).join("")}</ul></details>` : "") + skippedHtml(d.skipped)
      + (d.found || d.items.length || d.skipped.length ? "" : `<p class="small">Yahoo Finance has no stories for ${esc(sym)}.</p>`);
    if (html !== shown) { $("#desk-items").innerHTML = html; shown = html; }   // leaves an opened story alone when nothing changed
  };
  try {
    const d = await readUp(sym, run, draw);
    if (!d) return;
    if (!d.status.ok) return loadNews(sym, name);      // the model went away meanwhile: the plain headlines
    if (nv.sym === sym) nvFeed.show(sym);              // what was just read
    $("#desk-answer").innerHTML = `<p class="desk-status"><span class="spinner inline"></span>Writing the brief…</p>`;
    const a = await postAsk({ symbols: [sym], name: name || "", scope: "news", waited: since(t0) });
    if (run !== newsRun) return;
    $("#desk-wait").innerHTML = leftHtml(d);
    if (!a.points.length && !d.items.length && !d.skipped.length) return $("#news-pane").remove();
    $("#desk-answer").innerHTML = pointsHtml(a);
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
$("#news-answer").addEventListener("submit", (e) => {
  e.preventDefault();
  const box = e.target.elements.more, q = box.value.trim();
  if (!q || $("button", e.target).disabled) return;
  box.value = "";
  askMore(q);
});
$("#news-mode").addEventListener("click", (e) => {
  const r = e.target.closest("[data-read]");
  if (r) return toggleArticle(r);
  const f = e.target.closest("[data-filing]");
  if (f) return toggleFiling(f);
  if (e.target.closest("[data-unask]")) {        // the answer goes, its stock stays
    nextRun();
    $("#news-q").value = "";
    return closeAnswer();
  }
  if (e.target.closest("[data-unsplit]")) {
    closeAnswer();
    nextRun();                                   // stop filling the page that's being closed
    Object.assign(newsState, { sym: null, name: null });
    $("#news-q").value = $("#news-out").innerHTML = "";
    return splitNews(false);
  }
  const about = e.target.closest("[data-about]");
  if (about) {                                   // a question about several: the answer stays, the stock under it changes
    $$("[data-about]").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.about === about.dataset.about)));
    Object.assign(newsState, { sym: about.dataset.about, name: about.dataset.name });
    return newsStock(about.dataset.about, about.dataset.name);
  }
  const b = e.target.closest("[data-newsym], .alt[data-ticker], [data-pick], [data-analyze]");
  if (!b) return;
  if (b.dataset.newsym) { $("#news-q").value = b.dataset.newsym; loadNews(b.dataset.newsym); }
  else if (b.dataset.ticker) loadNews(b.dataset.ticker);
  else if (b.dataset.pick) newsHost.pick(b.dataset.pick);
  else if (b.dataset.analyze) newsHost.analyze(b.dataset.analyze);
});
