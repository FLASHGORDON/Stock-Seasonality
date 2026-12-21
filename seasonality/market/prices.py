"""Price downloads from yfinance.

Prices are fresh on every call, but only the recent bars are downloaded: each ticker's history is kept (in memory,
and as a CSV under cache/ between runs) and the last RECENT_DAYS are fetched and spliced on. Yahoo's adjusted closes
shift all earlier prices when a dividend or split goes ex, so the kept history is rescaled to the new download where
the two overlap, which is the same adjustment Yahoo makes. A ticker without usable history is downloaded in full.
If Yahoo is unreachable, the kept history is used as it is.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

from seasonality.config.paths import CACHE_DIR

log = logging.getLogger(__name__)

RECENT_DAYS = 14      # calendar days re-downloaded on every call (always covers several trading days)
STALE_DAYS = 9        # history whose last bar is older than this is downloaded in full (keeps an overlap to splice on)
_hist: dict[str, pd.Series] = {}       # ticker -> full history kept in this process
_full_from: dict[str, str] = {}        # ticker -> start date (ISO) of its last full download
_lock = threading.Lock()
_INDEX = "prices_index.json"


def _cache_path(ticker: str) -> Path:
    return CACHE_DIR / f"prices_{ticker.replace('^', '_')}.csv"


def _clean(s: pd.Series) -> pd.Series:
    s = s.dropna()
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s.index = idx.as_unit("ns")
    return s[~s.index.duplicated(keep="last")].sort_index().astype(float)


def _load_index() -> None:
    if _full_from:
        return
    try:
        _full_from.update(json.loads((CACHE_DIR / _INDEX).read_text()))
    except (FileNotFoundError, ValueError):
        pass


def _kept(t: str) -> pd.Series | None:
    """The ticker's history from memory, else from its CSV (read once per process)."""
    s = _hist.get(t)
    if s is None and _cache_path(t).exists():
        try:
            s = _hist[t] = _clean(pd.read_csv(_cache_path(t), index_col=0, parse_dates=True).iloc[:, 0])
        except (ValueError, IndexError, KeyError):
            s = None
    return s


def _download(tickers: list[str], start: date) -> pd.DataFrame:
    try:
        raw = yf.download(tickers, start=start.isoformat(), auto_adjust=True, progress=False, threads=True)
        close = raw["Close"] if raw is not None and not raw.empty else pd.DataFrame()
        return close.to_frame(tickers[0]) if isinstance(close, pd.Series) else close
    except Exception as e:
        log.warning("yfinance download failed: %s", e)
        return pd.DataFrame()


def _splice(old: pd.Series, new: pd.Series) -> pd.Series | None:
    """Kept history + fresh recent bars, with the history rescaled for any dividend/split adjustment in between.
    None when they don't overlap or the overlap can't be trusted (then the ticker is downloaded in full)."""
    overlap = old.index.intersection(new.index)
    if not len(overlap):
        return None
    first = overlap[0]
    ratio = new[first] / old[first]
    if not np.isfinite(ratio) or ratio <= 0:
        return None
    head = old[old.index < first]
    if abs(ratio - 1) > 1e-7:
        head = head * ratio
    return pd.concat([head, new])


def _complete(t: str, s: pd.Series | None, start: date, today: date) -> bool:
    """History covers `start` (or the ticker's whole life, if a full download from `start` or earlier gave less)."""
    if s is None or len(s) <= 20 or s.index[-1].date() < today - timedelta(days=STALE_DAYS):
        return False
    return s.index[0].date() <= start + timedelta(days=10) or _full_from.get(t, "9999") <= start.isoformat()


def fetch_prices(tickers: list[str], years: int = 5) -> pd.DataFrame:
    """Daily adjusted close prices, one column per ticker, for the last `years` years.

    Tickers that fail to download are taken from the kept history if there is one, otherwise dropped.
    """
    tickers = list(dict.fromkeys(t.upper() for t in tickers))
    today = date.today()
    start = today - timedelta(days=int(365.25 * years) + 7)
    with _lock:
        _load_index()
        kept = {t: _kept(t) for t in tickers}
    recent = [t for t in tickers if _complete(t, kept[t], start, today)]
    full = [t for t in tickers if t not in recent]
    frames, changed = {}, {}

    if recent:
        close = _download(recent, today - timedelta(days=RECENT_DAYS))
        for t in recent:
            new = _clean(close[t]) if t in close.columns else pd.Series(dtype=float)
            if new.empty:
                log.warning("Using cached prices for %s", t)
                frames[t] = kept[t]
                continue
            merged = _splice(kept[t], new)
            if merged is None:
                full.append(t)
            else:
                frames[t] = changed[t] = merged
    if full:
        close = _download(full, start)
        for t in full:
            series = _clean(close[t]) if t in close.columns else pd.Series(dtype=float)
            if len(series) > 20:
                frames[t] = changed[t] = series
                _full_from[t] = start.isoformat()
            elif kept.get(t) is not None:
                log.warning("Using cached prices for %s", t)
                frames[t] = kept[t]
            else:
                log.warning("No data for %s; skipping", t)

    if changed:
        with _lock:
            _hist.update(changed)
        _save(changed)
    if not frames:
        return pd.DataFrame()
    prices = pd.DataFrame({t: s[s.index >= pd.Timestamp(start)] for t, s in frames.items()}).sort_index()
    return prices[[t for t in tickers if t in prices.columns]]


def _save(changed: dict[str, pd.Series]) -> None:
    """Write the histories for the next run, off the request path (the CSVs are only read when a process starts)."""
    def write():
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            for t, s in changed.items():
                s.rename(t).to_csv(_cache_path(t))
            with _lock:
                index = dict(_full_from)
            (CACHE_DIR / _INDEX).write_text(json.dumps(index, indent=0, sort_keys=True))
        except OSError as e:
            log.warning("Couldn't save the price cache: %s", e)
    threading.Thread(target=write, name="price-cache", daemon=True).start()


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
