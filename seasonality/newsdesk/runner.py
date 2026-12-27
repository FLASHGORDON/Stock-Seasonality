"""The background loop: collect the feeds, have the model read what's new, file it under its stocks. And what the API calls.

Started by the dashboard server (web.app.start_background). Set NEWSDESK=off in the environment (or .env) to turn it off;
the News tab then shows plain headlines again.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from seasonality.market import news as N
from seasonality.newsdesk import answer as A
from seasonality.newsdesk import digest as D
from seasonality.newsdesk import llm
from seasonality.newsdesk import reader as R
from seasonality.newsdesk.store import Store, when

log = logging.getLogger(__name__)

FIRST_RUN_DELAY = 20       # seconds after start-up, so the server comes up first
COLLECT_EVERY = 10 * 60
WATCH_FOR = 24 * 3600      # a stock seen on screen is read for this long after
MAX_WATCHED = 80
BACKLOG_DAYS = 2           # the background reads stories this fresh; a stock you search gets SEARCH_DAYS
SEARCH_DAYS = 7
QUIET_DAYS = 120           # a searched stock with little fresh news gets its latest stories back to here
QUIET_STORIES = 5          # ... until it has this many
LETTER_DAYS = 30           # investors' newsletters are rare and stay interesting for longer
RECENT = 8                 # kept items shown to the reader so it can spot a second report of the same event
RETRY = 60                 # seconds before trying again when Ollama isn't there


def enabled() -> bool:
    return os.environ.get("NEWSDESK", "on").strip().lower() not in ("off", "0", "false", "no")


class Desk:
    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.collected = 0.0
        self.asked: set[str] = set()       # stocks that have been on screen: a new one is fetched now, not at the next round
        self.reading: str | None = None
        self.last_error: str | None = None

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, name="newsdesk", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        self.store.reclaim()
        self.wake.wait(FIRST_RUN_DELAY)
        while True:
            self.wake.clear()       # before looking for work, so a request made meanwhile isn't missed
            try:
                if not llm.status()["ok"]:      # nothing to read with: don't fetch or queue stories
                    self.wake.wait(RETRY)
                    continue
                if time.time() - self.collected > COLLECT_EVERY:
                    self.collect()
                pause = 0 if self.read_next() else 30
            except llm.LLMError as e:
                self.last_error, pause = str(e), RETRY if e.down else 5
            except Exception as e:  # keep the loop alive; the page shows the error
                log.exception("News desk failed")
                self.last_error, pause = f"{type(e).__name__}: {e}", RETRY
            if pause:
                self.wake.wait(pause)

    def collect(self) -> int:
        """Queue what's new in the feeds of your own stocks and those on screen in the last day."""
        from seasonality.strategies import picks as P
        self.collected = time.time()
        symbols = list(dict.fromkeys([*P.my_tickers(), *self.store.watched(WATCH_FOR, MAX_WATCHED)]))[:MAX_WATCHED]
        since = time.time() - BACKLOG_DAYS * 86400
        self.store.drop_queued(time.time() - SEARCH_DAYS * 86400)
        with ThreadPoolExecutor(8) as pool:
            feeds = dict(zip(symbols, pool.map(N.ticker_news, symbols)))
        items = [i for i in N.merge(feeds, 10_000) if when(i["published"]) > since]
        letters = [i for i in N._newsletters(symbols) if when(i["published"]) > time.time() - LETTER_DAYS * 86400]
        n = self.store.add(items + letters)
        log.info("News desk: %d new stories for %d stocks", n, len(symbols))
        return n

    @staticmethod
    def names(symbols: list[str]) -> dict[str, str]:
        """Company names to check a story against. Foreign stocks and ETFs aren't on the SEC's list: ask Yahoo."""
        known = R.listed()
        extra = {s: N.company_info(s).get("name") or "" for s in symbols if s not in known and N.valid_symbol(s)}
        return {**known, **extra}

    @staticmethod
    def worth_reading(items: list[dict]) -> list[dict]:
        """A searched stock's stories to read: the last week's, topped up with older ones when it's rarely in the news."""
        items = sorted(items, key=lambda i: when(i["published"]), reverse=True)
        week, limit = time.time() - SEARCH_DAYS * 86400, time.time() - QUIET_DAYS * 86400
        return [i for n, i in enumerate(items) if when(i["published"]) > (limit if n < QUIET_STORIES else week)]

    def read_next(self) -> bool:
        """Read one story. False when there's nothing to read."""
        s = self.store.claim()
        if s is None:
            return False
        self.reading = s["title"]
        try:
            recent = self.store.kept(s["feeds"], SEARCH_DAYS, RECENT) if s["feeds"] else []
            self.store.save(s["id"], R.read(s, recent, self.names(s["feeds"])), llm.model())
            self.last_error = None
        except llm.LLMError as e:
            self.store.release(s["id"], None if e.down else str(e))
            raise
        except Exception as e:
            self.store.release(s["id"], f"couldn't be read ({type(e).__name__})")
            raise
        finally:
            self.reading = None
        return True

    # ---------------------------------------------------------------- for the API
    def status(self) -> dict:
        m = llm.status()
        return {"enabled": enabled(), "ok": enabled() and m["ok"], "model": m["model"], "reading": self.reading,
                "note": m["note"] if enabled() else "The news desk is turned off (NEWSDESK=off).", "last_error": self.last_error}

    def feed(self, symbols: list[str]) -> dict:
        """What's worth knowing about the stocks on screen: items from the last week, and one broker line per stock."""
        self.store.watch(symbols)
        if set(symbols) - self.asked:
            self.asked.update(symbols)
            self.collected = 0.0
            self.wake.set()
        return {"status": self.status(), "collecting": not self.collected, "items": self.store.kept(symbols, SEARCH_DAYS), "brokers": D.digests(symbols),
                "letters": [i for i in self.store.kept(None, LETTER_DAYS, 200) if i["type"] == "newsletter"],
                "counts": self.store.counts(symbols, SEARCH_DAYS)}

    def ticker(self, symbol: str) -> dict:
        """One stock's page. Its unread stories jump the queue; the page asks again until none are waiting."""
        self.store.watch([symbol], urgent=True)
        found = N.ticker_news(symbol)
        if self.store.add(self.worth_reading(found)) or self.store.counts([symbol], QUIET_DAYS)["waiting"]:
            self.wake.set()
        from seasonality.market import brokers as B
        return {"symbol": symbol, "status": self.status(), "items": self.store.kept([symbol], QUIET_DAYS), "found": len(found),
                "skipped": self.store.skipped(symbol, QUIET_DAYS), "counts": self.store.counts([symbol], QUIET_DAYS),
                "brokers": D.summarize(symbol, B.feed_items(symbol))}

    def brief(self, symbol: str, name: str = "") -> dict:
        return A.brief(self.store, symbol, name or symbol)

    def answer(self, symbols: list[str], question: str) -> dict:
        name = ", ".join(symbols) or "the stocks the reader follows"
        return A.write(A.sources(self.store, symbols), name, question[:A.MAX_QUESTION])


_desk: Desk | None = None
_guard = threading.Lock()


def get() -> Desk:
    global _desk
    with _guard:
        if _desk is None:
            _desk = Desk()
        return _desk


def start() -> bool:
    if not enabled():
        log.info("The news desk is off (NEWSDESK=off)")
        return False
    get().start()
    return True
