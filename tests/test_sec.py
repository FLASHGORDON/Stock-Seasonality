"""SEC data (sec_data.py) offline, on fixtures cut from real filings, plus the fundamentals check in Buy the dip."""
import json
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from seasonality.analysis import seasonal as A
from seasonality.sec import edgar as SD
from seasonality.sec import edgar13f as E
from seasonality.analysis.strategy import dip_checks, fundamentals_check

FIX = Path(__file__).parent / "fixtures" / "sec"
UA = "Test Person test@example.org"


class FixtureFetcher(SD.CachedFetcher):
    """Serves SEC URLs from the fixtures: copycat's are named the way edgar13f's offline mode expects;
    the analyst's company facts and submissions share a CIK file name, so map those by URL."""

    def __init__(self, folder: str):
        super().__init__(UA, offline=str(FIX / folder))
        self.folder = folder

    def local_path(self, url):
        if self.folder == "analyst":
            m = re.search(r"/(companyfacts|submissions)/(CIK\d+)\.json", url)
            if m:
                return str(FIX / "analyst" / f"{m[1]}-{m[2]}.json")
        return super().local_path(url)


@pytest.fixture
def sec(tmp_path, monkeypatch):
    monkeypatch.setattr(SD, "SEC_CACHE", tmp_path / "sec")
    monkeypatch.setenv("SEC_USER_AGENT", UA)

    def use(folder):
        monkeypatch.setattr(SD, "fetcher", lambda: FixtureFetcher(folder))
    return use


def test_no_contact_means_no_sec_calls(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert SD.contact() is None
    assert SD.fundamentals("AAPL")["status"] == "no_contact"
    monkeypatch.setenv("SEC_USER_AGENT", "Your Name you@example.com")  # the placeholder doesn't count
    assert SD.contact() is None


@pytest.mark.parametrize("sym", ["GBPINR=X", "GC=F", "^VIX", "SHEL.L"])
def test_currencies_commodities_and_foreign_listings_have_no_filings(sym):
    assert SD.fundamentals(sym)["status"] == "not_company"


def test_fundamentals_from_real_apple_filings(sec, monkeypatch):
    sec("analyst")
    class Day(date):
        @classmethod
        def today(cls):
            return cls(2026, 10, 13)  # the day the fixtures were cut, so the July 8-K is "recent"
    monkeypatch.setattr(SD, "date", Day)
    f = SD.fundamentals("AAPL")
    assert f["status"] == "ok" and f["cik"] == "0000320193"
    assert f["period_end"] == "2026-06-27"
    assert f["revenue_yoy"] == pytest.approx(16.4, abs=0.1)  # the trader-analyst reel: +16.4%
    assert f["eps"] == pytest.approx(2.02)
    assert f["red_flags"] == []
    assert any("2.02" in " ".join(x["items"]) for x in f["filings"])  # the July earnings 8-K


def test_cache_serves_second_read_without_sec(sec, tmp_path):
    sec("analyst")
    SD.fundamentals("AAPL")
    cached = list((tmp_path / "sec").rglob("*.gz"))
    assert cached  # written once...

    class Offline(SD.CachedFetcher):
        def get(self, url, sec=True):
            return super().get(url, sec)
    # ...and read back without touching the network fetcher underneath
    f = Offline(UA)
    f.offline = "/nonexistent"
    url = "https://www.sec.gov/files/company_tickers.json"
    assert json.loads(f.get(url))


def test_red_flag_8k_makes_dip_unfavorable():
    fund = {"status": "ok", "red_flags": [{"filed": "2026-11-03", "flag": "4.02 past financial statements no longer reliable",
                                          "url": "u"}]}
    score, detail, veto = fundamentals_check(fund)
    assert veto and score < 0 and "4.02" in detail
    stats = pd.DataFrame({"mean": 0.5, "win_rate": 50.0, "view": "Mixed"}, index=A.MONTHS)
    state = {"price": 100, "ma200": 90, "off_3m_high": -8, "rsi14": 28, "trend": "Uptrend"}
    assert dip_checks(state, stats, 3)[2] == "good"
    assert dip_checks(state, stats, 3, fund=fund)[2] == "bad"


@pytest.mark.parametrize("fund,tone", [
    ({"status": "ok", "red_flags": [], "revenue_yoy": 8.0, "eps_yoy": 12.0, "operating_margin": 30, "operating_margin_year_ago": 29}, "good"),
    ({"status": "ok", "red_flags": [], "revenue_yoy": -6.0, "eps_yoy": -20.0}, "mixed"),             # shrinking
    ({"status": "ok", "red_flags": [], "revenue_yoy": 2.0, "eps_yoy": 1.0, "operating_margin": 20,
      "operating_margin_year_ago": 28}, "mixed"),                                                       # margin collapse
    ({"status": "no_contact", "note": "add it"}, "good"),                                             # unknown: price decides
])
def test_fundamentals_gate(fund, tone):
    stats = pd.DataFrame({"mean": 0.5, "win_rate": 50.0, "view": "Mixed"}, index=A.MONTHS)
    state = {"price": 100, "ma200": 90, "off_3m_high": -8, "rsi14": 28, "trend": "Uptrend"}
    checks, _, got = dip_checks(state, stats, 3, fund=fund)
    assert got == tone and checks[-1]["label"] == "Fundamentals (SEC)"


def test_search_investors_finds_bundled_filers_without_sec(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    out = SD.search_investors("buffett")
    assert out["results"][0]["cik"] == "0001067983" and out["results"][0]["known"]
    assert out["note"] == SD.NO_CONTACT  # the full EDGAR search needs the contact


def test_investor_holdings_berkshire(sec):
    sec("copycat")
    h = SD.investor_holdings("1067983")
    assert h["meta"]["period"] == "2026-06-30" and h["meta"]["filed"] == "2026-08-14"
    top = [(p["ticker"], p["pct"]) for p in h["positions"][:5]]
    assert top == [("AAPL", 22.04), ("AXP", 17.14), ("GOOGL", 12.62), ("KO", 10.86), ("BAC", 9.2)]  # the reel
    assert "DHI" in {c["ticker"] for c in h["changes"]["NEW"]}          # new D.R. Horton
    assert h["meta"]["prior_period"] == "2026-03-31"


def test_investor_holdings_needs_contact(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(E.EdgarError):
        SD.investor_holdings("1067983")
