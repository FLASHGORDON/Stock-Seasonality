"use strict";
// What happened: broker ratings and news for a stock, or for every stock you follow, in one dated list. On the News page a chosen stock
// also gets its price with the ratings marked on it, and what each broker thinks it's worth. Today has the list alone, and marks the ratings
// on its own chart. The desktop widget's News tab has it too. Loaded before news-page.js, whose helpers it uses when it runs (itemHtml, toggleArticle...).

const NV_PAGE = newsHost.page, NV_CHIPS = 7, NV_REFRESH = 5 * 60 * 1000, NV_WAITING = 30 * 1000;
const pct2 = (v) => `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
const isRating = (i) => i.type === "broker";       // from the brokers' data; a story about a rating is a story
/** [mark, its color, what it says]. The mark's shape says it too, so color isn't needed to read it. */
const ratingMark = (r) => (/^(upgrade|target_up)$/.test(r.kind) ? ["▲", "pos"] : /^(downgrade|target_down)$/.test(r.kind) ? ["▼", "neg"] : r.kind === "initiation" ? ["●", "accent"] : ["–", "muted"]);
/** The trading day a rating came out on, where the stock trades. */
const tradingDay = (iso, sym) => new Date(iso).toLocaleDateString("en-CA", { timeZone: /\.L$/.test(sym) ? "Europe/London" : "America/New_York" });
/** How far the price has moved since the last close before that day. prices: {dates, values}, oldest first. */
function movedSince(iso, sym, prices) {
  if (!prices?.dates.length) return null;
  const day = tradingDay(iso, sym), next = prices.dates.findIndex((d) => d >= day), i = (next < 0 ? prices.dates.length : next) - 1;
  return i < 0 ? null : (prices.values.at(-1) / prices.values[i] - 1) * 100;
}
function dayName(iso) {
  const day = (t) => new Date(t).setHours(0, 0, 0, 0), n = Math.round((day(Date.now()) - day(iso)) / 864e5);
  return n <= 0 ? "Today" : n === 1 ? "Yesterday" : new Date(iso).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

// ---------------------------------------------------------------- the list
/** compact: the Today page's, without the topics. onData: it loaded. onPick: a rating was chosen, or let go (null). */
function newsFeed(el, { compact = false, onData = () => {}, onPick = () => {} } = {}) {
  const st = { sym: null, data: null, prices: null, show: "all", only: null, sel: null, open: null, aside: false, most: NV_PAGE, run: 0, timer: 0, html: "" };
  el.innerHTML = `<div class="nv-head"><div><h2>What happened</h2><p class="nv-sub"></p></div>
      ${compact ? `<button type="button" class="secondary sm nv-more-link" data-newspage>Open in News</button>` : `<label class="nv-aside"><input type="checkbox"> Stories set aside</label>`}
      <div class="seg" role="group" aria-label="What to show">${[["all", "All"], ["ratings", "Ratings"], ["news", "News"]].map(([k, v]) => `<button type="button" data-feed="${k}">${v}</button>`).join("")}</div></div>
    ${compact ? "" : `<div class="nv-chips"><div role="group"></div><button type="button" class="chip nv-rest" data-rest aria-expanded="false" hidden></button></div>`}<div class="nv-list" tabindex="0" aria-label="Ratings and news, newest first"><p class="nv-none">Loading…</p></div>`;
  const list = $(".nv-list", el), sub = $(".nv-sub", el), bar = $(".nv-chips", el), chips = $(".nv-chips > div", el), rest = $(".nv-rest", el), aside = $(".nv-aside input", el);
  const items = () => st.data?.items || [];

  function rows() {
    const topic = (i) => !st.only || (st.sym ? i.kind === st.only : i.tickers.includes(st.only));
    return items().filter((i) => (isRating(i)
      ? st.show !== "news" && !(st.sym && st.only) && topic(i) && (i.kind !== "reiterate" || st.show === "ratings" || i.id === st.sel)      // a broker repeating itself isn't news
      : st.show !== "ratings" && topic(i)));
  }
  function rowHtml(i, names) {
    const who = st.sym ? "" : `<em>${esc(i.tickers.map((t) => names.get(t) || t).join(", "))}</em> `, time = new Date(i.published).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (isRating(i)) {
      const [mark, color] = ratingMark(i), since = st.sym ? movedSince(i.published, st.sym, st.prices) : null;
      return `<li class="nv-item${i.id === st.sel ? " on" : ""}" data-id="${esc(i.id)}"><button type="button" class="nv-row" ${st.sym ? `data-rate="${esc(i.id)}" aria-pressed="${i.id === st.sel}"` : `data-newsym="${esc(i.tickers[0])}"`}>
        <i class="nv-${color}">${mark}</i><span><b>${who}${esc(i.title)}</b></span>${isNum(since) ? `<span class="nv-since" title="The price's move since the last close before this rating. It doesn't mean the rating caused it.">${pct(since)}<small>since</small></span>` : ""}</button></li>`;
    }
    return `<li class="nv-item${i.aside ? " aside" : ""}" data-id="${esc(i.id)}"><button type="button" class="nv-row" data-story="${esc(i.id)}" aria-expanded="${i.id === st.open}">
      <i class="${i.effect === "good" ? "nv-pos" : i.effect === "bad" ? "nv-neg" : "nv-muted"}">${i.effect === "good" ? "▲" : i.effect === "bad" ? "▼" : "·"}</i>
      <span>${who}${esc(i.finding || i.title)}<small>${esc([i.publisher, time, i.aside ? "set aside" : i.kind, i.also.length ? `+${i.also.length} similar` : ""].filter(Boolean).join(" · "))}</small></span></button></li>`;
  }
  function draw() {
    $$("[data-feed]", el).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.feed === st.show)));
    if (!st.data) return;
    const names = new Map(st.data.companies.map((c) => [c.ticker, c.name || c.ticker])), all = rows();
    if (chips) {
      const n = new Map();
      for (const i of items()) if (st.sym ? !isRating(i) && i.kind && !i.aside : true) for (const k of st.sym ? [i.kind] : i.tickers) n.set(k, (n.get(k) || 0) + 1);
      bar.hidden = !n.size || (!!st.sym && st.show === "ratings");
      chips.setAttribute("aria-label", st.sym ? "Topic" : "Company");
      chips.innerHTML = [...n].sort((a, b) => b[1] - a[1]).map(([k, v]) => `<button type="button" class="chip" data-only="${esc(k)}" aria-pressed="${k === st.only}">${esc(st.sym ? k[0].toUpperCase() + k.slice(1) : names.get(k) || k)} ${v}</button>`).join("");
      fit();
    }
    let day = "";
    const html = all.slice(0, st.most).map((i) => { const d = dayName(i.published), head = d === day ? "" : `<li class="nv-day">${esc(day = d)}</li>`; return head + rowHtml(i, names); }).join("");
    const full = html ? `<ul>${html}</ul>${all.length > st.most ? `<button type="button" class="secondary sm nv-more" data-more>Show ${Math.min(NV_PAGE, all.length - st.most)} more</button>` : ""}`
      : `<p class="nv-none">${st.show === "ratings" ? "No broker ratings in the last 90 days." : st.data.waiting ? "Reading the first stories…" : `Nothing in the last ${st.data.days} days.`}</p>`;
    if (full === st.html) return;                // leave the reader's place, and an opened story, alone when nothing changed
    const top = list.scrollTop, open = $(".nv-open", list), focus = list.contains(document.activeElement) ? document.activeElement.closest("[data-id]")?.dataset.id : null;
    st.html = full;
    list.innerHTML = full;
    const host = st.open && rowOf(st.open);
    if (host) host.append(open?.dataset.of === st.open ? open : story(st.open)); else st.open = null;
    list.scrollTop = top;
    if (focus) $("button", rowOf(focus) || el)?.focus({ preventScroll: true });
  }
  /** The commonest topics that fit on one line, and the chosen one; the rest wait behind a button. */
  function fit() {
    if (!chips || !bar.clientWidth) return;
    const all = [...chips.children], wide = rest.getAttribute("aria-expanded") === "true";
    all.forEach((c) => { c.hidden = false; });
    rest.hidden = false;
    let room = bar.clientWidth - 92, shown = 0;      // 92: the button itself
    const keep = all.find((c) => c.dataset.only === st.only);
    if (keep) room -= keep.offsetWidth + 6;
    if (!wide) for (const c of all) { if (c !== keep) { room -= c.offsetWidth + 6; if (room < 0 || shown >= NV_CHIPS) { room = -1; c.hidden = true; continue; } } shown++; }
    const left = all.filter((c) => c.hidden).length;
    rest.hidden = !left && !wide;
    rest.textContent = wide ? "Fewer" : `+${left} more`;
    bar.classList.toggle("wide", wide);
  }
  if (bar) { let was = 0; new ResizeObserver(() => { if (bar.clientWidth !== was) { was = bar.clientWidth; fit(); } }).observe(el); }
  const rowOf = (id) => $(`[data-id="${CSS.escape(id)}"]`, list);
  /** What else the model took from a story (its row already has the summary), then the article itself, up to 400 words. */
  function story(id) {
    const box = document.createElement("div"), item = items().find((i) => i.id === id);
    box.className = "nv-open"; box.dataset.of = id;
    box.innerHTML = `<ul class="desk-list">${itemHtml(item, st.sym)}</ul>`;
    const read = $("[data-read]", box);
    if (read) toggleArticle(read);
    return box;
  }
  function toggle(id) {
    const was = st.open;
    $(".nv-open", list)?.remove();
    if (was) $("[data-story]", rowOf(was) || document.createElement("p"))?.setAttribute("aria-expanded", "false");
    st.open = was === id ? null : id;
    if (st.open) { rowOf(id).append(story(id)); $("[data-story]", rowOf(id)).setAttribute("aria-expanded", "true"); }
    st.html = "";                                // drawn by hand: the next refresh compares afresh
  }
  function note() {
    const d = st.data, ratings = items().filter((i) => isRating(i) && i.kind !== "reiterate").length, stories = items().filter((i) => !isRating(i)), oldest = stories.at(-1);
    const say = (n, one, many) => `${n} ${n === 1 ? one : many}`;
    sub.textContent = [stories.length ? `${say(stories.length, "story", "stories")} since ${new Date(oldest.published).toLocaleDateString([], { month: "short", day: "numeric" })}` : "No stories",
      ratings && (st.sym ? `${say(ratings, "rating change", "rating changes")} in ${d.rating_days} days` : say(ratings, "rating change", "rating changes")), d.waiting && `${d.waiting} being read`, !d.status.ok && "plain headlines", d.cut.length && `newest ${d.most} only`].filter(Boolean).join(" · ");
    sub.title = d.status.ok ? "" : d.status.note || "";
  }
  async function load() {
    const run = ++st.run, sym = st.sym;
    clearTimeout(st.timer);
    let wait = NV_REFRESH;
    const which = sym ? `&only=1&symbols=${encodeURIComponent(sym)}` : newsHost.symbols ? newsHost.symbols() : "";      // null: none yet
    if (which === null) { el.classList.remove("busy"); Object.assign(st, { data: null, html: "" }); sub.textContent = ""; list.innerHTML = `<p class="nv-none">No stocks there yet.</p>`; return; }
    try {
      const d = await api(`/api/newsdesk/timeline?ratings=1${st.aside ? "&aside=1" : ""}${which}`);
      if (run !== st.run) return;
      if (d.waiting) wait = NV_WAITING;
      st.data = d;
      el.classList.remove("busy");
      note(); draw(); onData(d);
    } catch (e) {
      if (run !== st.run) return;
      wait = NV_WAITING;
      if (st.data) sub.textContent = `Couldn't refresh: ${e.message}`;
      else { el.classList.remove("busy"); list.innerHTML = `<p class="nv-none">Couldn't load the news: ${esc(e.message)}</p>`; st.html = ""; }
    }
    st.timer = setTimeout(function again() {     // not while another tab or page is open
      if (document.hidden || !el.offsetWidth) st.timer = setTimeout(again, NV_WAITING); else load();
    }, wait);
  }
  el.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const d = b.dataset;
    if (d.feed) { st.show = d.feed; st.most = NV_PAGE; if (st.show === "ratings" && st.sym) st.only = null; draw(); list.scrollTop = 0; }
    else if (d.only) { st.only = st.only === d.only ? null : d.only; st.most = NV_PAGE; draw(); list.scrollTop = 0; }
    else if (d.rate) feed.pick(d.rate);
    else if (d.story) toggle(d.story);
    else if ("rest" in d) { b.setAttribute("aria-expanded", String(b.getAttribute("aria-expanded") !== "true")); fit(); }
    else if ("more" in d) { st.most += NV_PAGE; draw(); }
  });
  aside?.addEventListener("change", () => { st.aside = aside.checked; load(); });
  const feed = {
    get sym() { return st.sym; }, get sel() { return st.sel; },
    ratings: () => items().filter(isRating),
    /** This stock, or null for all of yours. fresh: other stocks than before, though it's still "all". */
    show(sym, fresh = false) {
      if (st.data && st.sym === sym && !fresh) return load();
      Object.assign(st, { sym, data: null, prices: null, only: null, sel: null, open: null, most: NV_PAGE, html: "" });
      el.classList.add("busy");
      load();
    },
    setPrices(prices) { st.prices = prices; draw(); },
    /** Choose a rating, from the list, a chart or the ladder: the others follow. Again lets it go. */
    pick(id) {
      st.sel = st.sel === id ? null : id;
      if (st.sel) {
        if (st.show === "news") st.show = "all";
        st.only = null;
        const at = rows().findIndex((i) => i.id === id);
        while (at >= st.most) st.most += NV_PAGE;
      }
      draw();
      const row = st.sel && rowOf(id);
      if (row && getComputedStyle(list).overflowY === "visible") row.scrollIntoView({ block: "center", behavior: "smooth" });
      else if (row) { const a = row.getBoundingClientRect(), b = list.getBoundingClientRect(); if (a.top < b.top + 34 || a.bottom > b.bottom) list.scrollTop += a.top - b.top - 60; }
      onPick(st.sel);
    },
  };
  return feed;
}

// ---------------------------------------------------------------- a stock on the News page: the price with its ratings, and the brokers' targets
const nv = { sym: null, name: "", season: null, brokers: null, days: 45, day: null, geo: null };      // days: 1 is the 1-day chart, drawn from `day`
const nvFeed = newsFeed($("#news-feed"), { onData: (d) => { newsHost.onFeed?.(d, nvFeed.sym); if (nv.sym) { nv.name ||= d.companies[0]?.name || ""; stockDraw(); } }, onPick: () => { nvChart(); nvLadder(); } });
const nvPrice = (v) => quotePrice({ symbol: nv.sym, currency: nv.season?.currency ?? nv.brokers?.currency }, v);
const nvTarget = (v) => nvPrice(v).replace(/\.00$/, "");      // brokers name whole numbers, mostly
/** Not pence against pounds, which would squash the picture. */
const sameMoney = (a, b) => isNum(a) && isNum(b) && a / b < 20 && b / a < 20;
/** The daily closes, with today's price so far at the end while the stock trades. */
function nvDays() {
  const r = nv.season?.recent, t = r?.values.length && livePrices.of(nv.sym, r.values.at(-1)), day = t && tradingDay(t.at, nv.sym);
  if (!t || day < r.dates.at(-1)) return r;
  const old = day === r.dates.at(-1) ? -1 : undefined;
  return { dates: [...r.dates.slice(0, old), day], values: [...r.values.slice(0, old), t.price], live: true };
}
const nvLast = () => nvDays()?.values.at(-1);

/** A stock's page, or null for the latest on all of yours. */
function newsStock(sym, name = "") {
  const same = nv.sym === sym;
  if (!same) Object.assign(nv, { sym, name, season: null, brokers: null, day: null, geo: null, opened: false, byHand: false });
  livePrices.soon();
  nvFeed.show(sym);
  $("#news-top").hidden = !sym;
  if (!sym || same) return;
  const here = () => nv.sym === sym, q = encodeURIComponent(sym);
  $("#news-side").innerHTML = `<section class="card"><div class="nv-head"><div><h2 id="nv-title"></h2><p class="nv-sub" id="nv-how"></p></div>
      <div class="seg" id="nv-days" role="group" aria-label="How far back">${[[1, "1D"], [22, "1M"], [45, "2M"], [65, "3M"]].map(([n, k]) => `<button type="button" data-days="${n}" aria-pressed="${n === nv.days}">${k}</button>`).join("")}</div></div>
      <div id="nv-chart"><p class="nv-none">Loading prices…</p><svg role="img" aria-label="Closing price with broker rating changes"></svg><i class="pulse" hidden></i><div class="nv-tip" hidden></div></div></section>
    <section class="card" id="nv-worth" hidden><div class="nv-head"><h2>What each broker thinks it's worth</h2><p class="nv-sub">○ old target &nbsp;● latest &nbsp;<span class="nv-now-key"></span> price now</p></div><div id="nv-ladder"></div></section>
    <section class="card" id="nv-brokers"><p class="desk-status"><span class="spinner inline"></span>What brokers are saying…</p></section>`;
  nvTop();
  nvTitle();
  nvLoadDay();
  new ResizeObserver(() => { if (here()) nvChart(); }).observe($("#nv-chart"));
  const sizes = new ResizeObserver(() => { if (here()) nvAlign(); else sizes.disconnect(); });
  [$("#news-answer"), ...$("#news-side").children].forEach((el) => sizes.observe(el));
  api(`/api/season?symbol=${q}`).then((s) => { if (here()) { nv.season = s; nvFeed.setPrices(s.recent); stockDraw(); } }, (e) => { if (here()) nvNone(`No prices: ${e.message}`); });
  const none = (text) => `<details class="nv-brokers"><summary>What brokers are saying</summary><p class="small">${esc(text)}</p></details>`;
  api(`/api/brokers/${q}`).then((b) => { if (!here()) return; nv.brokers = b; $("#nv-brokers").innerHTML = b.status === "ok" ? `<details class="nv-brokers"><summary>Buy and sell counts, earnings estimates and surprises</summary><div class="unfold in"><div>${brokersHtml(b)}</div></div></details>` : none(b.note || "No analyst coverage."); stockDraw(); },
    (e) => { if (here()) $("#nv-brokers").innerHTML = none(e.message); });
}
/** Both columns end on the same line. While an answer makes the right one longer, the broker details open to fill the left one, then the
 *  brokers' targets show more rows. (The last card, and What happened, stretch over what's left: see the CSS.) */
const NV_LADDER = 400;
function nvAlign() {
  const [chart, worth, brokers] = $("#news-side").children, d = $("details", brokers || document.body), ladder = $("#nv-ladder"), answer = $("#news-answer");
  if (!brokers || !d) return;
  const side = $("#news-split").classList.contains("on") && matchMedia("(min-width: 1081px)").matches, asked = side && answer.classList.contains("in");
  const more = $(".unfold > div", d), pad = 26, gaps = worth.hidden ? 12 : 24;
  const targets = worth.hidden ? 0 : worth.offsetHeight - ladder.offsetHeight + Math.min(NV_LADDER, ladder.scrollHeight);
  const left = chart.offsetHeight + targets + gaps + pad + $("summary", d).offsetHeight, right = answer.offsetHeight + parseFloat(getComputedStyle($("#news-feed")).minHeight);
  if (more && !nv.byHand && nv.opened !== asked && (!asked || right - left > 24)) nvBrokersOpen(d, nv.opened = asked);
  const open = d.open && more?.parentElement.classList.contains("in") ? more.scrollHeight : 0;
  ladder.style.maxHeight = `${NV_LADDER + (asked && (nv.opened || nv.byHand || !more) ? Math.max(0, right - left - open) : 0)}px`;
}
function nvBrokersOpen(d, open) {
  const fold = $(".unfold", d);
  if (open && !d.open) { fold.classList.remove("in"); d.open = true; fold.offsetHeight; }
  fold.classList.toggle("in", open);
  if (!open) setTimeout(() => { if (!fold.classList.contains("in")) { d.open = false; fold.classList.add("in"); } }, 620);      // folded; ready for a click to open it
}
$("#news-side").addEventListener("click", (e) => { if (e.target.closest("details.nv-brokers > summary")) nv.byHand = true; });      // yours to decide, until the next question
function stockDraw() { nvTop(); nvChart(); nvLadder(); }
/** The price beside the name: live with the change since the last close, or the last close and its day. */
function nvNow() {
  const r = nvDays(), last = r?.values.at(-1), was = r?.values.at(-2);
  if (!isNum(last)) return "&nbsp;";
  if (!r.live) return `${nvPrice(last)} as of ${fmtDate(r.dates.at(-1))}`;
  return `<b>${nvPrice(last)}</b> ${isNum(was) ? `<span class="${last >= was ? "nv-pos" : "nv-neg"}">${pct2((last / was - 1) * 100)}</span> ` : ""}· live`;
}
const nvNone = (text) => { const p = $("#nv-chart > p"); if (p) { p.textContent = text; p.hidden = false; } };
function nvTitle() {
  const day = nv.days === 1;
  $("#nv-title").textContent = day ? "Price today" : "Price, with rating changes";
  $("#nv-how").textContent = day ? "Dashed: the close before. Moves every second while the market is open." : "▲ raised or upgraded, ▼ cut or downgraded, ● new coverage. Click one to find it in the list.";
}
/** The 1-day chart's prices; asked for again every half a minute while it's on screen. The live ones extend it in between. */
async function nvLoadDay() {
  const sym = nv.sym;
  if (nv.days !== 1 || !sym) return;
  try {
    const d = await api(`/api/chart/${encodeURIComponent(sym)}?range=1d`);
    if (nv.sym !== sym) return;
    if (d.points.length || !nv.day) nv.day = d;
  } catch (e) { if (nv.sym !== sym || nv.day) return; nv.day = { points: [], error: e.message }; }
  if (nv.days === 1) nvChart();
}
const nvSeen = () => !!nv.sym && !document.hidden && $("#news-top").offsetParent !== null;
setInterval(() => { if (nvSeen()) nvLoadDay(); }, 30_000);
/** A new price, about once a second: moves the end of the line and the numbers, and leaves what can be clicked in place. */
function nvTick() {
  const g = nv.geo, last = nvLast(), now = $("#nv-now");
  if (now) now.innerHTML = nvNow();
  for (const em of $$("#nv-ladder em")) if (nv.scale) em.style.left = `${Math.max(0, Math.min(100, nv.scale(last)))}%`;
  if (nv.days === 1 || !g || g.days !== nvDays().dates.length || last <= g.lo || last >= g.hi) return nvChart();
  g.v[g.v.length - 1] = last;
  g.line();
}
livePrices.watch(() => (nvSeen() ? [nv.sym] : []), (news) => { if (news.has(nv.sym) && nvSeen()) nvTick(); });
/** The session from its open to its close, with the price now. */
function nvDayChart(box) {
  const d = nv.day, day = livePrices.day(d), svg = $("svg", box), tip = $(".nv-tip", box), dot = $(".pulse", box);
  nv.geo = null;
  if (!day) { svg.innerHTML = ""; dot.hidden = true; return nvNone(d ? (d.error ? `No prices: ${d.error}` : "No prices for the day yet") : "Loading prices…"); }
  $("p", box).hidden = true;
  const W = box.clientWidth, H = newsHost.chart, L = 4, R = 66, T = 14, B = 26, { points: p, start, end, base, last } = day, v = p.map((q) => q[1]);
  const min = Math.min(base, ...v), max = Math.max(base, ...v), pad = (max - min || max * 0.004) * 0.12, lo = min - pad, hi = max + pad;
  const x = (t) => L + ((t - start) / (end - start || 1)) * (W - L - R), y = (q) => T + ((hi - q) * (H - T - B)) / (hi - lo), up = last >= base, color = `var(--${up ? "pos" : "neg"})`;
  const clock = (t, more = {}) => new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", timeZone: d.timezone || undefined, ...more }), hour = 3600e3;
  const rough = (hi - lo) / 4, mag = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => k >= rough);
  let h = "";
  for (let t = Math.ceil(lo / step) * step; t < hi; t += step) h += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${W - R + 8}" y="${y(t) + 4}">${esc(axisPrice(t))}</text>`;
  const every = [1, 2, 3, 4, 6, 8].find((k) => (end - start) / hour / k <= (W < 500 ? 4 : 7)) * hour || 8 * hour;
  h += `<text x="${L}" y="${H - 6}">${clock(start)}</text>`;
  for (let t = Math.ceil(start / hour) * hour; t < end; t += every) if (x(t) > L + 62 && x(t) < W - R - 58) h += `<text x="${x(t)}" y="${H - 6}" text-anchor="middle">${clock(t)}</text>`;
  h += `<text x="${W - R}" y="${H - 6}" text-anchor="end">${clock(end)}</text>`;
  const line = p.map(([t, q]) => `${x(t).toFixed(1)} ${y(q).toFixed(1)}`), px = x(p.at(-1)[0]), py = y(last);
  h += `<line class="base" x1="${L}" x2="${W - R}" y1="${y(base)}" y2="${y(base)}"/><polygon style="fill:${color}" points="${[`${x(p[0][0]).toFixed(1)} ${H - B}`, ...line, `${px.toFixed(1)} ${H - B}`].join(" ")}"/><path style="stroke:${color}" d="M${line.join("L")}"/>`;
  if (!day.trading) h += `<circle cx="${px}" cy="${py}" r="3" style="fill:${color}"/>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("height", H);
  svg.innerHTML = h;
  Object.assign(dot.style, { left: `${px}px`, top: `${py}px`, color });
  dot.hidden = !day.trading;
  svg.onpointermove = (e) => {
    const at = svg.getBoundingClientRect(), mx = e.clientX - at.left, i = p.reduce((b, q, k) => (Math.abs(x(q[0]) - mx) < Math.abs(x(p[b][0]) - mx) ? k : b), 0);
    tip.innerHTML = `<b>${nvPrice(p[i][1])}</b> ${pct2((p[i][1] / base - 1) * 100)} · ${clock(p[i][0], { timeZoneName: "short" })}`;
    tip.hidden = false;
    tip.style.left = `${Math.max(0, Math.min(mx + 14, W - tip.offsetWidth))}px`; tip.style.top = `${e.clientY - at.top + 16}px`;
  };
  svg.onpointerleave = () => { tip.hidden = true; };
}
function nvTop() {
  const last = nvLast(), b = nv.brokers?.status === "ok" ? nv.brokers : null, c = b?.consensus || [], mean = b?.targets?.mean, month = nvFeed.sym === nv.sym ? nvFeed.ratings().filter((r) => Date.now() - Date.parse(r.published) < 30 * 864e5) : [];
  const n = (kind) => month.filter((r) => r.kind === kind).length, cut = n("target_down"), raised = n("target_up"), moved = [n("upgrade") && `${n("upgrade")} upgraded`, n("downgrade") && `${n("downgrade")} downgraded`].filter(Boolean).join(", ");
  const fact = (big, small, cls = "") => `<div class="nv-fact"><b class="${cls}">${big}</b><span>${small}</span></div>`, then = c.at(-1), ago = { "-1m": "a month", "-2m": "two months", "-3m": "three months" }[then?.period];
  $("#news-top").innerHTML = `<div><h1>${esc(nv.name || nv.sym)}</h1><p class="nv-sub">${nv.name ? `${esc(nv.sym)} · ` : ""}<span id="nv-now">${nvNow()}</span></p></div>
    ${b ? fact(cut || raised ? `${cut} cut, ${raised} raised` : "No changes", `price targets, last 30 days${moved ? ` · ${moved}` : ""}`, cut > raised ? "neg" : raised > cut ? "pos" : "") : ""}
    ${c.length ? fact(`${c[0].buy_pct.toFixed(0)}% say buy`, ago ? `was ${then.buy_pct.toFixed(0)}% ${ago} ago` : `of ${c[0].total} analysts`) : ""}
    ${isNum(mean) ? fact(`${nvTarget(mean)} average target`, `${sameMoney(mean, last) ? `${Math.abs((mean / last - 1) * 100).toFixed(0)}% ${mean >= last ? "above" : "below"} the price; ` : ""}from ${nvTarget(b.targets.low)} to ${nvTarget(b.targets.high)}`) : ""}
    <div class="nv-do"><button type="button" class="secondary sm" data-pick="${esc(nv.sym)}">Check it in Stock picks</button><button type="button" class="secondary sm" data-analyze="${esc(nv.sym)}">Full analysis</button><button type="button" class="secondary sm" data-unsplit>Close</button></div>`;
}
function nvChart() {
  const box = $("#nv-chart"), s = nv.season;
  if (!box?.clientWidth) return;
  if (nv.days === 1) return nvDayChart(box);
  const all = nvDays(), dot = $(".pulse", box);
  dot.hidden = !all?.live;
  if (!all?.values.length) return s ? undefined : nvNone("Loading prices…");
  const svg = $("svg", box), tip = $(".nv-tip", box), W = box.clientWidth, H = newsHost.chart, L = 4, R = 66, T = 14, B = 26, days = all.dates.slice(-nv.days), v = all.values.slice(-nv.days), n = v.length;
  $("p", box).hidden = true;
  const min = Math.min(...v), max = Math.max(...v), pad = (max - min || max * 0.02) * 0.16, lo = min - pad, hi = max + pad, x = (i) => L + (i * (W - L - R)) / Math.max(1, n - 1), y = (p) => T + ((hi - p) * (H - T - B)) / (hi - lo);
  const rough = (hi - lo) / 5, mag = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => k >= rough);
  let h = "";
  for (let t = Math.ceil(lo / step) * step; t < hi; t += step) h += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${W - R + 8}" y="${y(t) + 4}">${esc(axisPrice(t))}</text>`;
  const every = Math.ceil(n / (W < 500 ? 4 : 7));
  days.forEach((d, i) => { if (i % every === 0 && x(i) < W - R - 20) h += `<text x="${x(i)}" y="${H - 6}">${fmtDate(d)}</text>`; });
  h += "<path/>";
  /** The line, and the dot at its end. */
  const line = () => {
    $("path", svg).setAttribute("d", `M${v.map((p, i) => `${x(i).toFixed(1)} ${y(p).toFixed(1)}`).join("L")}`);
    Object.assign(dot.style, { left: `${x(n - 1)}px`, top: `${y(v[n - 1])}px`, color: "var(--ink-2)" });
  };
  const piles = new Map(), shown = nvFeed.sym === nv.sym ? nvFeed.ratings().filter((r) => r.kind !== "reiterate" || r.id === nvFeed.sel) : [];
  for (const r of shown) {
    const day = tradingDay(r.published, nv.sym), i = days.findIndex((d) => d >= day), at = i < 0 ? n - 1 : i;      // out before the next session: on the latest one
    if (day < days[0]) continue;
    const key = `${at}${ratingMark(r)[1] === "pos" ? "+" : "-"}`;
    piles.set(key, [...(piles.get(key) || []), { r, at }]);
  }
  for (const [key, pile] of piles) {
    const under = key.endsWith("+"), y0 = y(v[pile[0].at]), room = under ? H - B - y0 - 20 : y0 - T - 12, most = Math.max(1, Math.min(7, Math.floor(room / 15) + 1)), many = pile.length > most;
    const chosen = Math.max(0, pile.findIndex(({ r }) => r.id === nvFeed.sel)), stack = many ? [pile[chosen]] : pile;      // a crowded day is one mark with its number; click through them
    if (many) h += `<text x="${x(pile[0].at)}" y="${y0 + (under ? 38 : -28)}" text-anchor="middle">${pile.length}</text>`;
    stack.forEach(({ r, at }, k) => {
      const [mark, color] = ratingMark(r), cy = y0 + (under ? 1 : -1) * (16 + k * 15);
      h += `<g class="nv-mark" data-rate="${esc(r.id)}"${many ? ` data-next="${esc(pile[(chosen + 1) % pile.length].r.id)}"` : ""} tabindex="0" role="button" aria-label="${esc(many ? `${pile.length} ratings that day: ${r.title}` : r.title)}"><circle cx="${x(at)}" cy="${cy}" r="11" class="${r.id === nvFeed.sel ? "on" : ""}"/><text class="nv-${color}" x="${x(at)}" y="${cy + 5}">${mark}</text></g>`;
    });
  }
  const mark = document.activeElement?.closest?.(".nv-mark"), held = mark && (mark.dataset.rate === nvFeed.sel || !mark.dataset.next ? mark.dataset.rate : nvFeed.sel);
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("height", H);
  svg.innerHTML = h;
  line();
  nv.geo = { v, lo, hi, line, days: all.dates.length };
  if (held) $(`[data-rate="${CSS.escape(held)}"]`, svg)?.focus({ preventScroll: true });
  svg.onpointermove = (e) => {
    const at = svg.getBoundingClientRect(), px = e.clientX - at.left, i = Math.max(0, Math.min(n - 1, Math.round(((px - L) / (W - L - R)) * (n - 1)))), id = e.target.closest(".nv-mark")?.dataset.rate, r = id && shown.find((q) => q.id === id);
    const since = r && movedSince(r.published, nv.sym, s.recent);
    tip.innerHTML = r ? `<b>${esc(r.title)}</b><br>${fmtDate(tradingDay(r.published, nv.sym))}${isNum(since) ? ` · price since ${pct(since)}` : ""}` : `<b>${nvPrice(v[i])}</b> ${fmtDate(days[i])}`;
    tip.hidden = false;
    tip.style.left = `${Math.max(0, Math.min(px + 14, W - tip.offsetWidth))}px`; tip.style.top = `${e.clientY - at.top + 16}px`;
  };
  svg.onpointerleave = () => { tip.hidden = true; };
}
/** Each broker's latest target from the last 90 days, highest first, against the price. */
function nvLadder() {
  const card = $("#nv-worth"), last = nvLast();
  if (!card || nvFeed.sym !== nv.sym) return;
  const by = new Map();
  for (const r of nvFeed.ratings()) if (r.target && !by.has(r.firm)) by.set(r.firm, r);
  const rows = [...by.values()].sort((a, b) => b.target - a.target);
  card.hidden = !rows.length;
  if (!rows.length) return;
  const near = sameMoney(rows[0].target, last), chosen = nvFeed.ratings().find((r) => r.id === nvFeed.sel)?.firm;      // also from an older rating of theirs
  const all = rows.flatMap((r) => [r.target, r.prior_target || r.target]).concat(near ? last : []), lo = Math.min(...all), hi = Math.max(...all), x = nv.scale = (v) => 3 + ((v - lo) / (hi - lo || 1)) * 94;
  const box = $("#nv-ladder"), top = box.scrollTop;
  box.innerHTML = rows.map((r) => {
    const was = r.prior_target && r.prior_target !== r.target ? r.prior_target : null, a = was && Math.min(was, r.target), b = was && Math.max(was, r.target);
    return `<button type="button" class="nv-firm${r.firm === chosen ? " on" : ""}" data-rate="${esc(r.id)}" title="${esc(r.title)}"><span>${esc(r.firm)}</span><span class="nv-track">${was ? `<u style="left:${x(a)}%;width:${x(b) - x(a)}%"></u><s style="left:${x(was)}%"></s>` : ""}<i class="${was ? (r.target > was ? "pos" : "neg") : ""}" style="left:${x(r.target)}%"></i>${near ? `<em style="left:${x(last)}%"></em>` : ""}</span>
      <span><b>${nvTarget(r.target)}</b> <small>${fmtDate(tradingDay(r.published, nv.sym))}</small></span></button>`;
  }).join("");
  box.scrollTop = top;
}
/** The rating a click chooses: on a crowded day's mark, the one after the chosen one. */
const nextOf = (m) => (m.dataset.next && m.dataset.rate === nvFeed.sel ? m.dataset.next : m.dataset.rate);
$("#news-side").addEventListener("click", (e) => {
  const r = e.target.closest("[data-rate]"), d = e.target.closest("[data-days]");
  if (r) nvFeed.pick(nextOf(r));
  else if (d) { nv.days = Number(d.dataset.days); $$("#nv-days button").forEach((b) => b.setAttribute("aria-pressed", String(b === d))); $(".nv-tip", $("#nv-chart")).hidden = true; nvTitle(); nvChart(); nvLoadDay(); }
});
$("#news-side").addEventListener("keydown", (e) => { const m = e.target.closest(".nv-mark"); if (m && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); nvFeed.pick(nextOf(m)); } });
