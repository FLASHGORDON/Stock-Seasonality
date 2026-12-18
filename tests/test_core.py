"""Offline tests on synthetic prices (no network)."""
import numpy as np
import pandas as pd
import pytest

from seasonality import analysis as A
from seasonality import forecast as F
from seasonality import universe as U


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
from seasonality import picks as P  # noqa: E402
from seasonality import trading212 as T  # noqa: E402


def test_symbol_map_us_only():
    ins = [{"ticker": "AAPL_US_EQ", "shortName": "AAPL", "type": "STOCK"},
           {"ticker": "BRK_B_US_EQ", "shortName": "BRK.B", "type": "STOCK"},
           {"ticker": "VODl_EQ", "shortName": "VOD", "type": "STOCK"},
           {"ticker": "SPY_US_EQ", "shortName": "SPY", "type": "ETF"},
           {"ticker": "XYZ_US_EQ", "shortName": "XYZ", "type": "WARRANT"}]
    m = T.build_symbol_map(ins)
    assert set(m) == {"AAPL", "BRK-B", "SPY"} and m["BRK-B"]["ticker"] == "BRK_B_US_EQ"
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


def test_web_order_maps_symbol_to_t212(monkeypatch):
    from seasonality import web

    placed = []

    class Fake:
        def symbol_map(self):
            return {"AAPL": {"ticker": "AAPL_US_EQ"}}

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
from seasonality import ask as Q  # noqa: E402


def test_clean_history_keeps_alternating_text_turns():
    h = [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "q1"}, {"role": "user", "content": "dup"},
         {"role": "assistant", "content": "a1"}, {"role": "system", "content": "x"}, {"role": "assistant", "content": " "},
         {"role": "user", "content": "pending"}, "junk"]
    assert Q.clean_history(h) == [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    assert Q.clean_history("nope") == []
