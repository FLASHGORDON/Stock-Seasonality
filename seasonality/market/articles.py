"""Read a news article from its link and return its opening text, so a headline can be expanded in place.

One plain GET per article, with ordinary browser headers, cached for a few hours. Pages that need JavaScript,
a login or a subscription, or that refuse automated requests, are not worked around: those come back as
"unavailable" and the page keeps the headline, summary and link.

The text comes from, in order: the article's schema.org JSON-LD (articleBody), the <article> element's paragraphs,
or the largest block of paragraphs on the page. It's cut at a sentence end between MIN_WORDS and MAX_WORDS.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

import requests
from lxml import html as LH

log = logging.getLogger(__name__)

MIN_WORDS, MAX_WORDS = 300, 400
TOO_SHORT = 60                 # fewer words than this = teaser or paywall, not the article
MAX_BYTES = 3 * 1024 * 1024
TIMEOUT = (4, 8)               # connect, read seconds
MAX_REDIRECTS = 5
TTL = 6 * 3600
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
DROP = ("script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form", "figure",
        "figcaption", "iframe", "button")
BOILER = re.compile(r"(subscribe|sign up|newsletter|advertisement|cookie|all rights reserved|read more|click here"
                    r"|follow us|related articles?|recommended|may earn commission|affiliate links?)", re.I)

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()
_session = requests.Session()


class ArticleError(ValueError):
    pass


def _public(host: str) -> None:
    """Refuse hosts that resolve to this machine or a private network, so the server can't be pointed inward."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ArticleError(f"Can't find {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ArticleError("Only public web pages can be read")


def _get(url: str) -> requests.Response:
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ArticleError("Only http(s) links can be read")
        _public(parts.hostname)
        r = _session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False, stream=True)
        if r.is_redirect and r.headers.get("location"):
            url = urljoin(url, r.headers["location"])
            r.close()
            continue
        return r
    raise ArticleError("Too many redirects")


def _read(r: requests.Response) -> bytes:
    if r.status_code in (401, 402, 403, 429, 451):
        raise ArticleError(f"The site didn't allow it (HTTP {r.status_code})")
    r.raise_for_status()
    if "html" not in r.headers.get("content-type", "html"):
        raise ArticleError("Not a web page")
    body = b""
    for chunk in r.iter_content(64 * 1024):
        body += chunk
        if len(body) > MAX_BYTES:
            break
    r.close()
    return body


PARA = "\n\n"                  # between paragraphs in "text"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _from_json_ld(doc) -> tuple[str, str]:
    for node in doc.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            data = json.loads(node)
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                stack.extend(d.get("@graph", []) if isinstance(d.get("@graph"), list) else [])
                body = d.get("articleBody")
                if isinstance(body, str) and len(body.split()) >= TOO_SHORT:
                    lines = LH.fromstring(f"<div>{body}</div>").text_content().splitlines()
                    return PARA.join(filter(None, map(_clean, lines))), _clean(str(d.get("headline") or ""))
    return "", ""


def _paragraphs(nodes) -> list[str]:
    out = []
    for p in nodes:
        t = _clean(p.text_content())
        if len(t.split()) >= 8 and not (len(t) < 200 and BOILER.search(t)):
            out.append(t)
    return out


def _from_html(doc) -> str:
    for bad in doc.xpath("|".join(f"//{t}" for t in DROP)):
        bad.drop_tree()
    for article in doc.xpath("//article"):
        paras = _paragraphs(article.xpath(".//p"))
        if sum(len(p.split()) for p in paras) >= TOO_SHORT:
            return PARA.join(paras)
    # No usable <article>: take the element whose direct <p> children hold the most text.
    best, best_words = [], 0
    for parent in {p.getparent() for p in doc.xpath("//p") if p.getparent() is not None}:
        paras = _paragraphs(parent.xpath("./p"))
        words = sum(len(p.split()) for p in paras)
        if words > best_words:
            best, best_words = paras, words
    return PARA.join(best)


def trim(text: str, lo: int = MIN_WORDS, hi: int = MAX_WORDS) -> tuple[str, bool]:
    """At most `hi` words, ending at a sentence end at or after `lo` words when there is one."""
    words = list(re.finditer(r"\S+", text))
    if len(words) <= hi:
        return text, False
    cut = text[:words[hi - 1].end()]
    ends = [m.end() for m in re.finditer(r"[.!?][\"')\]]?(?=\s|$)", cut)]
    good = [e for e in ends if len(cut[:e].split()) >= lo]
    return (cut[:good[-1]] if good else cut + "…"), True


def article(url: str) -> dict:
    """{"status": "ok", "url", "title", "text", "words", "truncated"} or {"status": "unavailable", "url", "reason"}."""
    return _cut(_page(url), MIN_WORDS, MAX_WORDS)


def full(url: str, words: int) -> dict:
    """The same, with up to `words` words: for the news desk's reader, which needs more than the opening."""
    return _cut(_page(url), words * 3 // 4, words)


def _cut(page: dict, lo: int, hi: int) -> dict:
    if page["status"] != "ok":
        return page
    body, truncated = trim(page["text"], lo, hi)
    return {**page, "text": body, "words": len(body.split()), "truncated": truncated}


def _page(url: str) -> dict:
    """The whole readable text of a page, cached."""
    url = url.strip()
    with _lock:
        hit = _cache.get(url)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        r = _get(url)
        doc = LH.fromstring(_read(r))
        final = r.url
        text, title = _from_json_ld(doc)
        if not title:
            title = _clean((doc.xpath("//meta[@property='og:title']/@content") or doc.xpath("//title/text()") or [""])[0])
        if not text:
            text = _from_html(doc)
        if len(text.split()) < TOO_SHORT:
            raise ArticleError("Only a teaser is public (subscription or app required)")
        out = {"status": "ok", "url": final, "title": title, "text": text}
    except (ArticleError, requests.RequestException, ValueError) as e:
        reason = str(e) if isinstance(e, ArticleError) else "Couldn't load the page"
        log.info("article %s: %s", url, e)
        out = {"status": "unavailable", "url": url, "reason": reason}
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[url] = (time.time(), out)
    return out
