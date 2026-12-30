"""Offline tests on synthetic prices (no network)."""
import numpy as np
import pandas as pd
import pytest

from seasonality.analysis import seasonal as A
from seasonality.analysis import forecast as F
from seasonality.market import universe as U


@pytest.fixture
def prices():
    idx = pd.bdate_range("2021-01-04", "2025-12-31")
    rng = np.random.default_rng(0)
    r = rng.normal(0.0004, 0.01, len(idx))
    r[idx.month == 11] += 0.006   # every November is strong
    r[idx.month == 9] -= 0.006    # every September is weak
    return pd.Series(100 * np.exp(np.cumsum(r)), idx)


def test_month_stats_finds_planted_seasonality(prices):
    stats = A.month_stats(A.monthly_returns(prices))
    best, worst = A.best_and_worst_months(stats, 1)
    assert best == ["Nov"] and worst == ["Sep"]
    assert stats.loc["Nov", "view"] == "Bullish"


def test_grid_matches_monthly_returns(prices):
    m = A.monthly_returns(prices)
    grid = A.seasonality_grid(m)
    assert grid.loc[2023, "Mar"] == pytest.approx(m[m.index == "2023-03-31"].iloc[0])


def test_yearly_view_compounds_to_total(prices):
    y = A.yearly_view(prices)
    full = y.loc[[i for i in y.index if "partial" not in i], "return"]
    first_full_base = prices[prices.index.year == 2021].iloc[-1]
    assert np.prod(1 + full / 100) == pytest.approx(prices.iloc[-1] / first_full_base)


def test_outlook_ignores_future_data(prices):
    asof = pd.Timestamp("2024-06-03")
    a = F.outlook(prices, asof=asof)
    b = F.outlook(prices[prices.index <= asof])
    assert [o.expected_pct for o in a] == [o.expected_pct for o in b]
    assert all(o.low_price < o.target_price < o.high_price for o in a)


def test_seasonal_view_sees_november(prices):
    o = F.outlook(prices, asof=pd.Timestamp("2025-10-31"), horizons=(20,))[0]
    assert o.components["seasonal"]["expected_pct"] > 0


def test_backtest_shape(prices):
    bt = F.backtest(prices, step=40)
    assert set(bt.horizon) == {"10 days", "20 days", "30 days"}
    assert bt.direction_hit_rate.between(0, 100).all()


def test_confirm_ticker_accepts(monkeypatch):
    monkeypatch.setattr(U, "lookup", lambda t: U.Company("AAPL", "Apple Inc.", "Technology"))
    assert U.confirm_ticker("aapl", ask=lambda _: "y").ticker == "AAPL"


def test_confirm_ticker_rejects_then_picks(monkeypatch):
    monkeypatch.setattr(U, "lookup", lambda t: U.Company(t.upper(), t.upper()) if t == "GOOGL" else
                        U.Company("GOOG", "Alphabet C"))
    monkeypatch.setattr(U, "search", lambda q, limit=8: [U.Company("GOOG", "Alphabet C"), U.Company("GOOGL", "Alphabet A")])
    answers = iter(["n", "1"])
    assert U.confirm_ticker("goog", ask=lambda _: next(answers)).ticker == "GOOGL"


def test_related_includes_mag7_and_group():
    peers = U.related_tickers("BX", "Financial Services")
    assert set(U.MAG7) <= set(peers) and "KKR" in peers and "BX" not in peers


# ---------------------------------------------------------------- Trading 212 + picks
from seasonality.strategies import picks as P  # noqa: E402
from seasonality.broker import trading212 as T  # noqa: E402


def test_symbol_map_us_and_london():
    ins = [{"ticker": "AAPL_US_EQ", "shortName": "AAPL", "type": "STOCK"},
           {"ticker": "BRK_B_US_EQ", "shortName": "BRK.B", "type": "STOCK"},
           {"ticker": "VODl_EQ", "shortName": "VOD", "type": "STOCK"},
           {"ticker": "SPY_US_EQ", "shortName": "SPY", "type": "ETF"},
           {"ticker": "XYZ_US_EQ", "shortName": "XYZ", "type": "WARRANT"}]
    m = T.build_symbol_map(ins)
    assert set(m) == {"AAPL", "BRK-B", "SPY", "VOD.L"} and m["BRK-B"]["ticker"] == "BRK_B_US_EQ"
    assert T.position_symbol({"instrument": {"ticker": "BRK_B_US_EQ"}}) == "BRK-B"


def test_shares_for_rounds_down():
    assert T.shares_for(1000, 333.33) == 3.0
    assert T.shares_for(100, 7) == 14.28
    assert T.shares_for(0, 10) == 0


class _Res:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.ok, self.content, self.text = status < 400, b"x" if body is not None else b"", str(body)

    def json(self):
        return self._body


class _Session:
    def __init__(self, responses):
        self.responses, self.calls, self.headers, self.auth = list(responses), [], {}, None

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.responses.pop(0)


def test_client_only_talks_to_demo_with_basic_auth():
    s = _Session([_Res(200, {"id": 1, "ticker": "AAPL_US_EQ"})])
    c = T.Trading212("key", "secret", session=s)
    c.market_order("AAPL_US_EQ", 1.5)
    method, url, kw = s.calls[0]
    assert method == "POST" and url == "https://demo.trading212.com/api/v0/equity/orders/market"
    assert kw["json"] == {"ticker": "AAPL_US_EQ", "quantity": 1.5} and s.auth == ("key", "secret")
    assert "live" not in T.DEMO_URL


def test_client_errors_are_readable():
    s = _Session([_Res(429, {}, {}), _Res(401, {})])
    c = T.Trading212("key", "secret", session=s)
    with pytest.raises(T.T212Error, match="rate limit"):
        c.summary()
    with pytest.raises(T.T212Error, match="Real money"):
        c.positions()
    with pytest.raises(T.T212Error, match="non-zero"):
        c.market_order("AAPL_US_EQ", 0)


def test_score_ticker_ranks_planted_strength(prices):
    # Scored as of late October, November's planted strength should show in the seasonal checks.
    row = P.score_ticker(prices[prices.index <= "2025-10-31"], pd.DataFrame(), None)
    assert row["tone"] in ("good", "mixed", "bad") and len(row["checks"]) == 4
    assert "Nov" in row["best_months"]


def test_check_ticker_scores_one_searched_stock(monkeypatch, prices):
    from seasonality.analysis import pipeline
    from seasonality.web import app as web

    ctx = pipeline.MarketContext(pd.DataFrame({"SHOP": prices, "SPY": prices * 1.01}), pd.DataFrame(),
                                 pd.DataFrame(), pd.DataFrame())
    monkeypatch.setattr(P, "load_context", lambda tickers, years: ctx)
    monkeypatch.setattr(P, "_t212_state", lambda: ({"configured": True, "error": None}, {"SHOP": {"ticker": "SHOP_US_EQ"}}, {}))
    row = P.check_ticker("shop", name="Shopify")
    assert row["ticker"] == "SHOP" and row["name"] == "Shopify" and row["custom"] and row["tradable"]
    assert row["t212_ticker"] == "SHOP_US_EQ" and len(row["checks"]) == 4
    with pytest.raises(ValueError):
        P.check_ticker("NOPE")

    monkeypatch.setattr(U, "lookup", lambda t: None)
    c = web.app.test_client()
    assert c.get("/api/picks/check").status_code == 400
    assert c.get("/api/picks/check?ticker=ZZZZ").status_code == 404
    r = c.get("/api/picks/check?ticker=SHOP&refresh=1")
    assert r.status_code == 404  # not in the built-in universe and lookup says unknown
    monkeypatch.setattr(U, "lookup", lambda t: U.Company(t, "Shopify Inc."))
    r = c.get("/api/picks/check?ticker=SHOP&refresh=1").get_json()
    assert r["name"] == "Shopify Inc." and r["tone"] in ("good", "mixed", "bad") and r["fetched_at"]


def test_saved_list_is_shared_and_merged_into_cached_picks(monkeypatch, tmp_path, prices):
    from seasonality.web import app as web

    monkeypatch.setattr(P, "MY_PICKS", tmp_path / "my_picks.json")
    monkeypatch.setattr(P, "CACHE_DIR", tmp_path)
    shop = {"ticker": "SHOP", "name": "Shopify", "custom": True, "score": 3, "tone": "good", "expected_20d": 4.0,
            "prob_up_20d": 70, "tradable": True, "t212": {}}
    base = [{"ticker": "AAPL", "custom": False, "score": 1, "expected_20d": 1.0, "prob_up_20d": 55}]
    monkeypatch.setattr(U, "lookup", lambda t: U.Company(t, t) if t == "ASML" else None)
    monkeypatch.setattr(web, "stock_picks", lambda y, extra: pytest.fail("should reuse the cached ranking"))
    web._cache.clear()
    web._cache[web._picks_key(5)] = (__import__("time").time(), P.PicksResult(base, {}, {"configured": False}))
    web._cache[("pick-check", "SHOP", 5)] = (__import__("time").time(), shop)  # searched first, so the add reuses its score
    c = web.app.test_client()

    assert c.post("/api/picks/mine", data={"ticker": "SHOP"}).status_code == 415
    assert c.post("/api/picks/mine", json={"ticker": "shop"}).get_json()["tickers"] == ["SHOP"]
    assert P.my_tickers() == ["SHOP"]
    d = c.get("/api/picks").get_json()
    assert [p["ticker"] for p in d["picks"]] == ["SHOP", "AAPL"] and d["picks"][0]["mine"] and d["mine"] == ["SHOP"]

    assert c.delete("/api/picks/mine/SHOP").get_json()["tickers"] == []
    assert [p["ticker"] for p in c.get("/api/picks").get_json()["picks"]] == ["AAPL"]
    assert c.post("/api/picks/mine", json={"ticker": "ZZZZ"}).status_code == 404  # typo: not saved
    assert c.post("/api/picks/mine", json={"ticker": "ASML"}).status_code == 200    # never searched: saved, scored later
    assert P.my_tickers() == ["ASML"]
    P.add_my_ticker("NVDA")
    P.add_my_ticker("AMD")
    assert c.put("/api/picks/mine", json={"tickers": ["amd", "EVIL", "ASML"]}).get_json()["tickers"] == ["AMD", "ASML", "NVDA"]      # order only
    assert c.put("/api/picks/mine", json={"tickers": "AMD"}).status_code == 400 and P.my_tickers() == ["AMD", "ASML", "NVDA"]
    P._save_my(["ASML"])
    monkeypatch.setattr(P, "MAX_MY_PICKS", 1)
    assert c.post("/api/picks/mine", json={"ticker": "SHOP"}).status_code == 422
    web._cache.clear()


def test_web_order_maps_symbol_to_t212(monkeypatch, tmp_path):
    from seasonality.broker import risk as R
    from seasonality.web import app as web

    placed = []
    monkeypatch.setattr(R, "ORDER_LOG", tmp_path / "log.json")
    monkeypatch.setattr(R, "LIMITS_FILE", tmp_path / "limits.json")
    monkeypatch.setattr(R, "last_price", lambda s: 200.0)

    class Fake:
        def symbol_map(self):
            return {"AAPL": {"ticker": "AAPL_US_EQ"}}

        def summary(self):
            return {"currency": "USD", "totalValue": 10000, "cash": {"availableToTrade": 10000}}

        def positions(self):
            return []

        def orders(self):
            return []

        def instruments(self):
            return [{"ticker": "AAPL_US_EQ", "currencyCode": "USD"}]

        def market_order(self, ticker, qty):
            placed.append((ticker, qty))
            return {"id": 7, "ticker": ticker}

    monkeypatch.setattr(T, "client", lambda: Fake())
    c = web.app.test_client()
    assert c.post("/api/t212/order", data={"ticker": "AAPL", "quantity": 1}).status_code == 415
    assert c.post("/api/t212/order", json={"ticker": "ZZZZ", "quantity": 1}).status_code == 404
    r = c.post("/api/t212/order", json={"ticker": "aapl", "quantity": 2.5})
    assert r.status_code == 200 and r.get_json()["environment"] == "demo" and placed == [("AAPL_US_EQ", 2.5)]


# ---------------------------------------------------------------- ask Claude
from seasonality.web import ask as Q  # noqa: E402


def test_clean_history_keeps_alternating_text_turns():
    h = [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "q1"}, {"role": "user", "content": "dup"},
         {"role": "assistant", "content": "a1"}, {"role": "system", "content": "x"}, {"role": "assistant", "content": " "},
         {"role": "user", "content": "pending"}, "junk"]
    assert Q.clean_history(h) == [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    assert Q.clean_history("nope") == []


def test_fred_failure_uses_cache_without_retrying(monkeypatch, tmp_path):
    from seasonality.market import macro as M

    (tmp_path / "fred_CPIAUCSL.csv").write_text("DATE,CPIAUCSL\n2025-01-01,300\n2025-02-01,301\n")
    (tmp_path / "fred_UNRATE.csv").write_text("DATE,UNRATE\n2025-01-01,4.1\n")
    monkeypatch.setattr(M, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(M, "_fred_down_until", 0.0)
    calls = []

    def down(url, timeout):
        calls.append(url)
        raise OSError("403")
    monkeypatch.setattr(M.requests, "get", down)
    assert list(M._fred_series("CPIAUCSL")) == [300, 301]
    assert list(M._fred_series("UNRATE")) == [4.1]  # straight from the cache, FRED not asked again
    assert len(calls) == 1


def test_a_full_list_fits_in_one_request_for_prices_and_news():
    from seasonality.market import news as N
    from seasonality.newsdesk import runner as ND
    assert P.MAX_MY_PICKS < N.MAX_SYMBOLS and P.MAX_MY_PICKS < ND.MAX_WATCHED
