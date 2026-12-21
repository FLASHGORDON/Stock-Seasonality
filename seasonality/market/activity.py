"""Hot stocks by activity: where the market's volume is going today.

Merges Yahoo's most-active, day-gainers and day-losers screeners (US stocks), keeps names of at least
$2B market cap and $5 a share, and ranks them by:

  relative volume   today's volume vs its 3-month average (scaled up for the time of day while the market is open)
  dollar volume     price x volume, so a busy mega cap outranks a busy penny stock
  move              size of today's % change, up or down

"Hot" = relative volume >= 1.5x and a move of at least 2% either way. Each row is cross-referenced with the
Overnight strategy (does a leveraged ETF on it exist, and is it hot there too?) and Trading 212 availability.

Stocks are picked and ranked on the regular session only. Outside it, each row also carries Yahoo's latest pre-market
or after-hours quote ("ext") when one is newer than the regular close, so you can watch those names move after hours.
"""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

SCREENERS = {"most_actives": "Most active", "day_gainers": "Top gainer", "day_losers": "Top loser"}
MIN_MARKET_CAP = 2e9
MIN_PRICE = 5.0
HOT_RVOL = 1.5
HOT_MOVE = 2.0
ET = ZoneInfo("America/New_York")


def extended(q: dict) -> dict | None:
    """The newest pre-market or after-hours quote, if it's newer than the regular-session price; otherwise None.
    Yahoo gives the change vs the regular close (after hours) or the previous close (pre-market), which in both cases
    is regularMarketPrice outside regular hours."""
    reg_t = q.get("regularMarketTime") or 0
    best = None
    for session, key in (("pre", "preMarket"), ("post", "postMarket")):
        price, t = q.get(f"{key}Price"), q.get(f"{key}Time")
        if price and t and t > reg_t and (best is None or t > best[2]):
            best = (session, price, t, q.get(f"{key}ChangePercent"))
    if best is None:
        return None
    session, price, t, chg = best
    if chg is None and q.get("regularMarketPrice"):
        chg = (price / q["regularMarketPrice"] - 1) * 100
    when = datetime.fromtimestamp(t, ET)
    return {"session": session, "price": float(price), "change_pct": float(chg or 0),
            "time": when.isoformat(timespec="seconds"), "time_et": when.strftime("%a %H:%M ET")}


def fetch_screeners(count: int = 100) -> dict[str, dict]:
    """symbol -> latest Yahoo quote, tagged with the screeners it appeared in."""
    out: dict[str, dict] = {}
    for key, label in SCREENERS.items():
        try:
            quotes = yf.screen(key, count=count).get("quotes", [])
        except Exception as e:  # one screener failing shouldn't blank the tab
            log.warning("Yahoo screener %s failed: %s", key, e)
            continue
        for q in quotes:
            sym = q.get("symbol")
            if not sym or q.get("quoteType") != "EQUITY":
                continue
            row = out.setdefault(sym, {**q, "sources": []})
            row["sources"].append(label)
    if not out:
        raise ValueError("Couldn't reach Yahoo's screeners; try again in a minute.")
    return out


def rank(quotes: dict[str, dict], session_frac: float | None = None) -> pd.DataFrame:
    rows = []
    for sym, q in quotes.items():
        price, vol = q.get("regularMarketPrice"), q.get("regularMarketVolume")
        avg, cap = q.get("averageDailyVolume3Month"), q.get("marketCap") or 0
        if not (price and vol and avg) or price < MIN_PRICE or cap < MIN_MARKET_CAP:
            continue
        rvol = vol / avg / (session_frac or 1.0)
        earn = q.get("earningsTimestamp")
        rows.append({
            "symbol": sym, "name": q.get("displayName") or q.get("shortName") or q.get("longName") or sym,
            "price": float(price), "change_pct": float(q.get("regularMarketChangePercent") or 0),
            "volume": float(vol), "avg_volume": float(avg), "rvol": float(rvol), "dollar_volume": float(price * vol),
            "market_cap": float(cap), "sources": q["sources"],
            "from_50d": q.get("fiftyDayAverageChangePercent"), "from_52w_high": q.get("fiftyTwoWeekHighChangePercent"),
            "earnings": datetime.fromtimestamp(earn).date().isoformat() if earn else None,
            "ext": extended(q),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for c in ("from_50d", "from_52w_high"):
        df[c] = pd.to_numeric(df[c], errors="coerce") * 100
    df["score"] = (df["rvol"].rank(pct=True) + df["dollar_volume"].rank(pct=True)
                   + df["change_pct"].abs().rank(pct=True)) / 3 * 100
    df["hot"] = (df["rvol"] >= HOT_RVOL) & (df["change_pct"].abs() >= HOT_MOVE)
    df["direction"] = np.where(df["change_pct"] >= 0, "up", "down")
    return df.sort_values(["hot", "score"], ascending=False).reset_index(drop=True)


def hot_stocks(session_frac: float | None = None, hedge_watchlist: list[dict] | None = None,
               t212_symbols: set[str] | None = None, today: str | None = None) -> list[dict]:
    df = rank(fetch_screeners(), session_frac)
    lev = {w["underlying"]: w for w in hedge_watchlist or []}
    out = []
    for r in df.to_dict(orient="records"):
        w = lev.get(r["symbol"])
        r["hedge"] = ({"etf": w["etf"], "leverage": w["leverage"], "hot": w["eligible"], "heat": w["heat"],
                       "t212": (w.get("t212") or {}).get("ticker")} if w else None)
        r["t212"] = None if t212_symbols is None else r["symbol"] in t212_symbols
        r["earnings_today"] = bool(today and r["earnings"] == today)
        out.append(r)
    return out
