"""The Today page: past windows from today's date, the market board, and the API around them."""
import os
import threading
from datetime import date

import numpy as np
import pandas as pd
import pytest

from seasonality.web import app as W
from seasonality.web import today as TD

CLOCK = {"us_open": True, "lse_open": False, "today": "2026-12-28"}


def series(start="2016-01-01", end="2026-12-24"):
    idx = pd.bdate_range(start, end)
    return pd.Series(100 * 1.001 ** np.arange(len(idx)), index=idx)


def test_paths_use_only_finished_past_years():
    p = series()
    got = TD.past_paths(p, date(2026, 12, 27), 20)
    assert list(got) == list(range(2016, 2026))                       # 2026 hasn't happened yet
    assert all(len(v) == 21 and v[0] == 0 and v[-1] == pytest.approx((1.001 ** 20 - 1) * 100) for v in got.values())
    assert list(TD.past_paths(series(end="2026-01-09"), date(2027, 1, 2), 20))[-1] == 2025
    assert len(TD.past_paths(series(end="2028-02-28"), date(2028, 2, 29), 20)) == 12      # leap day


def test_paths_match_the_prices():
    p = series() * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, len(series()))))
    i = p.index.searchsorted(pd.Timestamp("2020-07-04"), side="right") - 1      # a Saturday: Friday's close
    assert p.index[i] == pd.Timestamp("2020-07-03")
    assert TD.past_paths(p, date(2026, 7, 4), 20)[2020][-1] == pytest.approx((p.iloc[i + 20] / p.iloc[i] - 1) * 100)


def test_gaps_are_left_out():
    p = series()
    p = p[(p.index < "2020-06-01") | (p.index > "2020-09-01")]        # suspended over the summer
    got = TD.past_paths(p, date(2026, 8, 1), 20)
    assert 2020 not in got and 2021 in got


def test_crypto_months_have_more_sessions():
    idx = pd.date_range("2016-01-01", "2026-12-24")
    assert TD.horizons(pd.Series(1.0, index=idx)) == [30, 91, 182] and TD.horizons(series()) == [21, 63, 126]


def test_board_reads_as_closed_on_a_holiday():
    q = {"^GSPC": {"price": 7000.0, "change_pct": 0.5, "as_of": pd.Timestamp("2026-12-24")},
         "^IXIC": {"price": 25000.0, "change_pct": 0.5, "as_of": pd.Timestamp("2026-12-28")}}
    rows = {r["symbol"]: r for r in TD.board(q, CLOCK, ["TSCO.L"], {"TSCO.L": "Tesco"})["board"]}
    assert rows["^GSPC"]["live"] is False and rows["^IXIC"]["live"] is True
    assert rows["GC=F"]["price"] is None                              # no quote: shown as missing, not as zero


def test_api(monkeypatch):
    monkeypatch.setattr(W, "_cache", {})
    monkeypatch.setattr(TD, "fetch_prices", lambda t, y: pd.DataFrame({x: series() for x in t if x != "NOPE"}))
    monkeypatch.setattr(W.H, "live_quotes", lambda t: {})
    monkeypatch.setattr(W.P, "my_tickers", lambda: ["AAPL"])
    c = W.app.test_client()
    s = c.get("/api/season?symbol=^GSPC").get_json()
    assert len(s["paths"]) == len(s["years"]) and all(len(v) == 127 for v in s["paths"])
    assert s["base_up_pct"] == [100] * 3 and len(s["months"]) == 12 and len(s["recent"]["dates"]) == 8 * 126 + 1      # 4 years back, 6 months ahead
    o = c.get("/api/outlooks").get_json()
    assert o["AAPL"]["up"] == o["AAPL"]["years"] > 0 and len(o["^GSPC"]["spark"]) == 30
    assert c.get("/api/season?symbol=NOPE").status_code == 404 and c.get("/api/season?symbol=<x>").status_code == 400
    assert len(c.get("/api/sectors").get_json()["rows"]) == 11
    d = c.get("/api/today").get_json()
    assert len(d["board"]) == len(TD.BOARD) and d["mine"][0]["name"] == "Apple"


def test_a_new_stock_gets_its_prices_without_years(monkeypatch):
    monkeypatch.setattr(TD, "fetch_prices", lambda t, y: pd.DataFrame({t[0]: series("2026-06-01")}))
    r = TD.season("NEW", date(2026, 12, 27))
    assert r["years"] == [] and r["base_up_pct"] == [] and len(r["recent"]["values"]) > 100


def test_saved_answers_are_instant_and_refresh_behind_the_scenes(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_SAVED", tmp_path)
    monkeypatch.setattr(W.P, "my_tickers", lambda: [])
    price = {"now": 1.0}
    monkeypatch.setattr(W.H, "live_quotes", lambda t: {"^GSPC": {"price": price["now"], "change_pct": 0.1, "as_of": None}})
    c = W.app.test_client()

    def ask(**kw):
        W._cache.clear()
        r = c.get("/api/today?fast=1", **kw)
        return r.get_json()["board"][0]["price"], r.headers.get("X-Stale")
    assert ask()[0] == 1.0                                    # nothing saved yet: worked out, then saved
    price["now"] = 2.0
    assert ask() == (1.0, "0")                                # fresh enough: the saved one
    for f in tmp_path.glob("*.json"):
        os.utime(f, (0, 0))
    assert ask() == (1.0, "1")                                # old: still instant, and marked
    for t in [t for t in threading.enumerate() if t.name == "refresh"]:
        t.join(5)
    assert ask() == (2.0, "0")                                # the refresh has landed
    W._cache.clear()
    assert c.get("/api/today").get_json()["board"][0]["price"] == 2.0 and "X-Stale" not in c.get("/api/today").headers


def test_a_failed_answer_is_not_saved(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_SAVED", tmp_path)
    monkeypatch.setattr(W, "_cache", {})
    monkeypatch.setattr(TD, "fetch_prices", lambda t, y: pd.DataFrame())
    assert W.app.test_client().get("/api/season?symbol=ZZZZ&fast=1").status_code == 404 and not list(tmp_path.iterdir())


def test_refresh_replaces_the_saved_answer_and_your_list_has_its_own(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_SAVED", tmp_path)
    mine, n = ["AAPL"], {"calls": 0}

    @W._fast(900, lambda: sorted(mine))
    def view():
        n["calls"] += 1
        return W.jsonify({"n": n["calls"]})

    def ask(query):
        with W.app.test_request_context(f"/x?{query}"):
            return view().get_json()["n"]
    assert [ask("a=1&fast=1"), ask("a=1&fast=1")] == [1, 1]
    assert ask("a=1&refresh=1") == 2 and ask("a=1&fast=1") == 2      # a forced download is what the next visit sees
    mine.append("TSLA")
    assert ask("a=1&fast=1") == 3                                    # a changed list never shows the old ranking


def test_every_stock_of_yours_is_listed_and_a_new_one_shows_at_once(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_SAVED", tmp_path)
    monkeypatch.setattr(W, "_cache", {})
    mine = [f"T{n}" for n in range(17)]
    monkeypatch.setattr(W.P, "my_tickers", lambda: list(mine))
    monkeypatch.setattr(W.H, "live_quotes", lambda t: {})
    ask = lambda: [q["symbol"] for q in W.app.test_client().get("/api/today?fast=1").get_json()["mine"]]
    assert ask() == mine
    mine.append("NEW")
    assert ask() == mine          # not the saved answer for the old list


def test_answers_saved_by_other_code_are_not_used(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_SAVED", tmp_path)
    monkeypatch.setattr(W.P, "my_tickers", lambda: [])
    price = {"now": 1.0}
    monkeypatch.setattr(W.H, "live_quotes", lambda t: {"^GSPC": {"price": price["now"], "change_pct": 0.1, "as_of": None}})

    def ask():
        W._cache.clear()
        return W.app.test_client().get("/api/today?fast=1").get_json()["board"][0]["price"]
    monkeypatch.setattr(W, "_VERSION", "old")
    assert ask() == 1.0
    price["now"] = 2.0
    assert ask() == 1.0
    monkeypatch.setattr(W, "_VERSION", "new")
    assert ask() == 2.0
    W._cache.clear()


def test_one_day_chart_runs_from_the_open_to_the_close(monkeypatch):
    from seasonality.market import news as N
    zone, day = "America/New_York", lambda t: pd.Timestamp(f"2026-12-24 {t}", tz="America/New_York")
    bars = pd.DataFrame({"Close": [8.0, 10.0, 11.0]}, index=[day("09:30") - pd.Timedelta(days=1), day("09:30"), day("09:35")])

    class Ticker:
        history_metadata = {"tradingPeriods": pd.DataFrame({"end": [day("13:00")], "start": [day("09:30")]}), "previousClose": 9.0, "regularMarketPrice": 11.5,
                            "regularMarketTime": int(day("09:37").timestamp()), "exchangeTimezoneName": zone}

        def __init__(self, symbol): ...

        def history(self, period, **kw):
            return bars if period == "5d" else bars.iloc[:0]        # before the open there are no bars for the day

    monkeypatch.setattr(N.yf, "Ticker", Ticker)
    monkeypatch.setattr(N, "_cached", lambda key, ttl, compute: compute())
    d = N.chart("NVDA", "1d")
    assert (d["open"], d["close"]) == (day("09:30").isoformat(), day("13:00").isoformat())      # an early close
    assert len(d["points"]) == 2 and (d["price"], d["previous"], d["at"]) == (11.5, 8.0, day("09:37").isoformat())
    Ticker.history_metadata = {}
    d = N.chart("NVDA", "1d")
    assert (d["open"], d["close"], d["price"]) == (day("09:30").isoformat(), day("09:35").isoformat(), 11.0)
    assert "open" not in N.chart("NVDA", "1w")


def test_a_futures_day_and_week_come_from_the_month_when_yahoo_leaves_them_out(monkeypatch):
    from seasonality.market import news as N
    now = pd.Timestamp.now(tz="America/New_York").floor("5min")
    month = pd.Series(range(1, 2305), index=pd.date_range(end=now, periods=2304, freq="5min"), dtype=float)      # 8 days

    class Ticker:
        history_metadata = {"previousClose": 2000.0, "regularMarketPrice": 2304.0, "regularMarketTime": now.timestamp()}

        def __init__(self, symbol): pass

        def history(self, period, **kw):
            return pd.DataFrame({"Close": month if period == "1mo" else month[:0]})
    monkeypatch.setattr(N.yf, "Ticker", Ticker)
    monkeypatch.setattr(N, "_cached", lambda key, ttl, compute: compute())
    d = N.chart("GC=F", "1d")
    assert {p[0][:10] for p in d["points"]} == {now.date().isoformat()} and d["points"][-1][1] == 2304
    assert d["previous"] == 2000          # today's session: Yahoo's own previous close
    assert len({p[0][:10] for p in N.chart("GC=F", "3d")["points"]}) == 3
    assert len({p[0][:10] for p in N.chart("GC=F", "1w")["points"]}) == 5
