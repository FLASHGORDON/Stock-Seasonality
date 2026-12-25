"""What the agents see before deciding, and the quotes their orders fill at."""
from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

from seasonality.analysis import seasonal as A
from seasonality.market import news as N
from seasonality.market.prices import fetch_prices

log = logging.getLogger(__name__)

BENCHMARK = "SPY"
TOP_N = 20         # best stocks of each strategy its agents can buy
SEC_N = 10         # of those, how many get their SEC numbers read
MIN_DAYS = 253     # a year of prices: the least momentum needs
VOL_DAYS = 756     # three years, or as much as there is
NEWS_N = 25


US_STOCK = re.compile(r"[A-Z]{1,5}(-[A-Z])?")   # NVDA, BRK-B; not BTC-USD, GC=F or a foreign listing like VOD.L


def universe(held: set[str]) -> list[str]:
    """The pick candidates, your saved stocks and whatever the agents hold."""
    from seasonality.strategies import picks as P
    return [t for t in P.candidates(P.my_tickers(), sorted(held)) if US_STOCK.fullmatch(t) and t != BENCHMARK]


def metrics(ticker: str, name: str, p: pd.Series | None) -> dict | None:
    """What the strategies rank on, from a price series whose last value is the latest price. Percentages, except price."""
    p = p.dropna() if p is not None else None
    if p is None or len(p) < MIN_DAYS:
        return None
    state = A.current_state(p)
    return {"ticker": ticker, "name": name, "price": float(p.iloc[-1]),
            "mom_12_1": (p.iloc[-22] / p.iloc[-253] - 1) * 100,   # the past year, leaving out the last month
            "vol_3y": np.log(p).diff().iloc[-VOL_DAYS:].std() * math.sqrt(252) * 100,
            "ret_1m": state["ret_1m"], "ret_ytd": state["ret_ytd"], "off_3m_high": state["off_3m_high"],
            "rsi14": state["rsi14"], "vs_200d": (p.iloc[-1] / state["ma200"] - 1) * 100, "fundamentals": None}


def ranked(rows: list[dict], style: str, n: int = TOP_N) -> list[dict]:
    """The stocks a strategy buys, best first.

    momentum: the highest 12-1 month return, if positive (Jegadeesh and Titman 1993).
    lowvol: the less volatile half of the list, by 12-1 month return (the Conservative Formula of Blitz and van Vliet
    2018, without its third measure, net payout yield)."""
    if style == "lowvol":
        calm = sorted(rows, key=lambda r: r["vol_3y"])[:len(rows) // 2]
        return sorted(calm, key=lambda r: r["mom_12_1"], reverse=True)[:n]
    return sorted([r for r in rows if r["mom_12_1"] > 0], key=lambda r: r["mom_12_1"], reverse=True)[:n]


STYLES = ("momentum", "lowvol")


def names_for(tickers: list[str]) -> dict[str, str]:
    from seasonality.market import universe as U
    known = U.all_known()
    return {t: known.get(t, (None,))[0] or t for t in tickers}


def gather(held: set[str]) -> dict:
    """Measure the large caps, your saved stocks and everything the agents hold, then add SEC numbers and news."""
    from seasonality.sec import edgar as SD

    tickers = [*universe(held), BENCHMARK]
    prices, names = fetch_prices(tickers, 5), names_for(tickers)
    rows = [r for t in prices.columns if (r := metrics(t, names[t], prices[t]))]
    market = next((r for r in rows if r["ticker"] == BENCHMARK), None)
    rows = [r for r in rows if r["ticker"] != BENCHMARK]
    if not rows:
        raise ValueError("Couldn't get prices from Yahoo Finance")
    close = {r["ticker"]: r for s in STYLES for r in ranked(rows, s, SEC_N)} | {r["ticker"]: r for r in rows if r["ticker"] in held}

    def fund(r: dict) -> None:
        try:
            r["fundamentals"] = SD.fundamentals(r["ticker"])
        except Exception as e:  # the filings are extra evidence; decide without them
            log.warning("Agents: SEC data for %s failed: %s", r["ticker"], e)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(fund, close.values()))
    try:
        news = N.news_for(list(close), NEWS_N)
    except Exception as e:
        log.warning("Agents: news failed: %s", e)
        news = []
    return {"rows": rows, "by": {r["ticker"]: r for r in rows}, "market": market, "news": news}


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def parse_quotes(raw: pd.DataFrame | None, tickers: list[str]) -> dict[str, dict]:
    """yfinance's unadjusted daily bars -> {ticker: {price, date, splits, dividends}}. Tickers without a price are left out."""
    out = {}
    if raw is None or raw.empty:
        return out
    for t in tickers:
        def col(name: str) -> pd.Series:
            return raw[(name, t)].dropna() if (name, t) in raw.columns else pd.Series(dtype=float)
        close = col("Close")
        if close.empty or not _finite(float(close.iloc[-1])) or close.iloc[-1] <= 0:
            continue

        def events(name: str) -> list[tuple[str, float]]:
            s = col(name)
            return [(d.date().isoformat(), float(v)) for d, v in s[s > 0].items()]
        out[t] = {"price": float(close.iloc[-1]), "date": close.index[-1].date().isoformat(),
                  "splits": events("Stock Splits"), "dividends": events("Dividends")}
    return out


def quotes(tickers: list[str], since: str) -> dict[str, dict]:
    """Latest price of each ticker with its bar's date, and every split and dividend from `since` on.
    Not adjusted for dividends: the agents get those in cash."""
    tickers = sorted(set(tickers))
    if not tickers:
        return {}
    start = min(date.fromisoformat(since), date.today()) - timedelta(days=7)
    raw = yf.download(tickers, start=start.isoformat(), auto_adjust=False, actions=True, progress=False, threads=True)
    return parse_quotes(raw, tickers)
