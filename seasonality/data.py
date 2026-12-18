"""Price downloads from yfinance. Every call pulls fresh data; the local cache is only a
fallback for when Yahoo is unreachable."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

CACHE_DIR = Path(__file__).resolve().parent.parent / "cache"
log = logging.getLogger(__name__)


def _cache_path(ticker: str) -> Path:
    return CACHE_DIR / f"prices_{ticker.replace('^', '_')}.csv"


def fetch_prices(tickers: list[str], years: int = 5) -> pd.DataFrame:
    """Daily adjusted close prices, one column per ticker, for the last `years` years.

    Tickers that fail to download are taken from cache if available, otherwise dropped.
    """
    tickers = list(dict.fromkeys(t.upper() for t in tickers))
    start = date.today() - timedelta(days=int(365.25 * years) + 7)
    try:
        raw = yf.download(tickers, start=start.isoformat(), auto_adjust=True,
                          progress=False, threads=True)
        close = raw["Close"] if not raw.empty else pd.DataFrame()
        if isinstance(close, pd.Series):
            close = close.to_frame(tickers[0])
    except Exception as e:
        log.warning("yfinance download failed: %s", e)
        close = pd.DataFrame()

    CACHE_DIR.mkdir(exist_ok=True)
    frames = {}
    for t in tickers:
        series = close[t].dropna() if t in close.columns else pd.Series(dtype=float)
        if len(series) > 20:
            series.rename(t).to_csv(_cache_path(t))
            frames[t] = series
        elif _cache_path(t).exists():
            log.warning("Using cached prices for %s", t)
            frames[t] = pd.read_csv(_cache_path(t), index_col=0, parse_dates=True).iloc[:, 0]
        else:
            log.warning("No data for %s; skipping", t)
    if not frames:
        return pd.DataFrame()
    prices = pd.DataFrame(frames).sort_index()
    prices.index = pd.to_datetime(prices.index).tz_localize(None)
    return prices


def fetch_earnings_dates(ticker: str) -> pd.DatetimeIndex:
    """Past and upcoming earnings dates (empty for ETFs or on failure)."""
    try:
        df = yf.Ticker(ticker).get_earnings_dates(limit=40)
    except Exception:
        return pd.DatetimeIndex([])
    if df is None or df.empty:
        return pd.DatetimeIndex([])
    idx = pd.DatetimeIndex(df.index).tz_localize(None).normalize()
    return idx.sort_values().unique()


def fetch_ohlcv(tickers: list[str], period: str = "2y", min_rows: int = 20) -> dict[str, pd.DataFrame]:
    """Daily Open/High/Low/Close/Volume, one DataFrame per field (dates x tickers). Adjusted for splits.

    No cache fallback: intraday decisions shouldn't run on stale prices. Missing tickers are dropped.
    """
    tickers = list(dict.fromkeys(t.upper() for t in tickers))
    raw = yf.download(tickers, period=period, auto_adjust=True, progress=False, threads=True)
    if raw is None or raw.empty:
        raise ValueError("Couldn't download prices from Yahoo Finance; try again in a minute.")
    out = {}
    for field in ("Open", "High", "Low", "Close", "Volume"):
        f = raw[field]
        if isinstance(f, pd.Series):
            f = f.to_frame(tickers[0])
        f.index = pd.to_datetime(f.index).tz_localize(None)
        out[field.lower()] = f.sort_index()
    keep = [t for t in out["close"].columns if out["close"][t].notna().sum() >= min_rows]
    return {k: v[keep] for k, v in out.items()}
