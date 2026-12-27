"""UK business headlines from the publishers' own public RSS feeds, matched to London stocks by company name.

Yahoo's feed for a London share leans on US outlets. These add UK reporting. A story is filed under a stock when its
headline or summary names the company; the news desk then reads it like any other and decides whether it matters.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from email.utils import parsedate_to_datetime

import requests
from lxml import etree
from lxml import html as LH

from seasonality.market import articles as AR
from seasonality.market import universe as U

log = logging.getLogger(__name__)

FEEDS = [
    ("BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("City AM", "https://www.cityam.com/feed/"),
    ("This is Money", "https://www.thisismoney.co.uk/money/markets/index.rss"),
]
TTL = 10 * 60
RETRY = 2 * 60             # after a feed fails, what it last gave is used for this long
TIMEOUT = (4, 8)
MAX_BYTES = 3 * 1024 * 1024
_cache: dict[str, tuple[float, list[dict]]] = {}       # url -> (good until, items)
_lock = threading.Lock()


def _text(raw: str | None) -> str:
    if not raw or not raw.strip():
        return ""
    try:
        return " ".join(LH.fromstring(f"<div>{raw}</div>").text_content().split())
    except (etree.ParserError, ValueError):
        return ""


def parse(xml: bytes, publisher: str) -> list[dict]:
    """A feed's stories in the same shape as news.parse_item, without symbols."""
    root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    out = []
    for it in root.iter("item") if root is not None else []:
        title, url = _text(it.findtext("title")), (it.findtext("link") or "").strip()
        if not title or not url.startswith(("https://", "http://")):
            continue
        try:
            when = parsedate_to_datetime((it.findtext("pubDate") or "").strip())
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue        # undated stories can't be placed in the feed
        out.append({"id": url.split("?")[0], "title": title, "summary": _text(it.findtext("description"))[:600],
                    "publisher": publisher, "url": url,
                    "published": when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "symbols": []})
    return out


def _feed(source: tuple[str, str]) -> list[dict]:
    publisher, url = source
    with _lock:
        hit = _cache.get(url)
    if hit and time.time() < hit[0]:
        return hit[1]
    try:
        r = requests.get(url, headers=AR.HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        items, keep = parse(r.content[:MAX_BYTES], publisher), TTL
    except (requests.RequestException, etree.XMLSyntaxError) as e:
        log.warning("%s feed failed: %s", publisher, e)
        items, keep = hit[1] if hit else [], RETRY
    with _lock:
        _cache[url] = (time.time() + keep, items)
    return items


def latest() -> list[dict]:
    with _guard:            # many stocks ask at once: the first one downloads, the rest use its copy
        with ThreadPoolExecutor(len(FEEDS)) as pool:
            return [i for items in pool.map(_feed, FEEDS) for i in items]


_guard = threading.Lock()


def for_symbol(symbol: str, name: str | None = None) -> list[dict]:
    """Stories that name this London stock. `name` is needed for one that isn't on the app's own list."""
    named = U.uk_pattern(symbol, name)
    if named is None:
        return []
    return [{**i, "symbols": [symbol]} for i in latest() if named.search(f"{i['title']}. {i['summary']}")]
