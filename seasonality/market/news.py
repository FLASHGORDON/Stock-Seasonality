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

import pandas as pd
import yfinance as yf

from seasonality.market import currency as CCY
from seasonality.market import uknews as UK
from seasonality.market import universe as U

log = logging.getLogger(__name__)

NEWS_TTL = 10 * 60
INFO_TTL = 30 * 60
SPARK_TTL = 10 * 60
MAX_SYMBOLS = 60
LATEST = 10         # stories Yahoo gives per symbol unless asked for more: a couple of hours of Nvidia, days of most others
BROKER_LIMIT = 40   # broker actions shown in a feed, on top of the headlines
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


def ticker_news(symbol: str, count: int = LATEST) -> list[dict]:
    """Yahoo's newest stories for the symbol, up to `count` (it stops at about 200). For a London stock, also those in the UK press that name it (uknews.py)."""
    def compute():
        try:
            raw = yf.Ticker(symbol).get_news(count=count) or []
        except Exception as e:
            log.warning("News for %s failed: %s", symbol, e)
            raw = []
        items = [i for i in (parse_item(r, symbol) for r in raw) if i]
        if U.is_uk(symbol):
            name = None if symbol in U.UK else company_info(symbol)["name"]
            seen = {i["title"].lower() for i in items}      # Yahoo carries some UK papers too
            items += [i for i in UK.for_symbol(symbol, name) if i["title"].lower() not in seen]
        return items
    return _cached(("news", symbol, count), NEWS_TTL, compute)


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


def news_for(symbols: list[str], limit: int = 40, brokers: bool = False, newsletters: bool = False) -> list[dict]:
    """Headlines for the symbols, newest first. With brokers, the last two weeks' broker actions (upgrades, downgrades,
    target changes) are mixed in as items of type "broker" (see brokers.py). With newsletters, investors' own recent
    posts (Michael Burry's Cassandra Unchained) as items of type "newsletter" (see newsletters.py)."""
    symbols = list(dict.fromkeys(s for s in symbols if valid_symbol(s)))[:MAX_SYMBOLS]
    if not symbols:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(symbols))) as pool:
        feeds = dict(zip(symbols, pool.map(ticker_news, symbols)))
        posts = pool.submit(_newsletters, symbols) if newsletters else None
        if brokers:
            from seasonality.market import brokers as B
            actions = dict(zip(symbols, pool.map(B.feed_items, symbols)))
        posts = posts.result() if posts else []
    if not brokers and not posts:
        return merge(feeds, limit)
    # Broker actions and newsletter posts get their own allowance: a day of headlines for 30 stocks would otherwise
    # push out two weeks of them.
    rows = merge(feeds, limit) + (merge(actions, BROKER_LIMIT) if brokers else []) + posts
    return sorted(rows, key=lambda r: _when(r["published"]), reverse=True)


def _newsletters(symbols: list[str]) -> list[dict]:
    from seasonality.market import newsletters as NL
    return NL.feed_items(symbols)


def _when(iso: str | None) -> float:
    """Sort key that copes with both "...Z" and "+00:00" timestamps."""
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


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
    # balance sheet, cash flow and the analysts' forecast, for the background analyst (seasonality/analyst)
    "target_low": ("targetLowPrice",), "target_high": ("targetHighPrice",),
    "total_cash": ("totalCash",), "total_debt": ("totalDebt",), "debt_to_equity": ("debtToEquity",),
    "current_ratio": ("currentRatio",), "free_cashflow": ("freeCashflow",), "operating_cashflow": ("operatingCashflow",),
    "revenue_growth": ("revenueGrowth",), "earnings_growth": ("earningsGrowth",), "profit_margin": ("profitMargins",),
    "roe": ("returnOnEquity",), "earnings_ts": ("earningsTimestampStart", "earningsTimestamp"),
    "quote_type": ("quoteType",),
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


# Price chart ranges for the widget and the Today page: (Yahoo period, bar interval, trading days kept, cache seconds).
CHART_RANGES = {
    "1d": ("1d", "5m", 1, 30),
    "3d": ("5d", "15m", 3, 120),
    "1w": ("5d", "30m", None, 120),
    "1m": ("1mo", "60m", None, 300),
    "3m": ("3mo", "1d", None, 600),
    "6m": ("6mo", "1d", None, 600),
}


def _session(meta: dict, closes) -> dict:
    """For the 1-day chart: when that day's session opens and closes (early closes included), the close before it, and the latest price."""
    last, periods = closes.index[-1], meta.get("tradingPeriods")
    rows = [(r["start"], r["end"]) for _, r in periods.iterrows()] if hasattr(periods, "iterrows") else []
    start, end = next(((a, b) for a, b in reversed(rows) if a <= last <= b), (closes.index[0], last))
    price, at = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    at = pd.Timestamp(at, unit="s", tz="UTC").tz_convert(last.tz) if isinstance(at, (int, float)) else None
    if price is None or at is None or at < last:
        price, at = float(closes.iloc[-1]), last
    return {"open": start.isoformat(), "close": end.isoformat(), "previous": meta.get("previousClose"), "price": price, "at": min(at, end).isoformat(),
            "timezone": meta.get("exchangeTimezoneName")}


def chart(symbol: str, rng: str = "1m") -> dict:
    """Closes for the widget's chart: {"range", "interval", "intraday", "points": [[ISO time, close], ...]}.
    Intraday bars are regular-session only; the 3-day range keeps the last three trading days of a 5-day pull.
    The 1-day range is the latest session, and adds what _session says of it."""
    period, interval, days, ttl = CHART_RANGES[rng]

    def compute():
        try:
            ticker, before = yf.Ticker(symbol), None

            def bars(p: str):
                return ticker.history(period=p, interval=interval, auto_adjust=True, prepost=False)["Close"].dropna()
            closes = bars(period)
            # Nothing: a stock's session hasn't begun, so take the one before. For futures (gold, oil) Yahoo at times has no day or
            # week either, though its month holds those same bars.
            for longer in {"1d": ("5d", "1mo"), "5d": ("1mo",)}.get(period, ()):
                if closes.empty:
                    closes = bars(longer)
            if rng == "1d" and len(closes) and closes.index[-1].date() < pd.Timestamp.now(tz=closes.index.tz).date():
                earlier = closes[closes.index.date < closes.index[-1].date()]
                before = float(earlier.iloc[-1]) if len(earlier) else None      # Yahoo's previous close is now this session's own
        except Exception as e:
            log.warning("Chart %s %s failed: %s", symbol, rng, e)
            return {"symbol": symbol, "range": rng, "interval": interval, "intraday": not interval.endswith("d"), "points": [], "currency": CCY.of(symbol)}
        if (days or period == "5d") and len(closes):
            keep = sorted(set(closes.index.date))[-(days or 5):]
            closes = closes[[d in keep for d in closes.index.date]]
        intraday = not interval.endswith("d")
        pts = [[(t.isoformat() if intraday else t.date().isoformat()), round(float(v), 4)] for t, v in closes.items()]
        out = {"symbol": symbol, "range": rng, "interval": interval, "intraday": intraday, "points": pts, "currency": CCY.of(symbol)}
        if rng == "1d" and pts:
            out.update(_session(ticker.history_metadata or {}, closes))
            out["previous"] = before or out["previous"]
        return out
    return _cached(("chart", symbol, rng), ttl, compute)


def details(symbol: str, n_news: int = 4) -> dict:
    with ThreadPoolExecutor(max_workers=3) as pool:
        info, line, news = pool.submit(company_info, symbol), pool.submit(spark, symbol), pool.submit(ticker_news, symbol)
        return {"symbol": symbol, "info": info.result(), "spark": line.result(), "news": news.result()[:n_news]}
