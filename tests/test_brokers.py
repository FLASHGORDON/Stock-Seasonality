"""Broker actions and the broker view, from synthetic Yahoo-shaped data. Offline."""
from datetime import datetime, timezone

import pandas as pd

from seasonality.market import brokers as B
from seasonality.market import news as N
from seasonality.web import app as web

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def frame(rows):
    df = pd.DataFrame(rows, columns=["GradeDate", "Firm", "ToGrade", "FromGrade", "Action", "priceTargetAction",
                                     "currentPriceTarget", "priorPriceTarget"])
    return df.set_index(pd.to_datetime(df.pop("GradeDate")))


ACTIONS = frame([
    ("2026-12-17 15:27", "Wells Fargo", "Overweight", "Overweight", "main", "Lowers", 200.0, 250.0),
    ("2026-12-14 13:04", "B of A Securities", "Buy", "Buy", "main", "Lowers", 180.0, 280.0),
    ("2026-12-11 15:07", "StoneX", "Buy", "Buy", "main", "Lowers", 200.0, 270.0),
    ("2026-12-09 15:32", "Canaccord Genuity", "Buy", "", "init", "Announces", 180.0, 0.0),
    ("2026-11-20 10:00", "Melius", "Hold", "Buy", "down", "Lowers", 150.0, 240.0),
    ("2026-06-01 10:00", "Old Firm", "Buy", "Hold", "up", "Raises", 300.0, 200.0),   # outside 90 days
])


def test_titles_and_tones():
    a = B.parse_actions(ACTIONS, "NVDA", 90, NOW)
    assert [x["firm"] for x in a] == ["Wells Fargo", "B of A Securities", "StoneX", "Canaccord Genuity", "Melius"]
    assert a[0]["title"] == "Wells Fargo cuts target to $200 from $250 (-20%), keeps Overweight"
    assert a[0]["kind"] == "target_down" and a[0]["tone"] == "bad" and a[0]["url"] is None and a[0]["type"] == "broker"
    assert a[3]["title"] == "Canaccord Genuity starts coverage at Buy, target $180" and a[3]["tone"] == "good"
    assert a[4]["title"].startswith("Melius downgrades to Hold from Buy, cuts target to $150") and a[4]["kind"] == "downgrade"
    assert len(B.parse_actions(ACTIONS, "NVDA", 7, NOW)) == 2  # the feed only shows the last few days


def test_takeaways_notice_cuts_without_downgrades_and_consensus_drift():
    acts = B.parse_actions(ACTIONS.iloc[:4], "NVDA", 90, NOW)  # cuts and an initiation, no downgrade
    cons = B._consensus(pd.DataFrame([
        {"period": "0m", "strongBuy": 11, "buy": 40, "hold": 12, "sell": 2, "strongSell": 0},
        {"period": "-3m", "strongBuy": 10, "buy": 49, "hold": 2, "sell": 1, "strongSell": 0}]))
    lines, mood = B.takeaways(acts, cons, {"current": 141.44, "mean": 231.2, "median": 230.0, "low": 135.0, "high": 350.0},
                              [], [], NOW)
    text = " | ".join(x["text"] for x in lines)
    assert "0 raised, 3 cut" in text and "nobody is downgrading" in text
    assert "51 of 65 analysts (78%), down from 95% three months ago; 2 say sell." in text
    assert "63% above the price" in text
    assert mood == "cooling"


def test_estimates_and_surprises():
    trend = pd.DataFrame({"current": [9.65], "7daysAgo": [9.6], "30daysAgo": [9.35], "60daysAgo": [9.3], "90daysAgo": [9.3]},
                         index=["0y"])
    rev = pd.DataFrame({"upLast30days": [43], "downLast30days": [1]}, index=["0y"])
    est = B._estimates(trend, rev)
    assert est[0]["label"] == "this year" and round(est[0]["change_30d_pct"], 1) == 3.2 and est[0]["up_30d"] == 43
    hist = pd.DataFrame({"epsActual": [1.62, 1.87], "epsEstimate": [1.54, 1.77], "surprisePercent": [0.053, 0.055]},
                        index=pd.to_datetime(["2026-07-31", "2026-10-31"]))
    sur = B._surprises(hist)
    lines, mood = B.takeaways([], [], {}, est, sur, NOW)
    assert any("up 3.2% in 30 days (43 raised, 1 cut)" in x["text"] for x in lines)
    assert any("Beat the EPS estimate in 2 of the last 2 quarters" in x["text"] for x in lines)


def test_no_coverage_for_currencies_and_futures(monkeypatch):
    monkeypatch.setattr(B, "_raw_actions", lambda s: (_ for _ in ()).throw(AssertionError("no lookup expected")))
    assert B.feed_items("GBPINR=X") == [] and B.feed_items("GC=F") == []
    assert B.view("GC=F")["status"] == "not_covered"


def test_news_feed_mixes_in_broker_actions(monkeypatch):
    monkeypatch.setattr(N, "ticker_news", lambda s: [{"id": "n1", "title": "Headline", "summary": "", "publisher": "P",
                                                       "url": "https://e.com/1", "published": "2026-12-15T10:00:00Z",
                                                       "symbols": [s]}])
    monkeypatch.setattr(B, "feed_items", lambda s: B.parse_actions(ACTIONS, s, 14, NOW))
    plain = N.news_for(["NVDA"], 40)
    assert [i["id"] for i in plain] == ["n1"]
    mixed = N.news_for(["NVDA"], 40, brokers=True)
    assert [i.get("type", "news") for i in mixed] == ["broker", "news", "broker", "broker", "broker"]  # newest first: 12-17, 12-15, 12-14, 12-11, 12-09
    r = web.app.test_client().get("/api/news?symbols=NVDA&brokers=1")
    assert r.status_code == 200 and r.get_json()["items"][0]["firm"] == "Wells Fargo"
    assert web.app.test_client().get("/api/brokers/GC=F").get_json()["status"] == "not_covered"


def test_an_empty_lookup_is_retried_and_never_replaces_real_ratings(monkeypatch):
    good, answers, clock = pd.DataFrame({"Firm": ["Alpha"]}), [], {"now": 1000.0}
    monkeypatch.setattr(B, "_last", {})
    monkeypatch.setattr(B.time, "time", lambda: clock["now"])
    monkeypatch.setattr(B.yf, "Ticker", lambda s: type("T", (), {"upgrades_downgrades": answers.pop(0)})())
    answers += [pd.DataFrame(), good, None]
    assert B._raw_actions("NVDA") is None and B._raw_actions("NVDA") is None and len(answers) == 2      # waits a minute
    clock["now"] += B.RETRY + 1
    assert B._raw_actions("NVDA") is good
    clock["now"] += B.TTL + 1
    assert B._raw_actions("NVDA") is good and not answers              # Yahoo gave nothing: the last ones stay
