"use strict";
// Investors: who the big investors are, what they own most, and what they bought lately (/api/investors/analysis, worked out once a day by
// seasonality/sec/investors.py). On the dashboard and in the widget. Uses the page's $, api, esc, big and fmtDate; `open` has fund(cik) and stock(ticker).
function investorsView(box, visible, open) {
  const FIRST = { owned: 10, bought: 10 }, st = { data: null, all: {}, timer: 0, html: "" }, YMD = { year: "numeric", month: "short", day: "numeric" };
  const pct = (v) => (v >= 0.1 ? `${v.toFixed(1)}%` : "under 0.1%");
  const bar = (v, what) => `<span class="iv-bar" title="${what} ${v} of 100"><i style="width:${v}%"></i></span>`;
  const list = (key, rows, row) => {
    const shown = st.all[key] ? rows : rows.slice(0, FIRST[key]);
    return `<ol class="iv-list">${shown.map(row).join("")}</ol>${rows.length > FIRST[key] ? `<button type="button" class="secondary sm btn nv-more" data-iv-all="${key}">${st.all[key] ? "Show fewer" : `Show all ${rows.length}`}</button>` : ""}`;
  };
  const investor = (r, i) => `<li><button type="button" data-iv-fund="${esc(r.cik)}" title="${esc(`${r.person && r.person !== r.name ? `${r.person}. ` : ""}Since ${r.since}${r.since_note ? ` (${r.since_note})` : ""}${r.top ? `. Most in ${r.top.name}, ${pct(r.top.pct)}` : ""}`)}">
    <span class="iv-n">${i + 1}</span><b>${esc(r.name)}</b><small>${big(r.total)} · ${r.years} years</small><span class="iv-score"><b>${r.score}</b>${bar(r.score, "Score")}</span></button></li>`;
  const who = (r, bought) => r.investors.slice(0, 3).map((x) => `<button type="button" class="iv-who" data-iv-fund="${esc(x.cik)}" title="${esc(`${x.name} (score ${x.score}): ${pct(x.pct)} of its portfolio${bought ? (x.kind === "new" ? ", a new position" : ", added to what it had") : ""}`)}">${esc(x.name)}</button>
      ${bought && x.kind === "new" ? "new, " : ""}${pct(x.pct)}`).join(" · ") + (r.count > 3 ? ` · ${r.count - 3} more` : "");
  const stock = (bought, of) => (r, i) => `<li><span class="iv-n">${i + 1}</span><div>${r.ticker ? `<button type="button" class="iv-name" data-iv-stock="${esc(r.ticker)}"${r.check ? ` title="Ticker matched by name; check it"` : ""}>${esc(r.ticker)}</button> ` : ""}<span class="iv-co">${esc(r.name)}</span>
      <small>${r.latest ? `<b>bought again ${fmtDate(r.latest)}</b> · ` : ""}${who(r, bought)}</small></div>
    <span class="iv-num"><b>${big(r.value)}</b><small>${bought ? `${r.count} bought${r.sellers ? `, ${r.sellers} sold` : ""}` : `${r.count} of ${of}`}</small></span><span class="iv-score">${bar(r.strength, "Strength")}</span></li>`;
  function waiting(d) {
    if (!d.contact) return `<p class="nv-none">SEC asks every program for a name and email before it shows investors' filings. Add yours under Settings → SEC contact.</p>`;
    if (d.reading) return `<p class="nv-none" role="status">Reading the investors' filings at SEC: ${d.reading[0]} of ${d.reading[1]}. The first time takes a few minutes.</p>`;
    return `<p class="nv-none" role="status">${d.error ? `${esc(d.error)} Trying again within the hour.` : "Getting ready to read the investors' filings…"}</p>`;
  }
  function draw() {
    const d = st.data, a = d?.analysis;
    if (!d) return;
    const today = a && a.day === new Date().toLocaleDateString("en-CA"), at = a && new Date(a.at);
    const html = !a ? `<section class="card">${waiting(d)}</section>` : `
      <section class="card iv-strip"><div class="nv-head"><h2>Biggest investors <span class="nv-sub">by money managed and years in business</span></h2>
        <p class="nv-sub" role="status">${d.reading ? "Updating…" : `Updated ${today ? "today" : at.toLocaleDateString([], { month: "short", day: "numeric" })}, ${at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`}${d.error && !today ? ` · <span title="${esc(d.error)}">couldn't update since</span>` : ""}</p>
        <span class="iv-move"><button type="button" data-iv-move="-1" aria-label="Earlier investors">‹</button><button type="button" data-iv-move="1" aria-label="More investors">›</button></span></div>
        <ol class="iv-row">${a.investors.map(investor).join("")}</ol></section>
      <div class="iv-two"><section class="card iv-card"><h2>Most invested</h2><p class="nv-sub">What they hold, at ${fmtDate(a.period, YMD)}</p>${list("owned", a.owned, stock(false, a.counted))}</section>
      <section class="card iv-card"><h2>Recently bought</h2><p class="nv-sub">Bought in the three months to ${fmtDate(a.period)}, and large stakes since</p>${a.bought.length ? list("bought", a.bought, stock(true, a.counted)) : `<p class="nv-none">No purchases to compare yet.</p>`}</section></div>
      <details class="iv-how"><summary>How this is worked out</summary><p>An investor's score is the average of its place by money and its place by years. A stock ranks by the scores of the investors behind it, times the share of
        their portfolio they hold in it, or put into it. So a large purchase by a high-ranked investor counts for more than a small one by a newcomer.</p>
        <p>The holdings come from 13F filings, sent once a quarter and up to 45 days late: a stock may have been sold since. Only purchases by owners of over 10% of a company show within days. Money means US-listed stocks, not everything a firm manages; short positions
        aren't reported. ${a.behind ? `${a.behind} of the ${a.counted} haven't filed for the latest quarter yet; their last one is used. ` : ""}Index-fund firms such as BlackRock and Vanguard are left out, because they buy whatever is in the index.</p>
        ${a.stale.length ? `<p>Not counted, no recent filing: ${a.stale.map((r) => `${esc(r.name)} (last ${fmtDate(r.period, YMD)})`).join(", ")}.</p>` : ""}${a.failed.length ? `<p>Couldn't be read this time: ${a.failed.map(esc).join(", ")}.</p>` : ""}</details>`;
    if (html === st.html) return;
    const how = $(".iv-how", box)?.open, at_ = $(".iv-row", box)?.scrollLeft || 0;
    box.innerHTML = st.html = html;
    if (how) $(".iv-how", box).open = true;
    const row = $(".iv-row", box);
    if (!row) return;
    row.scrollLeft = at_;
    row.addEventListener("scroll", ends, { passive: true });
    ends();
  }
  /** At either end of the row, its arrow has nowhere to go. */
  function ends() {
    const row = $(".iv-row", box), [back, on] = box.querySelectorAll("[data-iv-move]");
    back.disabled = row.scrollLeft < 2;
    on.disabled = row.scrollLeft + row.clientWidth > row.scrollWidth - 2;
  }
  window.addEventListener("resize", () => { if ($(".iv-row", box)) ends(); });
  async function load() {
    clearTimeout(st.timer);
    if (visible()) {
      try { st.data = await api("/api/investors/analysis"); draw(); }
      catch (e) { if (!st.data) box.innerHTML = `<p class="nv-none">Couldn't load the investors: ${esc(e.message)}</p>`; }
    }
    clearTimeout(st.timer);
    if ($(".iv-row", box)) ends();
    st.timer = setTimeout(load, st.data?.analysis && !st.data.reading ? 300_000 : 5000);
  }
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-iv-move], [data-iv-all], [data-iv-fund], [data-iv-stock]");
    if (!b) return;
    if (b.dataset.ivMove) {
      const row = $(".iv-row", box);
      return row.scrollBy({ left: b.dataset.ivMove * row.clientWidth * 0.85, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
    if (b.dataset.ivFund) return open.fund(b.dataset.ivFund);
    if (b.dataset.ivStock) return open.stock(b.dataset.ivStock);
    const key = b.dataset.ivAll;
    st.all[key] = !st.all[key];
    if (matchMedia("(min-width: 1081px)").matches) st.all.owned = st.all.bought = st.all[key];      // side by side: both, so they stay as long as each other
    draw();
    $(`[data-iv-all="${key}"]`, box)?.focus({ preventScroll: true });
  });
  return load;
}
