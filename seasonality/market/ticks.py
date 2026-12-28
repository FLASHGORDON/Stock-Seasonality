"""Prices as they trade, from Yahoo's free stream: about one a second for a busy US stock.

One connection for the whole server, and only for the symbols a page has asked about in the last minute; with none it closes. Nothing
waits for it: latest() answers from memory, and a symbol the stream says nothing about (most indexes and futures) is left
out, so the pages keep the prices they poll for. Yahoo doesn't document the stream; it can change or stop.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

log = logging.getLogger(__name__)
KEEP = 60          # seconds a symbol is followed after a page last asked for it
FRESH = 90         # seconds a price counts as live
REGULAR = 1        # Yahoo's code for the regular session, as opposed to before and after hours
RETRY = (3, 60)    # seconds to wait after a failed connection: at first, and at most


class Ticks:
    def __init__(self):
        self._guard = threading.Lock()
        self._asked: dict[str, float] = {}      # symbol -> when a page last asked
        self._last: dict[str, dict] = {}        # symbol -> {"price", "at": Yahoo's time in ms, "got": ours}
        self._thread: threading.Thread | None = None

    def latest(self, symbols: list[str]) -> dict[str, dict]:
        """{symbol: {"price", "at"}} for those that traded in the last minute and a half. Asking keeps them followed."""
        now = time.time()
        with self._guard:
            self._asked.update(dict.fromkeys(symbols, now))
            if self._asked and self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="ticks", daemon=True)
                self._thread.start()
            return {s: {"price": t["price"], "at": t["at"]} for s in symbols if (t := self._last.get(s)) and now - t["got"] < FRESH}

    def _wanted(self) -> set[str]:
        old = time.time() - KEEP
        with self._guard:
            self._asked = {s: t for s, t in self._asked.items() if t > old}
            self._last = {s: t for s, t in self._last.items() if s in self._asked}
            return set(self._asked)

    def _done(self) -> bool:
        """Nobody is looking: let the thread go, unless someone asks at this very moment."""
        if self._wanted():
            return False
        with self._guard:
            if self._asked:
                return False
            self._thread = None
            return True

    def take(self, m: dict) -> None:
        """One message of the stream."""
        try:
            symbol, price, at = m["id"], float(m["price"]), int(m["time"])
        except (KeyError, TypeError, ValueError):
            return
        if m.get("market_hours") != REGULAR or not price > 0:
            return
        with self._guard:
            if symbol in self._asked and at >= self._last.get(symbol, {}).get("at", 0):
                self._last[symbol] = {"price": round(price, 6), "at": at, "got": time.time()}

    def _loop(self) -> None:
        wait = RETRY[0]
        while not self._done():
            began = time.time()
            try:
                asyncio.run(self._follow())
            except Exception as e:  # noqa: BLE001 - offline, or Yahoo closed the door; the pages still poll
                log.warning("Yahoo's price stream failed: %s", e)
                wait = RETRY[0] if time.time() - began > 60 else min(wait * 2, RETRY[1])
                time.sleep(wait)

    async def _follow(self) -> None:
        """Stay connected, and keep what's subscribed in step with what's on the pages, until nothing is."""
        import yfinance as yf
        ws, have, listening = yf.AsyncWebSocket(verbose=False), set(), None
        try:
            while want := self._wanted():
                if new := want - have:
                    await ws.subscribe(sorted(new))
                if gone := have - want:
                    await ws.unsubscribe(sorted(gone))
                have = want
                listening = listening or asyncio.create_task(ws.listen(self.take))
                await asyncio.wait([listening], timeout=0.5)
                if listening.done():
                    listening.result()      # raises what ended it
                    raise ConnectionError("the stream ended")
        finally:
            if listening and not listening.done():
                listening.cancel()          # it closes the connection on its way out
                await asyncio.wait([listening], timeout=5)
            else:
                await ws.close()


_ticks = Ticks()
latest = _ticks.latest
