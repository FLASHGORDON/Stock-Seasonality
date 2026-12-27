"""London-listed stocks: pence, the FTSE 100 as the benchmark, the UK ranking, Trading 212 symbols and the UK press."""
import json

import numpy as np
import pandas as pd
import pytest

from seasonality.analysis import pipeline as PL
from seasonality.broker import trading212 as T
from seasonality.market import currency as CCY
from seasonality.market import news as N
from seasonality.market import uknews as UK
from seasonality.market import universe as U
from seasonality.newsdesk import answer as NA
from seasonality.sec import edgar as SD
from seasonality.strategies import picks as P
from seasonality.web import app as W

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
<item><title><![CDATA[Tesco raises profit forecast]]></title><description><![CDATA[<p><img src="x"/>The grocer had a strong Christmas.</p>]]></description>
<link>https://example.com/a?at_medium=RSS</link><pubDate>Sat, 26 Dec 2026 18:08:04 GMT</pubDate></item>
<item><title>What happens next for house prices</title><link>https://example.com/b</link><pubDate>Sat, 26 Dec 2026 06:30:00 +0000</pubDate></item>
<item><title>No date</title><link>https://example.com/c</link></item>
<item><title>Bad link Tesco</title><link>javascript:alert(1)</link><pubDate>Sat, 26 Dec 2026 06:30:00 +0000</pubDate></item>
</channel></rss>"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(N, "company_info", lambda s: {"name": "Greggs plc", "currency": {"CSPX.L": "USD"}.get(s)})


def test_currency_of_a_symbol():
    assert [CCY.of(t) for t in ("AAPL", "TSCO.L", "CSPX.L", "GRG.L", "^FTSE", "GBPINR=X", "GC=F")] == \
        ["USD", "GBp", "USD", "GBp", "", "INR", "USD"]


def test_prices_are_written_in_their_own_currency():
    assert [CCY.fmt(x, "GBp") for x in (3836.0, 537.0, 409.75, 94.64, 13916.0)] == ["3,836p", "537p", "409.8p", "94.64p", "13,916p"]
    assert CCY.fmt(12.5) == "$12.50" and CCY.fmt(12.5, "GBP") == "£12.50" and CCY.fmt(12.5, "INR") == "12.50 INR"
    assert CCY.fmt(10642.3, "") == "10,642.30" and CCY.fmt(float("nan"), "GBp") == "–"


def test_a_pound_budget_buys_the_right_number_of_pence_shares():
    assert T.shares_for(1000, CCY.major(500.0, "GBp")) == 200 and CCY.major(500.0, "USD") == 500


def test_uk_picks_are_sized_in_pounds(monkeypatch):
    placed = []
    monkeypatch.setattr(T, "client", lambda: object())
    from seasonality.broker import risk as R
    monkeypatch.setattr(R, "place", lambda c, t, qty, price, sym: placed.append((t, qty, price)) or ({"id": 1}, {}))
    row = {"ticker": "TSCO.L", "t212_ticker": "TSCOl_EQ", "currency": "GBp", "price": 500.0, "tone": "good", "held": None}
    P.buy_favorable(P.PicksResult([row], {}, {}), 1000)
    assert placed == [("TSCOl_EQ", 200.0, 500.0)]        # the order check gets pence, as Trading 212 quotes it


def test_london_symbols_on_trading_212():
    m = T.build_symbol_map([{"ticker": "TSCO_US_EQ", "shortName": "TSCO", "type": "STOCK"}, {"ticker": "TSCOl_EQ", "shortName": "TSCO", "type": "STOCK"},
                            {"ticker": "BTl_EQ", "shortName": "BT/A", "type": "STOCK"}, {"ticker": "SAPd_EQ", "shortName": "SAP", "type": "STOCK"}])
    assert {k: v["ticker"] for k, v in m.items()} == {"TSCO": "TSCO_US_EQ", "TSCO.L": "TSCOl_EQ", "BT-A.L": "BTl_EQ"}
    assert T.position_symbol({"instrument": {"ticker": "BTl_EQ"}}) == "BT-A.L"


def test_markets_keep_to_their_own_stocks():
    held, mine = ["AAPL", "3NVD.L"], ["SHOP", "GRG.L"]
    us, uk = P.candidates(mine, held), P.candidates(mine, ["MSFT", "TSCO.L"], "uk")
    assert "3NVD.L" not in us and {"SHOP", "GRG.L"} <= set(us) and "TSCO.L" not in us
    assert "GRG.L" in uk and all(U.is_uk(t) for t in uk) and set(U.UK) <= set(uk)


def test_uk_stocks_are_compared_with_the_ftse(monkeypatch):
    days = pd.bdate_range("2024-01-01", periods=300)
    seen = {}
    monkeypatch.setattr(PL, "fetch_prices", lambda t, y: seen.setdefault("t", t) and pd.DataFrame({x: np.linspace(100, 150 if x == "ISF.L" else 200, 300) for x in t}, index=days))
    monkeypatch.setattr(PL.M, "fetch_macro", lambda v: pd.DataFrame())
    monkeypatch.setattr(PL.M, "regimes", lambda m: pd.DataFrame())
    monkeypatch.setattr(PL.F, "daily_regimes", lambda r, i: pd.DataFrame())
    ctx = PL.load_context(["TSCO.L"], 5)
    assert "ISF.L" in seen["t"] and U.benchmark("TSCO.L")[1] == "FTSE 100" and U.benchmark("AAPL") == ("SPY", "S&P 500")
    assert not PL.bench_returns(ctx, "TSCO.L").equals(PL.bench_returns(ctx, "AAPL"))
    seen.clear()
    PL.load_context(["AAPL"], 5)
    assert "ISF.L" not in seen["t"]


def test_uk_peers_and_names():
    peers = U.related_tickers("TSCO.L", "Consumer Defensive")
    assert "SBRY.L" in peers and "TSCO.L" not in peers and all(U.is_uk(t) for t in peers)
    assert U.alias("Tesco") == "TSCO.L" and U.alias("FTSE 100") == "^FTSE"
    assert U.alias("BP") is None and U.alias("next") is None      # BP is also a New York ticker


@pytest.mark.parametrize("ticker, yes, no", [
    ("NXT.L", "Next shares jump after Christmas", "What happens next for house prices"),
    ("NXT.L", "Fashion chain Next raises forecast", "Next week in the markets"),
    ("LLOY.L", "Lloyds to close 95 branches", "Lloyds of London warns on claims"),
    ("SGE.L", "Sage Group beats forecasts", "Sage advice for savers"),
    ("PRU.L", "Prudential returns cash", "Prudential Regulation Authority fines bank"),
    ("BP.L", "BP cuts spending", "The BPA warns drivers"),
])
def test_headlines_match_the_company_not_the_word(ticker, yes, no):
    assert U.uk_pattern(ticker).search(yes) and not U.uk_pattern(ticker).search(no)


def test_other_london_stocks_are_matched_by_their_yahoo_name():
    assert U.uk_pattern("GRG.L", "Greggs plc").search("Greggs opens 100 shops")
    assert U.uk_pattern("X.L", "The Weir Group PLC").pattern == r"\bWeir\b"
    assert U.uk_pattern("X.L", "") is None and U.uk_pattern("AAPL", "Apple") is None


def test_feed_parsing():
    a, b = UK.parse(RSS, "BBC News")
    assert a["title"] == "Tesco raises profit forecast" and a["summary"] == "The grocer had a strong Christmas."
    assert a["id"] == "https://example.com/a" and a["published"] == "2026-12-26T18:08:04Z" and b["url"].endswith("/b")


def test_uk_press_joins_yahoo_for_london_stocks_only(monkeypatch):
    stories = UK.parse(RSS, "BBC News")
    monkeypatch.setattr(UK, "latest", lambda: stories)

    class Ticker:
        def __init__(self, s):
            pass

        def get_news(self, count):
            return []
    monkeypatch.setattr(N.yf, "Ticker", Ticker)
    monkeypatch.setattr(N, "_cache", {})
    assert [(i["title"], i["symbols"]) for i in N.ticker_news("TSCO.L")] == [("Tesco raises profit forecast", ["TSCO.L"])]
    assert N.ticker_news("TSCO") == [] and N.ticker_news("NXT.L") == []


def test_a_failing_feed_keeps_its_last_stories(monkeypatch):
    def down(*a, **k):
        raise UK.requests.ConnectionError("down")
    monkeypatch.setattr(UK, "_cache", {"u": (0, [{"title": "old"}])})
    monkeypatch.setattr(UK.requests, "get", down)
    assert UK._feed(("BBC News", "u")) == [{"title": "old"}] and UK._feed(("City AM", "v")) == []


def test_questions_find_uk_companies():
    known = {"NVDA": "NVIDIA", "TSCO": "Tractor Supply"}
    assert NA.find_symbols("why is tesco falling?", known) == ["TSCO.L"]
    assert NA.find_symbols("what happened to TSCO.L?", known) == ["TSCO.L"]
    assert NA.find_symbols("what did Barclays say about NVDA?", known) == ["NVDA"]
    assert NA.find_symbols("why did Barclays fall?", known) == ["BARC.L"]
    assert NA.find_symbols("why is shell up?", known) == ["SHEL.L"] and NA.find_symbols("is bp cutting jobs?", known) == ["BP.L"]
    assert NA.find_symbols("what happens next?", known) == []


def test_uk_companies_have_no_sec_filings_but_a_link_to_their_announcements():
    f = SD.fundamentals("BT-A.L")
    assert f["status"] == "not_company" and f["rns"].endswith("/BT.A")


def test_picks_api_takes_a_market(monkeypatch, tmp_path):
    mine = tmp_path / "my_picks.json"
    mine.write_text(json.dumps(["SHOP", "GRG.L"]))
    monkeypatch.setattr(P, "MY_PICKS", mine)
    monkeypatch.setattr(W, "_cache", {})
    asked = []
    monkeypatch.setattr(W, "stock_picks", lambda y, extra, market: asked.append((market, extra)) or P.PicksResult([], {}, {}))
    c = W.app.test_client()
    assert c.get("/api/picks?market=uk").get_json()["market"] == "uk" and c.get("/api/picks").get_json()["market"] == "us"
    assert asked == [("uk", ["GRG.L"]), ("us", ["GRG.L", "SHOP"])] and c.get("/api/picks?market=fr").status_code == 400
    before = W._cached_picks_keys()
    P.add_my_ticker("PLTR")
    W._update_cached_picks(before, lambda r, y: r)
    assert set(W._cached_picks_keys()) == {(5, "us"), (5, "uk")}      # both rankings survive a US stock being added


def test_stocks_new_on_screen_are_fetched_at_once(monkeypatch, tmp_path):
    from seasonality.newsdesk import runner as ND
    from seasonality.newsdesk.store import Store
    monkeypatch.setattr(ND.D, "digests", lambda s: [])
    monkeypatch.setattr(ND.llm, "status", lambda: {"ok": True, "model": "m", "note": None})
    d = ND.Desk(Store(tmp_path / "news.db"))
    d.asked, d.collected = {"NVDA"}, 123.0
    assert not d.feed(["NVDA"])["collecting"] and not d.wake.is_set()
    assert d.feed(["NVDA", "TSCO.L"])["collecting"] and d.wake.is_set()
    d.collected = 456.0
    assert not d.feed(["NVDA", "TSCO.L"])["collecting"]
