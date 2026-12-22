"""Investors' own newsletters in the news feed, read from their public RSS feeds.

Starts with Michael Burry's Substack, Cassandra Unchained: since he closed Scion in late 2025 and stopped filing 13Fs,
it's where he says what he's buying, selling and shorting. The feed gives each post's title, subtitle, date and link;
paid posts stay paid (the widget's "read" shows only the free opening Substack itself serves).

To add another newsletter, add a line to FEEDS.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

import requests

log = logging.getLogger(__name__)

# id, newsletter, author, short label (the filter chip and tag), RSS feed
FEEDS = [
    ("burry", "Cassandra Unchained", "Michael Burry", "Burry", "https://michaeljburry.substack.com/feed"),
]
TTL = 30 * 60
DAYS = 30          # posts older than this drop out of the feed
LIMIT = 12         # posts per newsletter in the news feed
HEADERS = {"User-Agent": "stock-seasonality news reader (RSS)"}

_cache: dict[str, tuple[float, list[dict]]] = {}
_lock = threading.Lock()
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"   # the post's free opening, as the feed carries it
_TAG = re.compile(r"<[^>]+>")
_CASHTAG = re.compile(r"\$([A-Z]{1,5}(?:\.[A-Z])?)\b")
_PAREN = re.compile(r"\((?:NYSE|NASDAQ|Nasdaq|NYSEAMERICAN|OTC|HKEX|HK)?:?\s*([A-Z]{1,5}(?:\.[A-Z])?)\)")


def _text(s: str | None) -> str:
    return " ".join(unescape(_TAG.sub(" ", s or "")).split())


def tickers_in(text: str, known: set[str] = frozenset()) -> list[str]:
    """Tickers a post names: $NVDA, (NVDA) or (NASDAQ: NVDA), plus any of the known symbols written as a word."""
    found = _CASHTAG.findall(text) + _PAREN.findall(text)
    found += [s for s in known if len(s) >= 3 and re.search(rf"(?<![\w$]){re.escape(s)}(?![\w])", text)]
    return list(dict.fromkeys(found))


def parse_feed(xml: str | bytes, feed_id: str, name: str, author: str, label: str) -> list[dict]:
    """RSS 2.0 -> news items: {id, type: "newsletter", title, summary, publisher, url, published, symbols, ...}."""
    root = ET.fromstring(xml)
    out = []
    for it in root.iter("item"):
        title, url = _text(it.findtext("title")), (it.findtext("link") or "").strip()
        if not title or not url.startswith(("https://", "http://")):
            continue
        try:
            published = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            published = None
        out.append({"id": (it.findtext("guid") or url).strip(), "type": "newsletter", "feed": feed_id, "label": label,
                    "title": title, "summary": _text(it.findtext("description"))[:400],
                    "publisher": f"{name} · {author}", "url": url, "published": published, "symbols": [],
                    "_body": _text(it.findtext(CONTENT))[:20000]})   # only for finding tickers; not sent out
    return out


def posts(feed_id: str) -> list[dict]:
    """One newsletter's recent posts (cached). Never raises: a feed that can't be read gives no posts."""
    with _lock:
        hit = _cache.get(feed_id)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    feed = next(f for f in FEEDS if f[0] == feed_id)
    try:
        r = requests.get(feed[4], headers=HEADERS, timeout=10)
        r.raise_for_status()
        items = parse_feed(r.content, *feed[:4])
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("Newsletter %s unavailable: %s", feed_id, e)
        items = hit[1] if hit else []           # keep showing the last good copy
    with _lock:
        _cache[feed_id] = (time.time(), items)
    return items


def _listed() -> set[str] | None:
    """US-listed tickers (the SEC's list, cached a week on disk), so an acronym such as "(ASP)" isn't tagged as a stock.
    None (tag everything) when the SEC contact isn't set up or the list can't be read."""
    from seasonality.sec import edgar as SD
    try:
        f = SD.fetcher()
        return set(SD._ciks(f)) if f else None
    except Exception as e:   # the feed must never fail because of this
        log.warning("SEC ticker list unavailable: %s", e)
        return None


def feed_items(symbols: list[str] = (), days: int = DAYS, limit: int = LIMIT) -> list[dict]:
    """Every newsletter's recent posts, each tagged with the tickers it names (the requested ones first)."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    known = set(symbols)
    with ThreadPoolExecutor(max(1, len(FEEDS))) as pool:
        per_feed = list(pool.map(posts, [f[0] for f in FEEDS]))
    listed = _listed() if any(per_feed) else None
    out = []
    for items in per_feed:
        recent = [i for i in items if i["published"] and datetime.fromisoformat(i["published"]) >= since][:limit]
        for i in recent:
            tags = [t for t in tickers_in(f"{i['title']} {i['summary']} {i.get('_body', '')}", known)
                    if t in known or listed is None or t.replace(".", "-") in listed][:8]
            row = {k: v for k, v in i.items() if k != "_body"}
            out.append({**row, "symbols": sorted(tags, key=lambda s: s not in known)})
    return out


def latest(limit: int = 8) -> list[dict]:
    """The newest posts across every newsletter, for the dashboard's News page."""
    rows = feed_items(limit=limit)
    return sorted(rows, key=lambda r: r["published"] or "", reverse=True)[:limit]
