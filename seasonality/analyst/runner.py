"""The background loop: screen, assess, write up what qualifies, sleep, repeat.

Started by the dashboard server (web.app.start_background), never by tests or the terminal commands. Set ANALYST=off
in the environment (or .env) to turn it off.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta

from seasonality.analyst import assess as AS
from seasonality.analyst import evidence as E
from seasonality.analyst import writer as W
from seasonality.analyst.store import Store, plain

log = logging.getLogger(__name__)

FIRST_RUN_DELAY = 90          # seconds after start-up, so the server and the widget come up first
INTERVAL_MARKET = 30 * 60     # while US stocks trade, pre-market and after hours included
INTERVAL_CLOSED = 3 * 60 * 60


def enabled() -> bool:
    return os.environ.get("ANALYST", "on").strip().lower() not in ("off", "0", "false", "no")


class Analyst:
    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self.wake = threading.Event()
        self.running = False
        self.next_run: float | None = None
        self.thread: threading.Thread | None = None

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, name="analyst", daemon=True)
        self.thread.start()

    def run_now(self) -> None:
        self.wake.set()

    def _interval(self) -> int:
        from seasonality.strategies.hedge import market_clock
        c = market_clock()
        return INTERVAL_MARKET if c["us_open"] or c["ext_session"] else INTERVAL_CLOSED

    def _loop(self) -> None:
        last = self.store.data.get("last_run")
        delay = FIRST_RUN_DELAY
        if last:  # after a restart, don't rescan sooner than the schedule would have
            due = datetime.fromisoformat(last).timestamp() + self._interval()
            delay = max(FIRST_RUN_DELAY, due - time.time())
        while True:
            self.next_run = time.time() + delay
            self.wake.wait(delay)
            self.wake.clear()
            try:
                self.cycle()
            except Exception as e:  # keep the loop alive; the page shows the error
                log.exception("Analyst cycle failed")
                with self.store.lock:
                    self.store.data["last_error"] = f"{type(e).__name__}: {e}"
                    self.store.save()
            delay = self._interval()

    # ---------------------------------------------------------------- one cycle
    def _sources(self) -> tuple[list[dict], list[str], list[str]]:
        from seasonality.market import activity as AC
        from seasonality.strategies import picks as P
        from seasonality.strategies.hedge import market_clock

        try:
            hot = AC.hot_stocks(market_clock()["session_fraction"])
        except Exception as e:  # Yahoo's screeners can fail; the large caps and your list still get checked
            log.warning("Analyst: hot stocks unavailable: %s", e)
            hot = []
        return hot, list(P.BASE), P.my_tickers()

    def cycle(self, now: datetime | None = None) -> dict:
        from seasonality.strategies import picks as P

        now = now or datetime.now()
        today = now.date().isoformat()
        t0 = time.time()
        self.running = True
        try:
            hot, base, mine = self._sources()
            cands = E.candidates(hot, base, mine)
            hot_by = {r["symbol"].upper(): r for r in hot}
            rows = P.score_list(list(cands))
            by_t = {r["ticker"]: r for r in rows}
            cases = self.store.cases()
            # the shortlist, plus every open case, so a case ends only when it's been re-checked and failed
            deep = {r["ticker"]: r for r in E.shortlist(rows)}
            for t, c in cases.items():
                if c.get("active") and t in by_t:
                    deep.setdefault(t, by_t[t])

            assessed = []
            for t, row in deep.items():
                try:
                    ev = E.gather(row, cands.get(t, ["open case"]), hot_by.get(t), now.date())
                except Exception as e:
                    log.warning("Analyst: evidence for %s failed: %s", t, e)
                    continue
                assessed.append((ev, AS.assess(ev)))

            written = self._update(assessed, today, now)
            stats = {"candidates": len(cands), "scored": len(rows), "deep": len(assessed),
                     "qualified": sum(a["qualifies"] for _, a in assessed), "written": written,
                     "seconds": round(time.time() - t0, 1)}
            with self.store.lock:
                self.store.prune(today)
                self.store.data.update(last_run=now.isoformat(timespec="seconds"), last_scan=stats, last_error=None)
                self.store.save()
            log.info("Analyst: %s", stats)
            return stats
        finally:
            self.running = False

    def _update(self, assessed: list[tuple[dict, dict]], today: str, now: datetime) -> int:
        """Open, refresh or end cases. Returns how many Claude calls were made."""
        stamp = now.isoformat(timespec="seconds")
        cases = self.store.cases()
        qualifying = sorted([(ev, a) for ev, a in assessed if a["qualifies"]], key=lambda x: x[1]["score"], reverse=True)
        checked = {ev["ticker"] for ev, _ in assessed}
        calls = 0
        for ev, a in qualifying:
            t = ev["ticker"]
            old = cases.get(t)
            fp = AS.fingerprint(ev, a)
            reopened = old is None or not old.get("active")
            stale_text = old is not None and (old.get("written_at") or "") < (now - timedelta(days=W.REWRITE_DAYS)).isoformat()
            must_write = reopened or old.get("fingerprint") != fp or stale_text
            budget = calls < W.MAX_CALLS_PER_CYCLE and self.store.calls_today(today) < W.daily_cap()
            writeup, meta, written_at = (old or {}).get("writeup"), (old or {}).get("meta") or {}, (old or {}).get("written_at")
            if must_write and budget:
                E.add_story(ev)
                writeup, meta = W.write(ev, a)
                written_at = stamp
                if meta.get("called"):
                    calls += 1
                    self.store.count_call(meta.get("usage"), today)
                # a template written for want of a key is final; one written after an API error is retried next cycle
                if meta["writer"] == "template" and meta.get("called"):
                    fp = None
            elif must_write and (writeup is None or reopened):
                writeup, meta, written_at, fp = W.template(ev, a), {"writer": "template", "note":
                                                 "Claude's daily limit for the analyst is used up; written by the rules for now"}, stamp, None
            elif must_write:
                fp = old.get("fingerprint")  # keep the old write-up; rewrite when there's budget again
                meta = {**meta, "outdated": True}
            cases[t] = plain({
                "ticker": t, "name": ev["name"], "active": True,
                "first_seen": stamp if reopened else old.get("first_seen"),
                "seen": False if reopened else old.get("seen", False),
                "updated": stamp, "ended": None,
                "fingerprint": fp, "written_at": written_at, "writeup": writeup, "meta": meta,
                "assessment": a, "evidence": ev,
            })
        live = {ev["ticker"] for ev, _ in qualifying}
        for t, c in cases.items():
            if c.get("active") and t in checked and t not in live:
                c.update(active=False, ended=stamp)
                v = next(a for ev, a in assessed if ev["ticker"] == t)
                ev = next(ev for ev, _ in assessed if ev["ticker"] == t)
                if v["veto"]:
                    c["end_reason"] = f"red flag: {v['veto']}"
                elif ev["signals"][v["style"]]["tone"] != "good":
                    c["end_reason"] = "no pick style calls it Favorable any more"
                else:
                    c["end_reason"] = f"score fell to {v['score']:.1f} (a case needs {AS.QUALIFY:.0f})"
                c["evidence"], c["assessment"] = plain(ev), plain(v)
        return calls

    # ---------------------------------------------------------------- read side, for the API
    def status(self) -> dict:
        d = self.store.data
        return {"enabled": enabled(), "running": self.running, "last_run": d.get("last_run"),
                "next_run": datetime.fromtimestamp(self.next_run).isoformat(timespec="seconds") if self.next_run else None,
                "last_scan": d.get("last_scan"), "last_error": d.get("last_error"),
                "calls_today": self.store.calls_today(), "daily_cap": W.daily_cap(), "model": W.model(),
                "claude_configured": W.configured(), "usage": d.get("usage"), "qualify": AS.QUALIFY}

    def summaries(self) -> list[dict]:
        out = []
        for c in self.store.cases().values():
            a, w, sig = c["assessment"], c.get("writeup") or {}, c["evidence"]["signals"]
            out.append({"ticker": c["ticker"], "name": c["name"], "active": c["active"], "seen": c.get("seen", False),
                        "first_seen": c.get("first_seen"), "updated": c.get("updated"), "ended": c.get("ended"),
                        "end_reason": c.get("end_reason"), "score": a["score"], "style": a["style"],
                        "headline": w.get("headline"), "conviction": w.get("conviction"),
                        "writer": (c.get("meta") or {}).get("writer"), "price": sig.get("price"),
                        "prob_up_20d": sig.get("prob_up_20d"), "expected_20d": sig.get("expected_20d")})
        out.sort(key=lambda s: (s["active"], s["score"]), reverse=True)
        return out


_analyst: Analyst | None = None
_guard = threading.Lock()


def get() -> Analyst:
    global _analyst
    with _guard:
        if _analyst is None:
            _analyst = Analyst()
        return _analyst


def start() -> bool:
    """Start the background loop once per process. Returns whether it's running."""
    if not enabled():
        log.info("Analyst is off (ANALYST=off)")
        return False
    get().start()
    return True
