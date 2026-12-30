"""The daily analysis of big investors (offline: Berkshire's real filings from the fixtures, and small made-up portfolios)."""
import json
from datetime import date, timedelta

import pytest

from seasonality.sec import edgar as SD
from seasonality.sec import edgar13f as E
from seasonality.sec import investors as I
from test_sec import FixtureFetcher

NOW = "2026-09-30"


def held(**stocks):
    """AAA=(shares, price) -> what _stocks() makes of a filing."""
    return {k: {"issuer": f"{k} Industries", "shares": float(n), "value": float(n * p), "classes": {f"{k}100": ["COM", float(n * p)]}} for k, (n, p) in stocks.items()}


def fund(name, since, now, before=None, period=NOW, recent=(), total=None):
    return {"cik": name, "name": name, "person": "", "since": since, "since_note": None, "period": period, "filed": period, "url": "", "now": now, "before": before or {},
            "total": total or sum(p["value"] for p in now.values()), "recent": list(recent)}


def test_investors_rank_by_money_and_years():
    big_old, big_new, small_old = fund("a", 1950, held(AAA=(100, 10))), fund("b", 2020, held(AAA=(90, 10))), fund("c", 1960, held(AAA=(1, 10)))
    got = {r["name"]: r["score"] for r in I.analyse([small_old, big_new, big_old])["investors"]}
    assert list(got.items()) == [("a", 100), ("c", 25), ("b", 25)] or list(got.items()) == [("a", 100), ("b", 25), ("c", 25)]
    assert I._places([5, 5, 1]) == [75, 75, 0] and I._places([3]) == [100]


def test_who_holds_a_stock_decides_its_place():
    leader = fund("a", 1950, held(AAA=(50, 10), CCC=(950, 10)))             # 5% in AAA
    novice = fund("b", 2020, held(BBB=(50, 10), DDD=(450, 10)))             # 10% in BBB, but a score of 0
    owned = I.analyse([leader, novice])["owned"]
    assert [r["name"].split()[0].upper() for r in owned][:2] == ["CCC", "AAA"] and owned[0]["strength"] == 100
    assert owned[1]["strength"] == 50                                       # 5% against the 10% a position counts up to


def test_what_was_bought():
    f = fund("a", 1950, held(AAA=(200, 10), BBB=(103, 10), CCC=(50, 10), EEE=(100, 10)), held(AAA=(100, 8), BBB=(100, 10), CCC=(100, 10), DDD=(10, 10)))
    got = I.changes(f, {})
    assert {k: c["kind"] for k, c in got.items()} == {"AAA": "added", "CCC": "trimmed", "DDD": "sold", "EEE": "new"}       # 3% more of BBB is no purchase
    assert got["AAA"]["value"] == 1000 and got["EEE"]["pct"] == pytest.approx(100 * 1000 / f["total"])
    assert I.changes(fund("a", 1950, held(AAA=(1, 1))), {}) == {}           # its first filing: nothing to compare


def test_a_split_or_a_new_cusip_is_no_purchase():
    split = [fund(n, 1950, held(AAA=(300 * k, 10)), held(AAA=(100 * k, 31))) for n, k in (("a", 1), ("b", 2))]
    assert I._splits(split) == {"AAA": 3} and I.analyse(split)["bought"] == []
    crash = fund("a", 1950, held(AAA=(300, 10)), held(AAA=(100, 12)))       # tripled at about the same price
    assert I._splits([crash]) == {} and I.changes(crash, {})["AAA"]["kind"] == "added"
    before, now = held(OLD=(100, 10)), held(NEW=(99, 10))
    before["OLD"]["issuer"], now["NEW"]["issuer"] = "EXXON MOBIL CORP", "ExxonMobil Holdings Corp"
    assert I.changes(fund("a", 1950, now, before), {}) == {}


def test_funds_options_and_its_own_company_are_left_out():
    row = lambda issuer, cusip, **k: {"issuer": issuer, "title": "COM", "cusip": cusip, "value": 10.0, "shares": 1.0, "share_type": "SH", "put_call": "", **k}
    rows = [row("APPLE INC", "037833100"), row("ISHARES TR", "464287200"), row("TESLA INC", "88160R101", put_call="PUT"), row("ICAHN ENTERPRISES LP", "451100101")]
    assert set(I._stocks(rows, ["451100"])) == {"037833"} and I._total(rows, ["451100"]) == 20


def test_values_in_thousands_are_put_right():
    row = lambda value, shares: {"value": value, "shares": shares, "share_type": "SH", "put_call": ""}
    assert E.in_thousands([row(23.0, 100), row(5.1, 100), row(300.0, 100)]) and not E.in_thousands([row(23000.0, 100), row(0.5, 100), row(5100.0, 100)])
    assert not E.in_thousands([row(1.0, 100)])                              # one penny stock says nothing


def test_the_name_sec_knows_is_used():
    index = E.TickerIndex([("0000000001", "DHR", "DANAHER CORP /DE/"), ("0000000002", "STX", "Seagate Technology Holdings plc")])
    a, b = held(AAA=(90, 10)), held(AAA=(10, 10))
    a["AAA"]["issuer"], b["AAA"]["issuer"] = "SEAGATE TECHNOLOGY HLDNGS PL", "SEAGATE TECHNOLOGY HOLDINGS PLC"
    assert I.analyse([fund("a", 1950, a), fund("b", 1960, b)], index)["owned"][0]["ticker"] == "STX"
    a["AAA"]["issuer"] = "DANAHER CORP DEL"
    assert I.analyse([fund("a", 1950, a)], index)["owned"][0]["ticker"] == "DHR"


def test_an_old_filing_is_not_counted():
    out = I.analyse([fund("a", 1950, held(AAA=(1, 10))), fund("late", 1950, held(AAA=(1, 10)), period="2026-06-30"), fund("gone", 1950, held(BBB=(1, 10)), period="2025-09-30")])
    assert out["counted"] == 2 and out["behind"] == 1 and [r["name"] for r in out["stale"]] == ["gone"] and len(out["owned"]) == 1


def test_a_purchase_since_the_quarter_counts():
    index = E.TickerIndex([("0000000001", "AAA", "AAA Industries"), ("0000000002", "ZZZ", "Zed Corp")])
    buys = [{"issuer": "0000000001", "shares": 10.0, "value": 100.0, "date": "2026-12-16"}, {"issuer": "0000000002", "shares": 1.0, "value": 50.0, "date": "2026-11-02"}]
    f = fund("a", 1950, held(AAA=(100, 10)), held(AAA=(100, 10)), recent=buys)
    got = {r["ticker"]: r for r in I.analyse([f], index)["bought"]}
    assert got["AAA"]["latest"] == "2026-12-16" and got["AAA"]["value"] == 100 and got["ZZZ"]["name"] == "Zed" and got["AAA"]["strength"] == 100


@pytest.fixture
def sec(tmp_path, monkeypatch):
    monkeypatch.setattr(SD, "SEC_CACHE", tmp_path / "sec")
    monkeypatch.setattr(SD, "fetcher", lambda: FixtureFetcher("copycat"))
    return FixtureFetcher("copycat")


BERKSHIRE = {"cik": "0001067983", "name": "Berkshire Hathaway Inc", "label": "Berkshire Hathaway", "since": 1965}


def test_berkshires_real_filing(sec):
    f = I.read(sec, BERKSHIRE)
    out = I.analyse([f], E.ticker_index(sec), E.load_overrides([E.CLASSES]))
    assert out["investors"][0]["name"] == "Berkshire Hathaway" and out["investors"][0]["total"] > 1e11
    assert out["owned"][0]["name"] and out["owned"][0]["ticker"] and all("." not in (r["ticker"] or "") for r in out["owned"])
    with pytest.raises(ValueError, match="at SEC"):
        I.read(sec, {**BERKSHIRE, "name": "Somebody Else LLC"})


def test_purchases_on_form_4(sec, monkeypatch):
    trade = lambda code, day: {"code": code, "date": day, "shares": 10.0, "price": 5.0}
    docs = {"a": {"issuer": "0000000009", "trades": [trade("P", "2026-12-01"), trade("S", "2026-12-01"), trade("P", "2026-09-01")]},
            "own": {"issuer": "0001067983", "trades": [trade("P", "2026-12-01")]}, "b": {"issuer": "0000000009", "trades": [trade("P", "2026-12-03")]}}
    from seasonality.filings import parse
    monkeypatch.setattr(sec, "get", lambda url, sec=True: url.rsplit("/", 1)[-1])
    monkeypatch.setattr(parse, "ownership", lambda name: docs[name])
    rec = {"form": ["4", "8-K", "4", "4", "4"], "filingDate": ["2026-12-04", "2026-12-03", "2026-12-03", "2026-12-02", "2026-09-29"],
           "accessionNumber": ["1-1-1"] * 5, "primaryDocument": ["xslF345X06/b", "x", "xslF345X06/own", "xslF345X06/a", "xslF345X06/a"]}
    assert I._bought_since(sec, {"filings": {"recent": rec}}, "0001067983", NOW) == [{"issuer": "0000000009", "shares": 20.0, "value": 100.0, "date": "2026-12-03"}]


# ---------------------------------------------------------------- once a day
def test_runs_once_a_day_and_keeps_the_last_analysis(sec, tmp_path, monkeypatch):
    monkeypatch.setattr(E, "load_filers", lambda: [BERKSHIRE, {"cik": "0000000005", "name": "Missing", "since": 2000}, {"cik": "0000000006", "name": "No year"}])
    r = I.Runner(tmp_path / "investors.json")
    assert r.due() and r.view()["analysis"] is None
    assert r.update()["failed"] == ["Missing"] and not r.due() and r.view()["reading"] is None
    again = I.Runner(tmp_path / "investors.json")
    assert not again.due() and again.view()["analysis"]["investors"][0]["score"] == 100
    again.data["day"] = (date.today() - timedelta(days=1)).isoformat()
    assert again.due()
    monkeypatch.setattr(E, "load_filers", lambda: [{"cik": f"000000000{n}", "name": "Missing", "since": 2000} for n in range(1, 6)])
    with pytest.raises(E.EdgarError, match="can't be read"):
        again.update()
    assert again.view()["analysis"]["investors"]                             # SEC down: yesterday's stays
    monkeypatch.setattr(SD, "fetcher", lambda: None)
    with pytest.raises(E.EdgarError, match="name and email"):
        again.update()


def test_with_nothing_to_show_it_starts_at_once(tmp_path, monkeypatch):
    waits = []

    class Stop(Exception):
        pass

    def wait(seconds):
        waits.append(seconds)
        raise Stop
    for saved in (None, {"version": I.VERSION - 1, "day": "2026-01-01"}, {"version": I.VERSION, "day": "2026-01-01"}):
        if saved:
            (tmp_path / "investors.json").write_text(json.dumps(saved))
        r = I.Runner(tmp_path / "investors.json")
        monkeypatch.setattr(r.wake, "wait", wait)
        with pytest.raises(Stop):
            r._loop()
    assert waits == [I.NOTHING_YET, I.NOTHING_YET, I.FIRST_RUN_DELAY]


def test_api(tmp_path, monkeypatch):
    from seasonality.web.app import app
    r = I.Runner(tmp_path / "investors.json")
    monkeypatch.setattr(I, "get", lambda: r)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert app.test_client().get("/api/investors/analysis").get_json() == {"analysis": None, "contact": False, "reading": None, "error": None}


def test_the_list_of_investors_is_complete():
    filers = E.load_filers()
    assert len({f["cik"] for f in filers}) == len(filers) and all(len(f["cik"]) == 10 and f["label"] and 1800 < f["since"] <= date.today().year for f in filers)
    json.dumps(filers)
