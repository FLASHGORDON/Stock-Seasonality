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
from seasonality.newsdesk import metrics as M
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
TIMELINE_DAYS = 14         # how far back the "What happened" list goes
TIMELINE_STORIES = 500     # ... and a limit per company that two weeks of news shouldn't reach
WEEK_DEEP = 200            # stories asked of Yahoo per stock by `main.py news`; its feed holds no more
WEEK_STORIES = 14          # ... and how many of them the model reads, shared out over the days
RATING_DAYS = 90           # broker ratings in the list go back further: Yahoo publishes them weeks late
RATINGS = 6                # ... the newest per company, when the list is about several
RETRY = 60                 # seconds before trying again when Ollama isn't there


def is_market(symbol: str) -> bool:
    """An index, currency, commodity or coin: not a company."""
    return any(c in symbol for c in "=^") or symbol.endswith("-USD")


def on_panel() -> list[str]:
    """What the Today page lists: Markets, then Your stocks."""
    from seasonality.strategies import picks as P
    from seasonality.web.today import BOARD
    return list(dict.fromkeys([*(s for s, _, _ in BOARD), *P.my_tickers()]))


def spread(items: list[dict], limit: int, name: str = "", symbol: str = "") -> list[dict]:
    """`limit` stories taken from each day in turn, so a busy today doesn't push out the rest of the week. Within a day,
    headlines that name the company go first (Yahoo files plenty under a stock that barely mention it), then the newest."""
    days: dict[int, list[dict]] = {}
    now = time.time()
    for i in sorted(items, key=lambda i: (not R.named_in(symbol, name, i["title"]), -when(i["published"]))):
        days.setdefault(int((now - when(i["published"])) // 86400), []).append(i)
    turns = [(n, d, i) for d, found in days.items() for n, i in enumerate(found)]
    return [i for _, _, i in sorted(turns, key=lambda t: t[:2])[:limit]]


def enabled() -> bool:
    return os.environ.get("NEWSDESK", "on").strip().lower() not in ("off", "0", "false", "no")


class Desk:
    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self.metrics = M.Metrics(self.store)
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.collected = 0.0
        self.asked: set[str] = set()       # stocks that have been on screen: a new one is fetched now, not at the next round
        self.reading: str | None = None
        self.awaited = False               # someone is on the page of the stock last read for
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
                busy = self.read_next()
                if not (busy and self.awaited):     # fact checks take turns with the stories nobody is waiting for
                    busy = self.metrics.check_next() or busy
                pause = 0 if busy else 30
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

    def fetch_week(self, symbols: list[str], per_stock: int = WEEK_STORIES, days: int = SEARCH_DAYS) -> dict:
        """Download the last `days` of news for these stocks and queue up to `per_stock` stories each. The background loop
        only takes each feed's newest few. -> {"new": stories queued, "stocks": [{symbol, found, picked, reach}]}, where
        reach is the age in days of the oldest story Yahoo gave, or None when it has nothing older than the week either."""
        since, known = time.time() - days * 86400, R.listed()
        with ThreadPoolExecutor(8) as pool:
            feeds = dict(zip(symbols, pool.map(lambda s: N.ticker_news(s, WEEK_DEEP), symbols)))
        chosen, stocks = {}, []
        for s, items in feeds.items():
            week = [i for i in items if when(i["published"]) > since]
            chosen[s] = spread(week, per_stock, known.get(s, ""), s)
            full = len(week) < len(items) or len(items) < WEEK_DEEP // 4      # older ones came too, or that's all there is
            stocks.append({"symbol": s, "found": len(week), "picked": len(chosen[s]),
                           "reach": None if full or not week else (time.time() - min(when(i["published"]) for i in week)) / 86400})
        return {"new": self.store.add(N.merge(chosen, 10_000)), "stocks": stocks}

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
        self.reading, self.awaited = s["title"], s["asked"]
        try:
            using = llm.model()        # it can be changed in Settings meanwhile
            recent = self.store.kept(s["feeds"], SEARCH_DAYS, RECENT) if s["feeds"] else []
            self.store.save(s["id"], R.read(s, recent, self.names(s["feeds"])), using)
            self.last_error = None
        except llm.LLMError as e:
            self.store.release(s["id"], None if e.down else str(e))
            raise
        except KeyboardInterrupt:           # Ctrl+C in `main.py news`: it's read next time
            self.store.release(s["id"])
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

    def _on_screen(self, symbols: list[str]) -> None:
        """Keep reading for these stocks. One that's new here is fetched now, not at the next round."""
        self.store.watch(symbols)
        if set(symbols) - self.asked:
            self.asked.update(symbols)
            self.collected = 0.0
            self.wake.set()

    def feed(self, symbols: list[str]) -> dict:
        """What's worth knowing about the stocks on screen: items from the last week, and one broker line per stock."""
        self._on_screen(symbols)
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

    def timeline(self, symbols: list[str], days: int = TIMELINE_DAYS, aside: bool = False, ratings: int | None = 0) -> dict:
        """The "What happened" list: every company's stories, newest first. A story about two companies is one item with
        both in "tickers". No story is about an index, a currency or gold the way it's
        about a company, so those show what was listed under them. Without the model, the plain headlines.
        `ratings` adds up to that many of each company's latest broker actions (type "broker"), from the last RATING_DAYS;
        None adds them all, with the ones that only repeat a rating."""
        self._on_screen(symbols)
        status, found, cut = self.status(), {}, []
        if status["ok"]:
            for s in symbols:
                role = "feed" if is_market(s) else "about"
                rows = self.store.kept([s], days, TIMELINE_STORIES + 1, role)
                if aside:
                    rows += [{**r, "finding": r["title"], "facts": [f"Set aside: {r['reason']}"] if r["reason"] else [], "also": [],
                              "aside": True} for r in self.store.aside(s, days, TIMELINE_STORIES + 1, role)]
                    rows.sort(key=lambda r: when(r["published"]), reverse=True)
                if len(rows) > TIMELINE_STORIES:
                    cut.append(s)
                for r in rows[:TIMELINE_STORIES]:
                    found.setdefault(r["id"], {**r, "tickers": []})["tickers"].append(s)
        else:
            since, per = time.time() - days * 86400, dict.fromkeys(symbols, 0)
            for r in N.news_for(symbols, TIMELINE_STORIES * len(symbols)):
                on = [s for s in r["symbols"] if per.get(s, TIMELINE_STORIES) < TIMELINE_STORIES]
                if when(r["published"]) > since and on:
                    for s in on:
                        per[s] += 1
                    found[r["id"]] = {**{k: r[k] for k in ("id", "title", "url", "publisher", "published")}, "finding": r["title"],
                                      "facts": [], "also": [], "effect": "neutral", "matters": None, "tickers": on}
        for r in self._ratings([s for s in symbols if not is_market(s)], ratings) if ratings != 0 else []:
            found[r["id"]] = r
        names = R.listed()
        return {"status": status, "days": days, "rating_days": RATING_DAYS, "companies": [{"ticker": s, "name": names.get(s, "")} for s in symbols],
                "items": sorted(found.values(), key=lambda r: when(r["published"]), reverse=True), "cut": cut, "most": TIMELINE_STORIES,
                "waiting": self.store.counts(symbols, days)["waiting"] if status["ok"] else 0}

    @staticmethod
    def _ratings(symbols: list[str], most: int | None) -> list[dict]:
        """Rating changes, target changes and new coverage as list items. A broker repeating itself isn't news, so those only
        come with everything (most=None), where they say what each broker thinks now."""
        from seasonality.market import brokers as B
        with ThreadPoolExecutor(8) as pool:
            feeds = pool.map(lambda s: B.feed_items(s, RATING_DAYS), symbols)
        out = []
        for s, actions in zip(symbols, feeds):
            told = sorted((a for a in actions if most is None or a["kind"] != "reiterate"), key=lambda a: a["published"], reverse=True)
            out += [{**{k: a[k] for k in ("id", "type", "kind", "title", "url", "publisher", "published")}, "finding": a["title"], "facts": [], "also": [],
                     **{k: a.get(k) for k in ("firm", "to_grade", "target", "prior_target")},
                     "effect": a["tone"] if a["tone"] in ("good", "bad") else "neutral",
                     "matters": "high" if a["kind"] in ("upgrade", "downgrade") else "medium", "tickers": [s]} for a in told[:most]]
        return out

    def brief(self, symbol: str, name: str = "", waited: float = 0, scope: str = "all") -> dict:
        return self._measured("brief", [symbol], "", waited, lambda stats: A.brief(self.store, symbol, name or symbol, stats, scope))

    def answer(self, symbols: list[str], question: str, waited: float = 0, scope: str = "all", on_point=None,
               chat: str | None = None, turn: int = 1, means: str | None = None, tv: bool = False) -> dict:
        """`chat` ties the questions of one conversation together, and `turn` counts them from 1; the earlier ones come from the metrics.
        `means` is a follow-up as a full question (answer.full_question): that is what's answered. `tv`: see answer.sources."""
        history = self.metrics.chat(chat, turn) if chat and turn > 1 else []
        name, question = ", ".join(symbols) or "the stocks the reader follows", question[:A.MAX_QUESTION]
        return self._measured("question", symbols, question, waited, lambda stats: A.answer(self.store, symbols, name, means or question, stats, scope, on_point, history, tv), chat, turn, means)

    def _measured(self, kind: str, symbols: list[str], question: str, waited: float, write, *chat) -> dict:
        """Write, and record it for Settings → Metrics. A brief reused as it was isn't the model's work, so it's not counted.
        `waited` is how long the page had been reading new stories before it asked."""
        stats, began, out, error = {}, time.monotonic(), None, None
        try:
            out = write(stats)
            return out
        except llm.LLMError as e:
            error = str(e)
            raise
        finally:
            if (out or error) and not stats.get("reused"):
                try:
                    self.metrics.record(kind, symbols, question, stats, waited, time.monotonic() - began, out, error, *chat)
                    self.wake.set()
                except Exception:       # never lose an answer over its bookkeeping
                    log.exception("Couldn't record the answer's metrics")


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
