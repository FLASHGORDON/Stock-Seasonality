"use strict";
// Settings → Metrics (/settings#metrics): how long the news answers take, and what share of their facts are true.
// Numbers from /api/metrics (seasonality/newsdesk/metrics.py); facts are checked in the background, so it refreshes itself.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const secs = (x) => (x == null ? "–" : x < 10 ? `${x.toFixed(1)} s` : x < 90 ? `${Math.round(x)} s` : `${(x / 60).toFixed(1)} min`);
  const pct = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);
  const many = (n, one, more = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : more}`;
  const day = (iso) => new Date(`${iso}T12:00`).toLocaleDateString([], { month: "short", day: "numeric" });
  const when = (ts) => new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const VERDICT = { true: ["✓", "True", "pos"], wrong: ["✕", "Wrong", "neg"], missing: ["✕", "Not in source", "neg"], unsure: ["?", "Unsure", ""] };
  const TURN = { single: "Single-turn questions", 1: "Conversations: turn 1", 2: "Turn 2", 3: "Turn 3", 4: "Turn 4 and later" };
  const PART = { reading_s: "Reading new stories first", sources_s: "Finding the sources", queue_s: "Waiting for the model to be free", load_s: "Loading the model", writing_s: "Writing the answer" };
  const box = $("#metrics"), body = $("#m-body"), charts = [];
  let data = null, shown = "", timer = 0, run = 0;

  const tile = (k, v, note) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="small">${note}</div></div>`;

  function timeHtml(d) {
    const parts = Object.entries(d.parts || {}), most = Math.max(...parts.map(([, v]) => v), 0.001);
    return `<section class="card"><h2>Time taken to answer</h2>
      <div class="tiles">${tile("Typical", secs(d.median_s), "half were faster")}${tile("Slow ones", secs(d.slow_s), "9 in 10 were at least this fast")}${tile("Timed", d.timed.toLocaleString(), "questions and briefs")}</div>
      ${d.timed ? `<div class="chart-box short"><canvas id="m-time" role="img" aria-label="Typical seconds to answer, by day. The numbers are in the table by day below."></canvas></div>
      <h3 class="m-gap">Where the time goes, on average</h3>
      <div class="m-parts">${parts.map(([k, v]) => `<span>${PART[k]}</span><i><b style="width:${(100 * v / most).toFixed(1)}%"></b></i><span class="num">${secs(v)}</span>`).join("")}</div>` : ""}</section>`;
  }

  function truthHtml(d) {
    const s = d.score, wrong = s.wrong + s.missing;
    return `<section class="card"><h2>Factual accuracy</h2>
      <div class="tiles">${tile("Facts that are true", pct(s.accuracy), s.facts ? `${s.true.toLocaleString()} of ${s.facts.toLocaleString()} checked` : "none checked yet")}
        ${tile("Not true", wrong.toLocaleString(), `${s.wrong} wrong, ${s.missing} not in the source`)}
        ${tile("Unsure", s.unsure.toLocaleString(), "not counted; your call")}</div>
      ${s.facts ? `<div class="chart-box short"><canvas id="m-true" role="img" aria-label="Share of facts that are true, by day. The numbers are in the table by day below."></canvas></div>` : ""}
      <p class="small m-gap">${d.waiting ? `<span class="spinner inline"></span>${many(d.waiting, "sentence")} still to check${d.status.ok ? "" : `. ${esc(d.status.note)}`}. ` : ""}${d.unchecked ? `${many(d.unchecked, "sentence")} couldn't be checked. ` : ""}${d.dropped ? `${many(d.dropped, "more sentence")} had a figure its source doesn't contain, or no source, and ${d.dropped === 1 ? "was" : "were"} removed before you saw ${d.dropped === 1 ? "it" : "them"}. ` : ""}</p>
      <p class="hint">The local model splits each sentence into facts and looks for each one in the original article. It's the same model that wrote
        the answer, so it can be wrong, and it can't tell if the article itself is. Mark facts yourself under Answers: your verdict replaces its own.
        ${d.ruled ? `<b>It agreed with you on ${d.agreed} of the ${many(d.ruled, "fact")} you marked.</b>` : ""}</p></section>`;
  }

  /** Do answers get slower or less true as a conversation goes on? The same whichever turn is picked above. */
  const turnsHtml = (d) => (!d.turns?.length ? "" : `<section class="card"><h2>Single-turn and multi-turn</h2>
    <p class="hint">${d.chats ? `${many(d.chats, "conversation")}, ${(d.chat_questions / d.chats).toFixed(1)} questions each on average. If follow-ups are less often true than first questions, the model is losing the thread.` : "No conversations yet. Ask a follow-up under an answer in News, and its turns are compared here."}</p>
    <div class="table-wrap"><table><thead><tr><th>Turn</th><th class="num">Questions</th><th class="num">Answered</th><th class="num">Typical time</th><th class="num">Facts true</th><th class="num">Facts checked</th></tr></thead>
    <tbody>${d.turns.map((t) => `<tr><td>${TURN[t.turn]}</td><td class="num">${t.answers}</td><td class="num">${pct(t.answered / t.answers)}</td><td class="num">${secs(t.median_s)}</td><td class="num">${pct(t.score.accuracy)}</td><td class="num">${t.score.facts}</td></tr>`).join("")}</tbody></table></div></section>`);

  const versionsHtml = (d) => `<section class="card"><h2>Compare models and prompts</h2>
    <p class="hint">A new row starts when you change the news model (under <a href="#general">General</a>) or the answer prompt changes, and follow-ups have a prompt of their own, so you can see whether it helped. Compare rows only once each has a few dozen facts.</p>
    <div class="table-wrap"><table><thead><tr><th>Model</th><th>Prompt</th><th>Since</th><th class="num">Questions</th><th class="num">Typical time</th><th class="num">Facts true</th><th class="num">Facts checked</th></tr></thead>
    <tbody>${d.versions.map((v) => `<tr><td>${esc(v.model)}${v.current ? ` <span class="small">in use</span>` : ""}</td><td><code>${esc(v.prompt)}</code>${v.follow_up ? ` <span class="small">follow-ups</span>` : ""}</td><td>${when(v.since)}</td><td class="num">${v.answers}</td>
      <td class="num">${secs(v.median_s)}</td><td class="num">${pct(v.score.accuracy)}</td><td class="num">${v.score.facts}</td></tr>`).join("")}</tbody></table></div>
    <details class="m-gap" data-keep="daily"><summary>By day, as a table</summary><div class="table-wrap"><table><thead><tr><th>Day</th><th class="num">Questions</th><th class="num">Typical time</th><th class="num">Facts true</th><th class="num">Facts checked</th></tr></thead>
    <tbody>${[...d.daily].reverse().map((x) => `<tr><td>${day(x.day)}</td><td class="num">${x.answers}</td><td class="num">${secs(x.median_s)}</td><td class="num">${pct(x.score.accuracy)}</td><td class="num">${x.score.facts}</td></tr>`).join("")}</tbody></table></div></details></section>`;

  function factHtml(f) {
    const [mark, label, tone] = VERDICT[f.yours || f.verdict];
    const btn = (v, text) => `<button type="button" class="chip" data-fact="${f.id}" data-yours="${v}" aria-pressed="${f.yours === v}">${text}</button>`;
    return `<li><div class="m-fact"><span class="m-verdict ${tone}">${mark} ${label}</span><span>${esc(f.fact)}</span><span class="m-mark">${btn("true", "True")}${btn("wrong", "Wrong")}</span></div>
      <div class="small">${f.yours ? `Your verdict; the checker said “${VERDICT[f.verdict][1].toLowerCase()}”. ` : ""}${f.quote ? `Source: “${esc(f.quote)}”` : "No matching passage found."}${f.basis === "article" ? "" : f.basis === "notes" ? " · checked against the stored notes, not an article" : " · some sources checked from the stored notes"}</div></li>`;
  }
  const src = (s) => (/^https?:/.test(s.url || "") ? `<a href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)}">${esc(s.publisher || "source")}</a>` : `<span title="${esc(s.title)}">${esc(s.publisher || "source")}</span>`);
  const pointHtml = (p) => `<div class="m-point"><p>${esc(p.text)} <span class="cites">${p.from === "filings" ? "Filings" : "News"}: ${p.sources.map(src).join(" · ")}</span></p>
    ${p.facts.length ? `<ul>${p.facts.map(factHtml).join("")}</ul>` : `<p class="small">${p.state === "failed" ? "Couldn't be checked." : "Waiting to be checked."}</p>`}</div>`;
  function answerHtml(a) {
    const s = a.score, bad = s.wrong + s.missing, open = a.points.some((p) => p.state === "queued" || p.state === "checking");
    const result = a.error ? "Failed" : !a.points.length ? "No answer" : bad ? `<span class="neg">${bad} of ${s.facts} not true</span>` : s.facts ? `All ${s.facts} true` : open ? "Not checked yet" : "Unsure";
    return `<details class="m-answer${a.turns > 1 && a.turn > 1 ? " follow" : ""}" data-keep="a${a.id}"><summary><span class="m-q">${a.turns > 1 ? `<span class="m-turn">Turn ${a.turn}</span>` : ""}${a.question ? esc(a.question) : `Brief on ${esc(a.symbols)}`}</span>
        <span class="small">${when(a.ts)}</span><span class="num">${a.writing_s == null ? "–" : secs(a.total_s)}</span><span class="num">${result}</span></summary>
      ${a.means && a.means !== a.question ? `<p class="small">Read as: ${esc(a.means)}</p>` : ""}${a.error ? `<p class="small">${esc(a.error)}</p>` : a.answered ? "" : `<p class="small">Neither the filings nor the news answered this.</p>`}${a.part_error ? `<p class="small">One of the two sources failed: ${esc(a.part_error)}</p>` : ""}${a.points.map(pointHtml).join("")}
      ${a.writing_s == null ? "" : `<p class="small">${Object.keys(PART).filter((k) => a[k] >= 0.05).map((k) => `${PART[k]} ${secs(a[k])}`).join(" · ")}</p>`}</details>`;
  }
  const answersHtml = (d) => `<section class="card"><h2>Answers</h2><p class="hint">${d.answers > d.recent.length ? `The latest ${d.recent.length}. ` : ""}${d.unanswered ? `${many(d.unanswered, "question")} had no answer. ` : ""}${d.failed ? `${d.failed} failed. ` : ""}Each question is listed once, with its news and its filings together. Open one to see its facts, the ones that aren't true first, and correct a verdict.</p>
    ${d.recent.map(answerHtml).join("")}</section>`;

  /** One measure per chart, a column per day. */
  function column(id, d, value, fmt, max, tip) {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    const line = css("--line"), ink = css("--muted");
    charts.push(new Chart(canvas, {
      type: "bar",
      data: { labels: d.daily.map((x) => day(x.day)), datasets: [{ data: d.daily.map(value), backgroundColor: css("--accent"), maxBarThickness: 24, borderRadius: { topLeft: 4, topRight: 4 } }] },
      options: {
        animation: false, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        scales: { x: { grid: { display: false }, border: { color: line }, ticks: { color: ink, maxRotation: 0, autoSkipPadding: 12 } },
                  y: { beginAtZero: true, max, grid: { color: line }, border: { display: false }, ticks: { color: ink, maxTicksLimit: 5, callback: fmt } } },
        plugins: { legend: { display: false }, tooltip: { displayColors: false, padding: 10, cornerRadius: 9, backgroundColor: css("--surface"), titleColor: css("--ink"), bodyColor: css("--ink-2"),
          borderColor: css("--line-2"), borderWidth: 1, callbacks: { label: (c) => tip(d.daily[c.dataIndex]) } } },
      },
    }));
  }

  function draw() {
    const open = new Set([...body.querySelectorAll("details[open]")].map((x) => x.dataset.keep));
    const focus = document.activeElement?.dataset?.fact && [document.activeElement.dataset.fact, document.activeElement.dataset.yours];
    charts.splice(0).forEach((c) => c.destroy());
    if (!data.answers && $("#m-turn").value) {
      body.innerHTML = `<section class="card"><h2>None of those yet</h2><p>No questions with this turn in this period. Ask a follow-up under an answer in <a href="/#/news">News</a>.</p></section>${turnsHtml(data)}`;
      return;
    }
    if (!data.answers) {
      body.innerHTML = `<section class="card"><h2>Nothing measured yet</h2><p>Ask something in <a href="/#/news">News</a>, such as “why is Nvidia falling?”. Its time shows here straight away, and its facts are checked over the next minute or two.</p>
        ${data.status.ok ? "" : `<p class="small">${esc(data.status.note)}</p>`}</section>`;
      return;
    }
    body.innerHTML = `<div class="grid2">${timeHtml(data)}${truthHtml(data)}</div>${turnsHtml(data)}${versionsHtml(data)}${answersHtml(data)}`;
    body.querySelectorAll("details").forEach((x) => { x.open = open.has(x.dataset.keep); });
    if (focus) $(`[data-fact="${focus[0]}"][data-yours="${focus[1]}"]`, body)?.focus({ preventScroll: true });
    column("m-time", data, (x) => x.median_s, (v) => `${v} s`, undefined, (x) => [`Typical ${secs(x.median_s)}`, many(x.timed, "answer")]);
    column("m-true", data, (x) => (x.score.accuracy == null ? null : x.score.accuracy * 100), (v) => `${v}%`, 100,
      (x) => [`${pct(x.score.accuracy)} true`, `${x.score.true} of ${many(x.score.facts, "fact")}`]);
  }

  async function load() {
    clearTimeout(timer);
    const mine = ++run;
    try {
      const r = await fetch(`/api/metrics?days=${$("#m-days").value}&kind=${$("#m-kind").value}&turn=${$("#m-kind").value === "brief" ? "" : $("#m-turn").value}`), text = await r.text();
      if (mine !== run) return;
      if (!r.ok) { let why = ""; try { why = JSON.parse(text).error; } catch { /* not JSON */ } throw new Error(why || "Couldn't load the metrics."); }
      if (text !== shown) { data = JSON.parse(text); shown = text; draw(); }
    } catch (e) {
      if (mine !== run) return;
      shown = "";
      charts.splice(0).forEach((c) => c.destroy());
      body.innerHTML = `<section class="card error">${esc(e.message)}</section>`;
    }
    if (!box.hidden) timer = setTimeout(load, data?.waiting ? 5000 : 30000);
  }

  body.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-fact]");
    if (!b) return;
    const yours = b.getAttribute("aria-pressed") === "true" ? null : b.dataset.yours;      // pressing it again takes it back
    const r = await fetch(`/api/metrics/fact/${b.dataset.fact}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ yours }) }).catch(() => null);
    if (r?.ok) load();
    else b.closest("li").insertAdjacentHTML("beforeend", `<div class="small neg" role="alert">Couldn't save that.</div>`);
  });
  for (const id of ["#m-days", "#m-kind", "#m-turn"]) $(id).addEventListener("change", () => { $("#m-turn").hidden = $("#m-kind").value === "brief"; load(); });      // briefs have no turns
  window.addEventListener("themechange", () => { if (data && !box.hidden) draw(); });

  function tab() {
    const on = location.hash === "#metrics";
    box.hidden = !on;
    $("#general").hidden = on;
    document.querySelectorAll(".subtabs a").forEach((a) => { const me = (a.hash === "#metrics") === on; a.classList.toggle("active", me); if (me) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    $(".band p").textContent = on ? "How fast the news answers are, and how many of their facts are true." : "Optional keys, the news model, and the limits every order is checked against.";
    if (on) load(); else clearTimeout(timer);
  }
  window.addEventListener("hashchange", tab);
  tab();
})();
