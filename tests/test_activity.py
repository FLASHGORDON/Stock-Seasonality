"""Offline tests for activity-based hot stocks (no network)."""
from seasonality import activity as AC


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
