"""Offline tests for activity-based hot stocks (no network)."""
from seasonality.market import activity as AC


def q(sym, price, chg, vol, avg, cap=50e9, kind="EQUITY", src="Most active"):
    return {"symbol": sym, "regularMarketPrice": price, "regularMarketChangePercent": chg, "regularMarketVolume": vol,
            "averageDailyVolume3Month": avg, "marketCap": cap, "quoteType": kind, "sources": [src], "displayName": sym}


def test_rank_filters_and_flags_hot():
    quotes = {s["symbol"]: s for s in [
        q("BUSY", 100, 6.0, 30e6, 10e6),          # 3x volume, +6%: hot
        q("QUIET", 100, 0.5, 10e6, 10e6),         # normal day
        q("DUMP", 50, -8.0, 20e6, 8e6),           # hot on the way down
        q("PENNY", 2, 30.0, 90e6, 5e6),           # under $5: dropped
        q("TINY", 20, 12.0, 9e6, 1e6, cap=5e8),   # under $2B: dropped
    ]}
    df = AC.rank(quotes)
    assert set(df.symbol) == {"BUSY", "QUIET", "DUMP"}
    hot = df[df.hot]
    assert set(hot.symbol) == {"BUSY", "DUMP"}
    assert df.iloc[0].symbol in {"BUSY", "DUMP"} and df.iloc[-1].symbol == "QUIET"
    assert df.set_index("symbol").loc["DUMP", "direction"] == "down"


def test_partial_session_scales_relative_volume():
    quotes = {"X": q("X", 100, 3.0, 5e6, 10e6)}
    assert AC.rank(quotes).iloc[0].rvol == 0.5
    assert AC.rank(quotes, session_frac=0.25).iloc[0].rvol == 2.0   # a quarter of the day in, already 2x pace


def test_hot_stocks_cross_references_hedge_and_t212(monkeypatch):
    monkeypatch.setattr(AC, "fetch_screeners", lambda: {"NVDA": q("NVDA", 140, 4.0, 400e6, 200e6),
                                                        "ZZZ": q("ZZZ", 40, 5.0, 30e6, 10e6)})
    wl = [{"underlying": "NVDA", "etf": "NVDL", "leverage": 2, "eligible": True, "heat": 80, "t212": {"ticker": "NVD2l_EQ"}}]
    rows = {r["symbol"]: r for r in AC.hot_stocks(None, wl, {"NVDA"})}
    assert rows["NVDA"]["hedge"]["etf"] == "NVDL" and rows["NVDA"]["hedge"]["t212"] == "NVD2l_EQ"
    assert rows["NVDA"]["t212"] is True and rows["ZZZ"]["t212"] is False and rows["ZZZ"]["hedge"] is None


def test_extended_hours_quote_only_when_newer_than_close():
    base = q("X", 100, 3.0, 30e6, 10e6)
    base["regularMarketTime"] = 1_000
    assert AC.extended(base) is None                                     # no pre/post data
    post = {**base, "postMarketPrice": 104.0, "postMarketChangePercent": 4.0, "postMarketTime": 2_000}
    x = AC.extended(post)
    assert x["session"] == "post" and x["price"] == 104.0 and x["change_pct"] == 4.0
    stale = {**base, "preMarketPrice": 99.0, "preMarketTime": 500}       # this morning's pre-market, before the close
    assert AC.extended(stale) is None
    both = {**post, "preMarketPrice": 103.0, "preMarketTime": 3_000}     # next morning: pre-market is the newest
    x = AC.extended(both)
    assert x["session"] == "pre" and round(x["change_pct"], 6) == 3.0   # % worked out vs the regular price when missing
    assert AC.rank({"X": post}).iloc[0].ext["session"] == "post"


def test_market_clock_extended_sessions():
    from datetime import datetime
    from seasonality.strategies import hedge as H
    at = lambda h, m, d=17: H.market_clock(datetime(2026, 12, d, h, m, tzinfo=H.ET))["ext_session"]  # Thu 17 Dec 2026
    assert at(5, 0) == "pre" and at(3, 59) is None and at(10, 0) is None
    assert at(16, 0) == "post" and at(19, 59) == "post" and at(20, 0) is None
    assert at(17, 0, d=19) is None                                       # Saturday
