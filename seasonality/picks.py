"""Stock picks: rank stocks you can trade on Trading 212 by how favorable they look to buy right now.

Each candidate gets the same four checks as the Bullish plan (20-day outlook, trend, this month's
seasonality, RSI). Score >= 2 is "Favorable", the same threshold the plan card uses. Ties are broken
by the 20-day expected return and the chance of a gain.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from . import analysis as A
from . import forecast as F
from . import trading212 as T
from . import universe as U
from .data import CACHE_DIR
from .pipeline import load_context, macro_snapshot
from .strategy import _windows, score_checks, tone_of

log = logging.getLogger(__name__)


@dataclass
class PicksResult:
    picks: list[dict]          # every candidate, best first
    macro_now: dict
    t212: dict                 # {"configured", "environment", "error", "skipped": [not tradable on T212]}


BASE = [*U.MAG7, *U.PRIVATE_EQUITY, *U.MEGA_CAP, *U.PICK_EXTRAS]
MY_PICKS = CACHE_DIR / "my_picks.json"   # your own tickers, shared by the dashboard and the desktop widget
MAX_MY_PICKS = 20
_my_lock = threading.Lock()


def my_tickers() -> list[str]:
    try:
        data = json.loads(MY_PICKS.read_text())
    except (FileNotFoundError, ValueError):
        return []
    return [t for t in data if isinstance(t, str)][:MAX_MY_PICKS] if isinstance(data, list) else []


def _save_my(tickers: list[str]) -> list[str]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    MY_PICKS.write_text(json.dumps(tickers))
    return tickers


def add_my_ticker(ticker: str) -> list[str]:
    ticker = ticker.strip().upper()
    with _my_lock:
        mine = my_tickers()
        if ticker in mine:
            return mine
        if len(mine) >= MAX_MY_PICKS:
            raise ValueError(f"Your list holds up to {MAX_MY_PICKS} tickers; remove one first")
        return _save_my([*mine, ticker])


def remove_my_ticker(ticker: str) -> list[str]:
    ticker = ticker.strip().upper()
    with _my_lock:
        return _save_my([t for t in my_tickers() if t != ticker])


def with_row(result: PicksResult, row: dict) -> PicksResult:
    """`result` with a checked row merged in at its rank, so adding a ticker doesn't re-score all ~60."""
    if row.get("tradable") is False or any(r["ticker"] == row["ticker"] for r in result.picks):
        return result
    pick = {k: v for k, v in row.items() if k not in ("tradable", "t212")}
    return replace(result, picks=sorted([*result.picks, pick], key=sort_key, reverse=True))


def without_ticker(result: PicksResult, ticker: str) -> PicksResult:
    """`result` minus a removed ticker, unless it's one of the built-in candidates or a holding."""
    return replace(result, picks=[r for r in result.picks if not (r["ticker"] == ticker and r["custom"])])


def candidates(extra: list[str] | None = None, held: list[str] | None = None) -> list[str]:
    return list(dict.fromkeys(t.upper() for t in [*BASE, *(held or []), *(extra or [])]))


def score_ticker(p: pd.Series, regimes_daily: pd.DataFrame, spy_m: pd.Series | None) -> dict | None:
    p = p.dropna()
    if len(p) < 260:
        return None
    stats = A.month_stats(A.monthly_returns(p), spy_m)
    state = A.current_state(p)
    o20 = next(iter(F.outlook(p, regimes_daily, horizons=(20,))), None)
    checks, score = score_checks(o20, state, stats, "bullish")
    entry = F.entry_curve(p, days_ahead=45)
    win = _windows(entry, best=True, n=1)
    return {
        "score": score, "tone": tone_of(score), "checks": checks,
        "price": state["price"], "ytd": state["ret_ytd"], "1m": state["ret_1m"], "rsi14": state["rsi14"],
        "trend": state["trend"].split(" (")[0],
        "expected_20d": o20.expected_pct if o20 else np.nan,
        "prob_up_20d": o20.prob_up if o20 else np.nan,
        "target_20d": o20.target_price if o20 else np.nan,
        "risk_20d": o20.low_price if o20 else np.nan,
        "signal_20d": o20.signal if o20 else "",
        "best_entry": win[0]["date"] if win else None,
        "best_entry_return": win[0]["avg_return"] if win else np.nan,
        "best_months": list(stats.sort_values("score", ascending=False).index[:3]),
    }


def _t212_state() -> tuple[dict, dict | None, dict]:
    """(t212 status, Yahoo symbol -> instrument or None if unknown, Yahoo symbol -> shares held)."""
    t212 = {"configured": T.configured(), "environment": T.ENVIRONMENT, "error": None, "skipped": []}
    symbols, held = None, {}
    if t212["configured"]:
        try:
            c = T.client()
            symbols = c.symbol_map()
            for pos in c.positions():
                sym = T.position_symbol(pos)
                if sym:
                    held[sym] = pos.get("quantity")
        except T.T212Error as e:
            t212["error"] = str(e)
    return t212, symbols, held


def _row(t: str, name: str, row: dict, symbols: dict | None, held: dict) -> dict:
    ins = (symbols or {}).get(t, {})
    return {"ticker": t, "name": name or ins.get("name") or t, "custom": t not in BASE and t not in held,
            "t212_ticker": ins.get("ticker"), "currency": ins.get("currencyCode"),
            "held": held.get(t), **row}


def sort_key(r: dict) -> tuple:
    return (r["score"], np.nan_to_num(r["expected_20d"], nan=-99), np.nan_to_num(r["prob_up_20d"], nan=0))


def stock_picks(years: int = 5, extra: list[str] | None = None) -> PicksResult:
    t212, symbols, held = _t212_state()
    tickers = candidates(extra, list(held))
    if symbols is not None:
        t212["skipped"] = [t for t in tickers if t not in symbols]
        tickers = [t for t in tickers if t in symbols]
    ctx = load_context(tickers, years)
    spy_m = A.monthly_returns(ctx.prices["SPY"].dropna()) if "SPY" in ctx.prices else None
    names = U.all_known()

    rows = []
    for t in tickers:
        if t not in ctx.prices:
            continue
        row = score_ticker(ctx.prices[t], ctx.regimes_daily, spy_m)
        if row is None:
            continue
        rows.append(_row(t, names.get(t, (None,))[0], row, symbols, held))
    rows.sort(key=sort_key, reverse=True)
    return PicksResult(rows, macro_snapshot(ctx), t212)


def check_ticker(ticker: str, years: int = 5, name: str | None = None) -> dict:
    """Score one ticker with the same checks as the ranking, so a searched stock can be judged on its own.

    The row has the same fields as a `stock_picks` row, plus "tradable" (True/False on Trading 212, None when
    that can't be checked). Raises ValueError when there isn't enough price history to score.
    """
    ticker = ticker.strip().upper()
    t212, symbols, held = _t212_state()
    ctx = load_context([ticker], years)
    if ticker not in ctx.prices:
        raise ValueError(f"No price history for {ticker}")
    spy_m = A.monthly_returns(ctx.prices["SPY"].dropna()) if "SPY" in ctx.prices else None
    row = score_ticker(ctx.prices[ticker], ctx.regimes_daily, spy_m)
    if row is None:
        raise ValueError(f"{ticker} has less than a year of prices, not enough to score")
    out = _row(ticker, name or U.all_known().get(ticker, (None,))[0], row, symbols, held)
    out["tradable"] = None if symbols is None else ticker in symbols
    out["t212"] = t212
    return out


def buy_favorable(result: PicksResult, budget: float, limit: int = 5) -> list[dict]:
    """Place paper market buys of ~`budget` (stock currency) in each of the top favorable picks
    that aren't already held. Returns one row per attempted order."""
    c = T.client()
    out = []
    for r in [r for r in result.picks if r["tone"] == "good" and not r["held"] and r["t212_ticker"]][:limit]:
        qty = T.shares_for(budget, r["price"])
        if qty <= 0:
            continue
        try:
            o = c.market_order(r["t212_ticker"], qty)
            out.append({"ticker": r["ticker"], "quantity": qty, "order_id": (o or {}).get("id"), "error": None})
        except T.T212Error as e:
            out.append({"ticker": r["ticker"], "quantity": qty, "order_id": None, "error": str(e)})
    return out
