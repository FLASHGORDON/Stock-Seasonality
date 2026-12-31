"use strict";
/* Prices as they trade (/api/ticks), for the widget and the News page. While something on screen trades it asks every second,
   and every ten seconds while nothing does. What the stream doesn't carry keeps the prices the page has. */
const livePrices = (() => {
  const got = {}, watchers = [];
  let timer = 0, run = 0, asked = "", hurry = 0;
  /** Not pounds against pence. */
  const alike = (a, b) => a / b < 2 && b / a < 2;
  async function beat() {
    clearTimeout(timer);
    const mine = ++run, syms = document.hidden ? [] : [...new Set(watchers.flatMap((w) => w.symbols()))].filter(Boolean).slice(0, 60), key = syms.join(",");
    let wait = 10_000;
    if (key !== asked) { asked = key; hurry = 6; }        // a new stock's first price takes a moment to arrive
    if (syms.length) {
      try {
        const now = await api(`/api/ticks?symbols=${syms.map(encodeURIComponent).join(",")}`), news = new Set();
        for (const [sym, t] of Object.entries(now)) if (!(t.at <= got[sym]?.at)) { got[sym] = { ...t, seen: Date.now() }; news.add(sym); }
        if (Object.keys(now).length || hurry > 0) wait = 1000;
        hurry--;
        if (news.size && mine === run) watchers.forEach((w) => w.onPrices(news));
      } catch { /* the server is away: ask again in a while */ }
    }
    if (mine === run) timer = setTimeout(beat, wait);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) beat(); });
  return {
    /** symbols(): what's on screen now. onPrices(set): these have a new price. */
    watch(symbols, onPrices) { watchers.push({ symbols, onPrices }); clearTimeout(timer); timer = setTimeout(beat, 300); },
    /** Something else is on screen: don't wait for the next round. */
    soon() { clearTimeout(timer); timer = setTimeout(beat, 50); },
    /** {price, at} from the last minute and a half, or null. `like`: a price of the same stock, to compare the currency. */
    of(sym, like) { const t = got[sym]; return t && Date.now() - t.seen < 90_000 && (!isNum(like) || alike(t.price, like)) ? t : null; },
    /** A 1-day chart (/api/chart?range=1d) as {points: [[ms, price]], start, end, base, last, trading}, ending at the newest price there is. */
    day(d) {
      if (!d?.points?.length) return null;
      const end = Date.parse(d.close), t = this.of(d.symbol, d.price);
      if (t && t.at > Date.parse(d.at) && t.at <= end) Object.assign(d, { price: t.price, at: new Date(t.at).toISOString() });
      const points = d.points.map(([at, v]) => [Date.parse(at), v]), at = Date.parse(d.at), base = d.previous || points[0][1];
      if (at > points.at(-1)[0]) points.push([at, d.price]); else points.at(-1)[1] = d.price;
      return { points, start: Date.parse(d.open), end, base, last: d.price, trading: Date.now() < end && Date.now() - at < 20 * 60e3 };
    },
  };
})();
