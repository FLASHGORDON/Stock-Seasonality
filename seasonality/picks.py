"""Stock picks: rank stocks you can trade on Trading 212 by how favorable they look to buy right now.

Each candidate gets the same four checks as the Bullish plan (20-day outlook, trend, this month's
seasonality, RSI). Score >= 2 is "Favorable", the same threshold the plan card uses. Ties are broken
by the 20-day expected return and the chance of a gain.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import analysis as A
from . import forecast as F
from . import trading212 as T
from . import universe as U
from .pipeline import load_context, macro_snapshot
from .strategy import _windows, score_checks, tone_of

log = logging.getLogger(__name__)


@dataclass
class PicksResult:
    picks: list[dict]          # every candidate, best first
    macro_now: dict
    t212: dict                 # {"configured", "environment", "error", "skipped": [not tradable on T212]}


def candidates(extra: list[str] | None = None, held: list[str] | None = None) -> list[str]:
    base = [*U.MAG7, *U.PRIVATE_EQUITY, *U.MEGA_CAP, *U.PICK_EXTRAS]
    return list(dict.fromkeys(t.upper() for t in [*base, *(held or []), *(extra or [])]))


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


def stock_picks(years: int = 5, extra: list[str] | None = None) -> PicksResult:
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
        ins = (symbols or {}).get(t, {})
        rows.append({"ticker": t, "name": names.get(t, (ins.get("name") or t,))[0],
                     "t212_ticker": ins.get("ticker"), "currency": ins.get("currencyCode"),
                     "held": held.get(t), **row})
    rows.sort(key=lambda r: (r["score"], np.nan_to_num(r["expected_20d"], nan=-99),
                             np.nan_to_num(r["prob_up_20d"], nan=0)), reverse=True)
    return PicksResult(rows, macro_snapshot(ctx), t212)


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
