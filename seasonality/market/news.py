"""Headlines and quick company facts for the widget's detail panel and News tab (Yahoo Finance via yfinance).

Each symbol is fetched and cached on its own (news 10 min, facts 30 min, 1-month price line 10 min), and several
symbols are fetched in parallel. This module keeps its own cache so a slow news call never blocks the
analysis endpoints that share web.py's compute lock.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import yfinance as yf

log = logging.getLogger(__name__)

NEWS_TTL = 10 * 60
INFO_TTL = 30 * 60
SPARK_TTL = 10 * 60
MAX_SYMBOLS = 40
SYMBOL_RE = re.compile(r"^\^?[A-Z0-9][A-Z0-9.\-]{0,11}(=[XF])?$")  # stocks, ^VIX, GC=F, GBPINR=X, BTC-USD

_cache: dict[tuple, tuple[float, object]] = {}
_lock = threading.Lock()


def valid_symbol(s: str) -> bool:
    return bool(SYMBOL_RE.match(s or ""))


def _cached(key: tuple, ttl: float, compute):
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = compute()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


# ---------------------------------------------------------------- news
def parse_item(raw: dict, symbol: str) -> dict | None:
    """One yfinance news entry -> {id, title, summary, publisher, url, published, symbols}, or None if unusable."""
    c = raw.get("content") or raw
    title = (c.get("title") or "").strip()
    url = ((c.get("clickThroughUrl") or {}).get("url") or (c.get("canonicalUrl") or {}).get("url")
           or c.get("link") or "")
    if not title or not url.startswith(("https://", "http://")):
        return None
    published = c.get("pubDate") or c.get("displayTime")
    if not published and isinstance(c.get("providerPublishTime"), (int, float)):  # older yfinance format
        published = datetime.fromtimestamp(c["providerPublishTime"], timezone.utc).isoformat()
    tickers = [t.get("symbol") for t in ((c.get("finance") or {}).get("stockTickers") or []) if t.get("symbol")]
    return {
        "id": raw.get("id") or c.get("id") or url,
        "title": title,
        "summary": (c.get("summary") or c.get("description") or "").strip(),
        "publisher": (c.get("provider") or {}).get("displayName") or c.get("publisher") or "",
        "url": url,
        "published": published,
        "symbols": list(dict.fromkeys([symbol, *tickers])),
    }


def ticker_news(symbol: str) -> list[dict]:
    def compute():
        try:
            raw = yf.Ticker(symbol).news or []
        except Exception as e:
            log.warning("News for %s failed: %s", symbol, e)
            return []
        return [i for i in (parse_item(r, symbol) for r in raw) if i]
    return _cached(("news", symbol), NEWS_TTL, compute)


def merge(per_symbol: dict[str, list[dict]], limit: int) -> list[dict]:
    """Combine several symbols' feeds: one entry per story, tagged with every requested symbol it came up for."""
    wanted = list(per_symbol)
    by_id: dict[str, dict] = {}
    for sym, items in per_symbol.items():
        for it in items:
            row = by_id.setdefault(it["id"], {**it, "symbols": []})
            for s in [sym, *it["symbols"]]:
                if s in wanted and s not in row["symbols"]:
                    row["symbols"].append(s)
    rows = sorted(by_id.values(), key=lambda r: r["published"] or "", reverse=True)
    return rows[:limit]


def news_for(symbols: list[str], limit: int = 40) -> list[dict]:
    symbols = list(dict.fromkeys(s for s in symbols if valid_symbol(s)))[:MAX_SYMBOLS]
    if not symbols:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(symbols))) as pool:
        feeds = dict(zip(symbols, pool.map(ticker_news, symbols)))
    return merge(feeds, limit)


# ---------------------------------------------------------------- company facts
INFO_FIELDS = {
    "name": ("longName", "shortName"), "sector": ("sector",), "industry": ("industry",),
    "market_cap": ("marketCap",), "pe": ("trailingPE",), "forward_pe": ("forwardPE",),
    "low_52w": ("fiftyTwoWeekLow",), "high_52w": ("fiftyTwoWeekHigh",),
    "day_low": ("dayLow", "regularMarketDayLow"), "day_high": ("dayHigh", "regularMarketDayHigh"),
    "beta": ("beta",), "dividend_yield": ("dividendYield",), "rating": ("recommendationKey",),
    "target": ("targetMeanPrice",), "analysts": ("numberOfAnalystOpinions",),
    "short_float": ("shortPercentOfFloat",), "summary": ("longBusinessSummary",),
    "price": ("currentPrice", "regularMarketPrice"), "currency": ("currency",),
}


def pick_info(info: dict) -> dict:
    out = {k: next((info[f] for f in fields if info.get(f) not in (None, "")), None) for k, fields in INFO_FIELDS.items()}
    if isinstance(out["short_float"], (int, float)):
        out["short_float"] *= 100
    if isinstance(out["summary"], str) and len(out["summary"]) > 320:
        out["summary"] = out["summary"][:320].rsplit(" ", 1)[0] + "…"
    if isinstance(out["rating"], str):
        out["rating"] = out["rating"].replace("_", " ")
    return out


def company_info(symbol: str) -> dict:
    def compute():
        try:
            return pick_info(yf.Ticker(symbol).info or {})
        except Exception as e:
            log.warning("Info for %s failed: %s", symbol, e)
            return pick_info({})
    return _cached(("info", symbol), INFO_TTL, compute)


def spark(symbol: str) -> list[float]:
    """About a month of daily closes, for the detail panel's price line."""
    def compute():
        try:
            closes = yf.Ticker(symbol).history(period="1mo", interval="1d", auto_adjust=True)["Close"].dropna()
            return [round(float(v), 4) for v in closes]
        except Exception as e:
            log.warning("Price line for %s failed: %s", symbol, e)
            return []
    return _cached(("spark", symbol), SPARK_TTL, compute)


def details(symbol: str, n_news: int = 4) -> dict:
    with ThreadPoolExecutor(max_workers=3) as pool:
        info, line, news = pool.submit(company_info, symbol), pool.submit(spark, symbol), pool.submit(ticker_news, symbol)
        return {"symbol": symbol, "info": info.result(), "spark": line.result(), "news": news.result()[:n_news]}
