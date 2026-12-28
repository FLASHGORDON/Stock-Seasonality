"""The dashboard's Today page: the market board, how past years went on from today's date, and
sector seasons.

Everything here is measured on up to 20 years of daily closes. The seasonal numbers always travel with their sample
size and with the plain base rate (how often *any* stretch of the same length rose), because markets rise more often
than they fall and a bare "up in 14 of 20 years" sounds like more of an edge than it is.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from seasonality.analysis import seasonal as A
from seasonality.market import currency as CCY
from seasonality.market.prices import fetch_prices

YEARS = 20
HISTORY = 8       # the chart goes back this many times 6 months: 4 years
MIN_YEARS = 3     # fewer past windows than this say nothing

# (Yahoo symbol, name, whose opening hours it keeps)
BOARD = [
    ("^GSPC", "S&P 500", "us"), ("^IXIC", "Nasdaq", "us"), ("^DJI", "Dow Jones", "us"),
    ("^FTSE", "FTSE 100", "uk"), ("^GDAXI", "DAX", None), ("^N225", "Nikkei 225", None),
    ("GBPUSD=X", "GBP/USD", None), ("EURUSD=X", "EUR/USD", None),
    ("GC=F", "Gold", None), ("BZ=F", "Brent oil", None), ("BTC-USD", "Bitcoin", None), ("^VIX", "VIX", "us"),
]
SECTORS = [
    ("XLK", "Technology"), ("XLF", "Financials"), ("XLV", "Healthcare"), ("XLY", "Consumer discretionary"),
    ("XLC", "Communication"), ("XLI", "Industrials"), ("XLP", "Consumer staples"), ("XLE", "Energy"),
    ("XLU", "Utilities"), ("XLRE", "Real estate"), ("XLB", "Materials"),
]


def board(quotes: dict[str, dict], clock: dict, mine: list[str], names: dict[str, str]) -> dict:
    """The market board and your own list. `live` only when that market is open and today's bar has arrived, so an
    exchange holiday reads as closed even though the clock doesn't know about holidays."""
    is_open = {"us": clock["us_open"], "uk": clock["lse_open"]}

    def row(symbol: str, name: str, market: str | None) -> dict:
        q = quotes.get(symbol, {})
        as_of = q.get("as_of")
        today = as_of is not None and pd.Timestamp(as_of).date().isoformat() == clock["today"]
        return {"symbol": symbol, "name": name, "currency": CCY.of(symbol), "price": q.get("price"),
                "change_pct": q.get("change_pct"), "as_of": as_of, "live": bool(today and is_open.get(market))}

    return {"board": [row(*b) for b in BOARD],
            "mine": [row(t, names.get(t, t), "uk" if t.endswith(".L") else "us") for t in mine]}


def past_paths(p: pd.Series, today: date, horizon: int) -> dict[int, np.ndarray]:
    """year -> the % path over the `horizon` sessions after today's calendar date in that year, starting at 0.
    Only finished paths count, and only years with a price within a week of the date."""
    out = {}
    for year in range(p.index[0].year, today.year):
        anchor = pd.Timestamp(year, today.month, min(today.day, 28) if today.month == 2 else today.day)
        i = p.index.searchsorted(anchor, side="right") - 1      # last close on or before the date
        if i >= 0 and (anchor - p.index[i]).days <= 7 and i + horizon < len(p):
            out[year] = (p.iloc[i:i + horizon + 1].to_numpy() / p.iloc[i] - 1) * 100
    return out


def horizons(p: pd.Series) -> list[int]:
    """Sessions in 1, 3 and 6 months. Crypto trades every day, so its months have more of them."""
    return [30, 91, 182] if (p.index[-250:].dayofweek >= 5).any() else [21, 63, 126]


def season(symbol: str, today: date | None = None) -> dict | None:
    """One market now and next: its last 4 years of closes, how each past year went on from today's date, how often any stretch
    of the same length rose, and its average months. A stock too new for that gets its prices with no years; None
    without prices."""
    today = today or date.today()
    prices = fetch_prices([symbol], YEARS)
    if symbol not in prices:
        return None
    p = prices[symbol].dropna()
    if len(p) < 20:
        return None
    hs = horizons(p)
    paths = past_paths(p, today, hs[-1])
    if len(paths) < MIN_YEARS:
        paths = {}
    recent = p.iloc[-hs[-1] * HISTORY - 1:]
    stats = A.month_stats(A.monthly_returns(p))
    return {"symbol": symbol, "currency": CCY.of(symbol), "date": today, "horizons": hs, "every_day": hs[0] == 30,
            "recent": {"dates": recent.index, "values": recent.values},
            "years": list(paths), "paths": [np.round(v, 2) for v in paths.values()],
            "base_up_pct": [float((p.shift(-h) / p - 1).dropna().gt(0).mean() * 100) for h in hs] if paths else [],
            "months": [{"month": m, "mean": s["mean"], "win_rate": s["win_rate"]} for m, s in stats.iterrows()],
            "this_month": today.month - 1}


def outlooks(symbols: list[str], today: date | None = None) -> dict[str, dict]:
    """For the market list: a month of closes to draw, and how often the next month rose from this date."""
    today = today or date.today()
    prices, out = fetch_prices(symbols, YEARS), {}
    for t in prices.columns:
        p = prices[t].dropna()
        if len(p) < 30:
            continue
        ends = [float(v[-1]) for v in past_paths(p, today, horizons(p)[0]).values()]
        out[t] = {"spark": p.iloc[-30:].to_numpy(), "up": sum(e > 0 for e in ends) if len(ends) >= MIN_YEARS else None,
                  "years": len(ends)}
    return out


def sectors(today: date | None = None) -> dict | None:
    """Average return of each US sector fund in every calendar month, strongest this month first."""
    today = today or date.today()
    prices = fetch_prices([t for t, _ in SECTORS], YEARS)
    now, rows = today.month - 1, []
    for t, name in SECTORS:
        if t not in prices:
            continue
        s = A.month_stats(A.monthly_returns(prices[t].dropna()))
        rows.append({"symbol": t, "name": name, "mean": s["mean"].tolist(), "win_rate": s["win_rate"].tolist(),
                     "years": int(s["years"].max())})
    if not rows:
        return None
    rows.sort(key=lambda r: -r["mean"][now] if pd.notna(r["mean"][now]) else 99)
    return {"months": A.MONTHS, "this_month": now, "rows": rows}
