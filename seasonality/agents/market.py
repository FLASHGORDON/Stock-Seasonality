"""What the agents see before deciding, and the quotes their orders fill at."""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from seasonality.market import news as N
from seasonality.predictor.tracker import valid_ticker   # US-listed stocks only

log = logging.getLogger(__name__)

BENCHMARK = "SPY"
STYLE_N = 15       # favorable stocks per style shown to the agents
SEC_N = 10         # of those, how many per style get their SEC numbers read
NEWS_N = 25


def _tone(row: dict, style: str) -> str:
    return row["tone"] if style == "strength" else row["dip"]["tone"]


def favorable(rows: list[dict], style: str, n: int = STYLE_N) -> list[dict]:
    """The stocks a pick style calls Favorable, best first (the same order as the Stock picks tab)."""
    from seasonality.strategies import picks as P
    key = P.sort_key if style == "strength" else P.dip_sort_key
    return sorted([r for r in rows if _tone(r, style) == "good"], key=key, reverse=True)[:n]


def gather(held: set[str]) -> dict:
    """Score the pick candidates, your saved stocks and everything the agents hold, then add SEC numbers and news."""
    from seasonality.sec import edgar as SD
    from seasonality.strategies import picks as P

    tickers = [t for t in P.candidates(P.my_tickers(), sorted(held)) if valid_ticker(t) and t != BENCHMARK]
    rows = P.score_list([*tickers, BENCHMARK])
    market = next((r for r in rows if r["ticker"] == BENCHMARK), None)
    rows = [r for r in rows if r["ticker"] != BENCHMARK]
    if not rows:
        raise ValueError("Couldn't get prices from Yahoo Finance")
    shown = {s: favorable(rows, s) for s in P.STYLES}
    close = {r["ticker"]: r for s in shown.values() for r in s[:SEC_N]} | {r["ticker"]: r for r in rows if r["ticker"] in held}

    def fund(r: dict) -> None:
        if r.get("fundamentals") is None:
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
