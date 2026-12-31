"""Offline tests for the Hedge tab (synthetic prices, no network)."""
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from seasonality.strategies import hedge as H


def make_px(n=300, seed=1, hot="NVDL"):
    """Synthetic OHLCV for a few ETFs plus QQQ/VIX. `hot` rallies on big volume over the last 3 days."""
    idx = pd.bdate_range("2025-01-01", periods=n)
    rng = np.random.default_rng(seed)
    etfs = ["NVDL", "TSLL", "TQQQ", "SOXL"]
    close = {}
    for e in etfs:
        r = rng.normal(0.0005, 0.03, n)
        if e == hot:
            r[-3:] = [0.02, 0.025, 0.03]
        close[e] = 50 * np.exp(np.cumsum(r))
    close["QQQ"] = 400 * np.exp(np.cumsum(np.full(n, 0.001)))   # steady uptrend: gate on
    close["^VIX"] = np.full(n, 15.0)
    c = pd.DataFrame(close, idx)
    vol = pd.DataFrame(5e6, idx, c.columns)
    vol.loc[idx[-3:], hot] = 2e7
    noise = pd.DataFrame(rng.uniform(0.005, 0.02, c.shape), idx, c.columns)
    return {"open": c.shift(1).fillna(c), "high": c * (1 + noise), "low": c * (1 - noise), "close": c, "volume": vol}


@pytest.mark.parametrize("bar,expected", [
    ((90, 95, 85, 92), (90, "gap below stop")),
    ((100, 104, 94, 101), (95, "stop")),
    ((112, 115, 108, 110), (112, "gap above target")),
    ((100, 111, 97, 105), (110, "target")),
    ((100, 104, 97, 102), (102, "close")),
])
def test_exit_price(bar, expected):
    assert H.exit_price(*bar, stop=95, target=110) == expected


def test_stop_wins_when_both_levels_touched():
    assert H.exit_price(100, 120, 80, 100, stop=95, target=110) == (95, "stop")


def test_hot_etf_is_chosen_and_gate_blocks():
    px = make_px()
    etfs = ["NVDL", "TSLL", "TQQQ", "SOXL"]
    feat = H.features(px, etfs)
    gate = H.market_gate(px)
    last = px["close"].index[-1]
    assert H.choose(feat, gate, last, 1) == ["NVDL"]
    off = gate.copy()
    off["risk_on"] = False
    assert H.choose(feat, off, last, 1) == []
    assert H.choose(feat, None, last, 1) == ["NVDL"]
    assert H.choose(feat, gate, last, 1, blocked={"NVDL": "earnings"}) != ["NVDL"]


def test_partial_day_volume_is_scaled():
    px = make_px()
    full = H.features(px, ["NVDL"])["rvol"].iloc[-1]["NVDL"]
    half = H.features(px, ["NVDL"], session_frac=0.5)["rvol"].iloc[-1]["NVDL"]
    assert half == pytest.approx(full * 2)


def test_backtest_uses_no_future_data():
    px = make_px(seed=3)
    etfs = ["NVDL", "TSLL", "TQQQ", "SOXL"]

    def run(p):
        f = H.features(p, etfs)
        return H.backtest(p, f, H.market_gate(p), {}, n=2, budget=1000, days=400)["trades"]

    a = run(px)
    cut = px["close"].index[-40]
    b = run({k: v.loc[:cut] for k, v in px.items()})
    a_before = a[a.exit_date <= cut].reset_index(drop=True)
    pd.testing.assert_frame_equal(a_before, b.reset_index(drop=True))


def test_backtest_summary_consistent():
    px = make_px(seed=5)
    f = H.features(px, ["NVDL", "TSLL", "TQQQ", "SOXL"])
    bt = H.backtest(px, f, H.market_gate(px), {}, n=2, budget=1000)
    s, tr = bt["summary"], bt["trades"]
    assert s["total_pnl"] == pytest.approx(tr.pnl.sum())
    assert s["trades"] == len(tr)
    assert tr.groupby("date").size().max() <= 2
    # each night's allocations add up to the budget
    assert (tr.groupby("date").apply(lambda g: (g.pnl / (g.ret_pct / 100)).sum(), include_groups=False)
            .dropna().round(6) == 1000).all()


def test_earnings_block_covers_report_day_and_next():
    e = {"NVDA": pd.DatetimeIndex(["2026-02-25"])}
    day, nxt = pd.Timestamp("2026-02-25"), pd.Timestamp("2026-02-26")
    assert "NVDL" in H.earnings_block(e, day, nxt)
    assert "NVDL" in H.earnings_block(e, pd.Timestamp("2026-02-24"), day)
    assert H.earnings_block(e, nxt, pd.Timestamp("2026-02-27")) == {}


def test_t212_matching_prefers_usd_same_leverage_and_skips_shorts():
    ins = [
        {"ticker": "NVDSl_EQ", "type": "ETF", "name": "Leverage Shares -1x NVIDIA", "currencyCode": "USD", "shortName": "NVDS"},
        {"ticker": "3NVDl_EQ", "type": "ETF", "name": "Leverage Shares 3x NVIDIA", "currencyCode": "GBX", "shortName": "3NVD"},
        {"ticker": "3LNVl_EQ", "type": "ETF", "name": "GraniteShares 3x Long NVIDIA", "currencyCode": "USD", "shortName": "3LNV"},
        {"ticker": "NVD2l_EQ", "type": "ETF", "name": "Leverage Shares 2x NVIDIA", "currencyCode": "USD", "shortName": "NVD2"},
        {"ticker": "NVDEl_EQ", "type": "ETF", "name": "Leverage Shares 2x NVIDIA", "currencyCode": "EUR", "shortName": "NVDE"},
        {"ticker": "3SMSm_EQ", "type": "ETF", "name": "Leverage Shares 3x Long MicroStrategy MSTR", "currencyCode": "EUR"},
        {"ticker": "MST3l_EQ", "type": "ETF", "name": "Leverage Shares 3x Long MicroStrategy MSTR", "currencyCode": "USD", "shortName": "MST3"},
        {"ticker": "QQQ5l_EQ", "type": "ETF", "name": "Leverage Shares 5x Long Nasdaq 100", "currencyCode": "USD", "shortName": "QQQ5"},
    ]
    m = H.t212_matches(ins)
    assert m["NVDL"]["ticker"] == "NVD2l_EQ" and m["NVDL"]["yahoo"] == "NVD2.L"
    assert m["MSTU"]["ticker"] == "MST3l_EQ" and m["MSTU"]["leverage"] == 3
    assert "TQQQ" not in m   # 5x is out of range


def test_market_clock_phases():
    et = H.ET
    assert H.market_clock(datetime(2026, 12, 18, 15, 45, tzinfo=et))["phase"] == "closing"
    o = H.market_clock(datetime(2026, 12, 18, 11, 0, tzinfo=et))
    assert o["phase"] == "open" and o["overlap"] and o["session_fraction"] == pytest.approx(90 / 390)
    assert H.market_clock(datetime(2026, 12, 19, 12, 0, tzinfo=et))["phase"] == "closed"   # Saturday
    assert H.market_clock(datetime(2026, 12, 18, 8, 0, tzinfo=et))["phase"] == "pre"


def test_journal_due_and_closed_positions(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "JOURNAL", tmp_path / "j.json")
    monkeypatch.setattr(H, "CACHE_DIR", tmp_path)
    H._save([
        {"id": "a", "t212_ticker": "NVD2l_EQ", "etf": "NVDL", "quantity": 5, "bought_on": "2000-01-03",
         "sold_on": None, "ref_price": 10, "stop_pct": 5, "target_pct": 8},
        {"id": "b", "t212_ticker": "TSL2l_EQ", "etf": "TSLL", "quantity": 2, "bought_on": "2000-01-03",
         "sold_on": None, "ref_price": 10, "stop_pct": 5, "target_pct": 8},
    ])
    pos = [{"instrument": {"ticker": "NVD2l_EQ"}, "quantity": 5, "currentPrice": 11, "averagePricePaid": 10}]
    rows = H.open_trades(pos)
    assert [r["t212_ticker"] for r in rows] == ["NVD2l_EQ"]
    assert rows[0]["due"] and rows[0]["status"] == "target hit"
    assert next(r for r in H.journal() if r["id"] == "b")["sold_on"]   # position gone -> closed


def test_execute_sells_due_then_buys_and_skips_already_bought(tmp_path, monkeypatch):
    from seasonality.broker import risk as R
    monkeypatch.setattr(R, "ORDER_LOG", tmp_path / "log.json")
    monkeypatch.setattr(R, "LIMITS_FILE", tmp_path / "limits.json")
    monkeypatch.setattr(H, "JOURNAL", tmp_path / "j.json")
    monkeypatch.setattr(H, "CACHE_DIR", tmp_path)
    today = H.market_clock()["today"]
    H._save([
        {"id": "old", "t212_ticker": "NVD2l_EQ", "etf": "NVDL", "quantity": 5, "bought_on": "2000-01-03",
         "sold_on": None, "ref_price": 10, "stop_pct": 5, "target_pct": 8},
        {"id": "new", "t212_ticker": "TSL2l_EQ", "etf": "TSLL", "quantity": 2, "bought_on": today,
         "sold_on": None, "ref_price": 10, "stop_pct": 5, "target_pct": 8},
    ])
    orders = []

    class FakeClient:
        def positions(self):
            return [{"instrument": {"ticker": t}, "quantity": q, "currentPrice": 10, "averagePricePaid": 10}
                    for t, q in (("NVD2l_EQ", 5), ("TSL2l_EQ", 2)) if not any(o[0] == t and o[1] < 0 for o in orders)]

        def instruments(self):
            return [{"ticker": t, "type": "ETF", "name": n, "currencyCode": "USD", "shortName": t[:4]}
                    for t, n in (("TSL2l_EQ", "Leverage Shares 2x Tesla"), ("3LPAl_EQ", "GraniteShares 3x Long Palantir"))]

        def market_order(self, ticker, qty):
            orders.append((ticker, qty))
            return {"id": len(orders)}

        def summary(self):
            return {"currency": "USD", "totalValue": 100000, "cash": {"availableToTrade": 90000}}

        def orders(self):
            return []

    monkeypatch.setattr(H.T, "client", lambda: FakeClient())
    pick = lambda etf, tk: {"etf": etf, "t212": {"ticker": tk, "quantity": 1.5, "price": 100.0,
                                                 "stop_pct": 6.0, "target_pct": 9.0}}
    r = H.HedgeResult(picks=[pick("PLTU", "3LPAl_EQ"), pick("TSLL", "TSL2l_EQ")], watchlist=[],
                      market={"risk_on": True}, clock={}, backtest={}, t212={}, settings={})
    out = H.execute(r)
    assert orders[0] == ("NVD2l_EQ", -5.0)                 # sell what's due first
    assert ("3LPAl_EQ", 1.5) in orders                     # then buy the new pick
    assert not any(t == "TSL2l_EQ" for t, _ in orders)     # already bought today: skipped
    assert [x["ticker"] for x in out["skipped"]] == ["TSL2l_EQ"]
    assert out["bought"][0]["error"] is None


def test_ticker_items_put_picks_first_and_use_live_quotes():
    wl = [{"etf": e, "underlying": u, "name": u, "leverage": 2, "heat": h, "eligible": h > 50, "price": 10.0, "ret1": 1.0}
          for e, u, h in (("AAA", "A", 90), ("BBB", "B", 80), ("CCC", "C", 70))]
    r = H.HedgeResult(picks=[{"etf": "CCC"}], watchlist=wl, market={"would_pick": []}, clock={}, backtest={},
                      t212={}, settings={})
    items = H.ticker_items(r, {"CCC": {"price": 11.0, "change_pct": 2.5}, "C": {"price": 100.0, "change_pct": 1.2}}, n=2)
    assert [i["etf"] for i in items] == ["CCC", "AAA"]
    assert items[0]["pick"] and items[0]["etf_price"] == 11.0 and items[0]["price"] == 100.0
    assert items[1]["etf_price"] == 10.0 and items[1]["price"] is None   # falls back to the plan's price


def test_futures_missing_from_yahoos_week_are_taken_from_its_month(monkeypatch):
    asked = []

    def fetch(tickers, period, min_rows):
        asked.append((tuple(tickers), period))
        have = [t for t in tickers if period == "1mo" or not t.endswith("=F")]
        return {"close": pd.DataFrame({t: [100.0, 102.0] for t in have}, index=pd.to_datetime(["2026-12-30", "2026-12-31"]))}
    monkeypatch.setattr(H, "fetch_ohlcv", fetch)
    q = H.live_quotes(["NVDA", "GC=F"])
    assert asked == [(("NVDA", "GC=F"), "5d"), (("GC=F",), "1mo")]
    assert round(q["GC=F"]["change_pct"], 6) == 2 and q["NVDA"]["price"] == 102
