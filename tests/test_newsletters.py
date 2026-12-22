"""Investor newsletters (Burry's Cassandra Unchained) in the news feed: RSS parsing, ticker tags and the merge."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from seasonality.market import news as N
from seasonality.market import newsletters as NL


def rss(*items):
    body = "".join(f"<item><title><![CDATA[{t}]]></title><description><![CDATA[{d}]]></description><link>{u}</link>"
                   f"<guid>{u}</guid><pubDate>{p}</pubDate></item>" for t, d, u, p in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>X</title>{body}</channel></rss>'


def ago(days):
    return format_datetime(datetime.now(timezone.utc) - timedelta(days=days))


def test_parse_feed():
    rows = NL.parse_feed(rss(("The Trading Post", "Fannie Mae &amp; <b>$NVDA</b>", "https://x.substack.com/p/a", ago(1)),
                             ("no link", "", "javascript:x", ago(1))), "burry", "Cassandra Unchained", "Michael Burry", "Burry")
    assert len(rows) == 1
    r = rows[0]
    assert r["type"] == "newsletter" and r["feed"] == "burry" and r["label"] == "Burry"
    assert r["summary"] == "Fannie Mae & $NVDA" and r["publisher"] == "Cassandra Unchained · Michael Burry"
    assert r["published"].endswith("+00:00")


def test_tickers_from_the_post_body(monkeypatch):
    xml = rss(("The Trading Post", "Short story", "https://x/p/a", ago(1))).replace(
        "</item>", "<content:encoded xmlns:content='http://purl.org/rss/1.0/modules/content/'><![CDATA[<p>Crowdstrike (CRWD) and "
                   "Palo Alto Networks (PANW)</p>]]></content:encoded></item>")
    feed = NL.parse_feed(xml, "burry", "C", "M", "Burry")
    monkeypatch.setattr(NL, "posts", lambda fid: feed)
    monkeypatch.setattr(NL, "_listed", lambda: None)
    row = NL.feed_items(["PANW"])[0]
    assert row["symbols"] == ["PANW", "CRWD"] and "_body" not in row
    monkeypatch.setattr(NL, "_listed", lambda: {"PANW", "NVDA"})      # CRWD "not listed": dropped
    assert NL.feed_items(["PANW"])[0]["symbols"] == ["PANW"]


def test_tickers_in():
    text = "Shorting $NVDA, long JD.com (NASDAQ: JD) and Meituan (HK:3690)? Also PLTR and AI hype."
    assert NL.tickers_in(text, {"PLTR", "AI", "MSFT"}) == ["NVDA", "JD", "PLTR"]   # 2-letter words don't count


def test_feed_items_recent_and_tagged(monkeypatch):
    feed = NL.parse_feed(rss(("Why I own PLTR puts", "", "https://x/p/new", ago(2)),
                             ("Old post", "", "https://x/p/old", ago(60))), "burry", "C", "M", "Burry")
    monkeypatch.setattr(NL, "posts", lambda fid: feed)
    monkeypatch.setattr(NL, "_listed", lambda: None)
    rows = NL.feed_items(["PLTR"])
    assert [r["url"] for r in rows] == ["https://x/p/new"] and rows[0]["symbols"] == ["PLTR"]


def test_news_for_mixes_newsletters(monkeypatch):
    head = {"id": "h", "title": "Head", "summary": "", "publisher": "Y", "url": "https://y/h",
            "published": "2026-12-20T10:00:00Z", "symbols": ["NVDA"]}
    post = {"id": "p", "type": "newsletter", "feed": "burry", "label": "Burry", "title": "Post", "summary": "",
            "publisher": "C · M", "url": "https://x/p", "published": "2026-12-21T10:00:00+00:00", "symbols": []}
    monkeypatch.setattr(N, "ticker_news", lambda s: [head])
    monkeypatch.setattr(N, "_newsletters", lambda syms: [post])
    assert [r["id"] for r in N.news_for(["NVDA"], 10)] == ["h"]
    assert [r["id"] for r in N.news_for(["NVDA"], 10, newsletters=True)] == ["p", "h"]


def test_unreadable_feed_keeps_last_copy(monkeypatch):
    import requests
    NL._cache["burry"] = (0, [{"id": "kept"}])           # stale, so it refetches
    monkeypatch.setattr(NL.requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")))
    try:
        assert NL.posts("burry") == [{"id": "kept"}]
    finally:
        NL._cache.pop("burry", None)
