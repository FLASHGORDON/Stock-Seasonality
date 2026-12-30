"use strict";
// Live: notes on what was said on Bloomberg in the last 24 hours (seasonality/livenotes). On the dashboard's News tab beside What
// happened, and in the widget's Live tab under the player. Uses the page's $, api and esc.
function liveNotes(box, visible) {
  const PAGE = 20, st = { data: null, shown: PAGE, open: new Map(), busy: false, timer: 0, html: "" };
  const clock = (ts) => { const d = new Date(ts * 1000), t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); return d.toDateString() === new Date().toDateString() ? t : `Yesterday, ${t}`; };
  function status(d) {
    if (d.problem) return `${esc(d.problem)}${d.next ? ` Trying again about ${clock(d.next)}.` : ""}`;
    if (d.doing === "writing") return "Writing notes…";
    if (d.doing) return d.notes.length ? "Listening…" : "Listening… the first notes take a minute or two, longer the first time.";
    return d.next ? `Next notes about ${clock(d.next + 60)}` : "Starting…";
  }
  const noteHtml = (n) => `<li class="ln-note"><small>${clock(n.start)}</small><h3>${esc(n.headline)}</h3><ul>${n.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>
    <div class="ln-more">${n.tickers.map((t) => `<button type="button" class="chip" data-newsym="${esc(t)}">${esc(t)}</button>`).join("")}<button type="button" class="ln-link" data-said="${n.window_id}" data-note="${n.id}" aria-expanded="${st.open.has(n.id)}">${st.open.has(n.id) ? "Hide" : "What was said"}</button></div>
    ${st.open.has(n.id) ? `<p class="ln-said">${esc(st.open.get(n.id))}</p>` : ""}</li>`;
  function draw() {
    const d = st.data;
    if (!d) return;
    const button = (on, text) => `<button type="button" class="${on ? "secondary sm btn" : "primary btn"}" data-live-on="${!on}" ${st.busy ? "disabled" : ""}>${text}</button>`;
    const notes = d.notes.slice(0, st.shown), html = `<div class="nv-head"><div><h2>Live from ${esc(d.channel)}</h2><p class="nv-sub" role="status">${d.on ? `<i class="ln-dot${d.problem ? " off" : ""}"></i>${status(d)}` : "Off"}</p></div>${d.on ? button(true, "Turn off") : ""}</div>
      ${!d.on ? `<div class="ln-off"><p>${d.can ? esc(d.can) : `This computer can listen to ${esc(d.channel)}'s free stream and write short notes on what's said. It works for about half a minute in every five. Everything is erased after ${d.hours} hours.`}</p>${d.can ? "" : button(false, "Turn on")}</div>` : ""}
      <div class="ln-list" tabindex="-1">${notes.length ? `<ul>${notes.map(noteHtml).join("")}</ul>` : d.on ? `<p class="nv-none">Nothing noted yet. Adverts, trailers and small talk are left out.</p>` : ""}
      ${d.notes.length > notes.length ? `<button type="button" class="secondary sm btn nv-more" data-ln-more>Show more</button>` : ""}
      ${notes.length ? `<p class="ln-foot">Written by the model on this computer from speech turned into text. Names and meaning can be wrong; check before acting on it. <a href="${esc(d.url)}" target="_blank" rel="noopener">Watch ${esc(d.channel)} ↗</a></p>` : ""}</div>`;
    if (html === st.html) return;           // leaves the scroll and a text selection alone
    const at = $(".ln-list", box)?.scrollTop || 0, held = document.activeElement?.closest?.("[data-note]")?.dataset.note;
    box.innerHTML = st.html = html;
    $(".ln-list", box).scrollTop = at;
    if (held && box.contains($(`[data-note="${held}"]`, box))) $(`[data-note="${held}"]`, box).focus({ preventScroll: true });
  }
  async function load() {
    clearTimeout(st.timer);
    if (visible()) {
      try { st.data = await api("/api/live/notes"); draw(); }
      catch (e) { if (!st.data) box.innerHTML = `<p class="nv-none">Couldn't load the live notes: ${esc(e.message)}</p>`; }
    }
    clearTimeout(st.timer);
    st.timer = setTimeout(load, st.data?.on && !st.data.notes.length ? 5000 : 30_000);
  }
  box.addEventListener("click", async (e) => {
    const turn = e.target.closest("[data-live-on]"), said = e.target.closest("[data-said]");
    if (e.target.closest("[data-ln-more]")) { st.shown += PAGE; return draw(); }
    if (turn && !st.busy) {
      st.busy = true; draw();
      try { st.data = await api("/api/live/notes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on: turn.dataset.liveOn === "true" }) }); }
      catch (x) { st.data = { ...st.data, can: x.message }; }
      st.busy = false; draw();
      return load();
    }
    if (said) {
      const id = Number(said.dataset.note);
      if (!st.open.delete(id)) {
        let text;
        try { text = (await api(`/api/live/said/${said.dataset.said}`)).text; } catch (x) { text = x.message; }
        st.open.set(id, text);
      }
      draw();
    }
  });
  return load;
}
