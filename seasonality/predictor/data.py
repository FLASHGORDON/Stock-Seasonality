"""Yahoo Finance bars for the predictor: hourly (730 days, pre-market and after hours included) and minute bars for
one day. Columns are lower case and the index is New York time. A failed download is an empty frame."""
from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

COLS = ["open", "high", "low", "close", "volume"]
MAX_HOURLY_DAYS = 730   # Yahoo's limit for hourly bars
MAX_5M_DAYS = 59        # ... and for 5-minute bars (60, less a margin)
MAX_1M_DAYS = 7


def _frame(raw: pd.DataFrame | None) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="America/New_York"))
    df = raw.rename(columns=str.lower)[COLS].astype(float)
    idx = pd.DatetimeIndex(df.index)
    df.index = (idx.tz_localize("UTC") if idx.tz is None else idx).tz_convert("America/New_York")
    return df[~df.index.duplicated(keep="last")].sort_index()


def bars(ticker: str, interval: str, days: int) -> pd.DataFrame:
    """The last `days` calendar days of bars at `interval` ("1h", "5m" or "1m"), extended hours included."""
    try:
        raw = yf.Ticker(ticker).history(period=f"{days}d", interval=interval, prepost=True, auto_adjust=True)
    except Exception as e:
        log.warning("Predictor: %s %s bars failed: %s", ticker, interval, e)
        raw = None
    return _frame(raw)


def earnings(ticker: str) -> list[datetime]:
    """When the company reported (or is due to), New York time, newest first; about four years. Empty for funds."""
    try:
        d = yf.Ticker(ticker).get_earnings_dates(limit=20)
    except Exception as e:
        log.info("Predictor: no earnings dates for %s: %s", ticker, e)
        return []
    if d is None or d.empty:
        return []
    idx = pd.DatetimeIndex(d.index)
    idx = idx.tz_localize("America/New_York") if idx.tz is None else idx.tz_convert("America/New_York")
    return [t.to_pydatetime() for t in idx.unique()]


def name(ticker: str) -> str | None:
    """The company or fund name when Yahoo knows the symbol as a US-traded stock or ETF, else None."""
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        return None
    if info.get("quoteType") not in ("EQUITY", "ETF"):
        return None
    return info.get("longName") or info.get("shortName") or ticker
