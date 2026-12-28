"""The live price stream: what's kept from it, and that it follows only what's on screen."""
import time

import pytest

from seasonality.market import ticks as TK


def msg(symbol="NVDA", price=100.0, at=1000, hours=1):
    return {"id": symbol, "price": price, "time": str(at), "market_hours": hours}


@pytest.fixture
def ticks(monkeypatch):
    t = TK.Ticks()
    monkeypatch.setattr(t, "_loop", lambda: None)
    return t


def test_keeps_the_newest_regular_price_of_what_was_asked_for(ticks):
    assert ticks.latest(["NVDA", "AAPL"]) == {}
    for m in (msg(price=101, at=2000), msg(price=99, at=1000), msg(price=150, at=3000, hours=2), msg("TSLA"), msg(price=0, at=4000), {"error": "x"}, {"id": "NVDA"}):
        ticks.take(m)
    assert ticks.latest(["NVDA", "AAPL", "TSLA"]) == {"NVDA": {"price": 101.0, "at": 2000}}      # older, after-hours, unasked and broken ones ignored


def test_old_prices_and_unwatched_symbols_go(ticks, monkeypatch):
    ticks.latest(["NVDA"])
    ticks.take(msg())
    now = time.time()
    monkeypatch.setattr(TK.time, "time", lambda: now + TK.FRESH + 1)
    assert ticks.latest(["NVDA"]) == {} and ticks._wanted() == {"NVDA"} and not ticks._done()
    monkeypatch.setattr(TK.time, "time", lambda: now + 2 * TK.FRESH + 2)
    assert ticks._done() and ticks._thread is None


def test_follows_what_is_on_screen_and_survives_a_failure(monkeypatch):
    import yfinance as yf
    log, tries = [], []

    class Socket:
        def __init__(self, verbose):
            tries.append(1)

        async def subscribe(self, s):
            if len(tries) == 1:
                raise OSError("offline")
            log.append(("+", s))

        async def unsubscribe(self, s):
            log.append(("-", s))

        async def listen(self, take):
            import asyncio
            take(msg())
            await asyncio.sleep(60)

        async def close(self):
            log.append("closed")

    monkeypatch.setattr(yf, "AsyncWebSocket", Socket)
    monkeypatch.setattr(TK, "RETRY", (0.01, 0.01))
    monkeypatch.setattr(TK, "KEEP", 1.2)
    t, end = TK.Ticks(), time.time() + 8
    t.latest(["AAPL"])
    while time.time() < end and not t.latest(["NVDA"]):
        time.sleep(0.05)
    assert t.latest(["NVDA"])["NVDA"]["price"] == 100.0
    while time.time() < end and ("-", ["AAPL"]) not in log:
        t.latest(["NVDA"])                                  # only this one is still on a page
        time.sleep(0.05)
    while time.time() < end and t._thread:
        time.sleep(0.05)
    assert t._thread is None                                # nobody asked for a while: it let go
    assert ("-", ["AAPL"]) in log and "closed" in log


def test_api(monkeypatch):
    from seasonality.web import app as W
    monkeypatch.setattr(TK, "latest", lambda s: {x: {"price": 1.0, "at": 5} for x in s if x == "NVDA"})
    c = W.app.test_client()
    assert c.get("/api/ticks?symbols=nvda,^GSPC").get_json() == {"NVDA": {"price": 1.0, "at": 5}}
    assert c.get("/api/ticks?symbols=<b>").status_code == 400
