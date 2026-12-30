"""Stock picks: rank stocks you can trade on Trading 212 by how favorable they look to buy right now.

Two styles, both scored for every candidate in one pass:
  * strength (default): the same four checks as the Bullish plan (20-day outlook, trend, this month's
    seasonality, RSI). Score >= 2 is "Favorable", the threshold the plan card uses. Ties are broken by the
    20-day expected return and the chance of a gain.
  * dip: a pullback inside a long-term uptrend (strategy.dip_checks). The row's "dip" holds its
    score, tone and checks.
backtest() replays both rules over the past two years.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from seasonality.analysis import seasonal as A
from seasonality.analysis import forecast as F
from seasonality.broker import trading212 as T
from seasonality.market import currency as CCY
from seasonality.market import universe as U
from seasonality.market.prices import CACHE_DIR
from seasonality.analysis.pipeline import bench_returns, load_context, macro_snapshot
from seasonality.analysis.strategy import _windows, dip_checks, score_checks, tone_of

log = logging.getLogger(__name__)


@dataclass
class PicksResult:
    picks: list[dict]          # every candidate, best first
    macro_now: dict
    t212: dict                 # {"configured", "environment", "error", "skipped": [not tradable on T212]}


BASE = [*U.MAG7, *U.PRIVATE_EQUITY, *U.MEGA_CAP, *U.PICK_EXTRAS]
MARKETS = {"us": BASE, "uk": list(U.UK)}
MY_PICKS = CACHE_DIR / "my_picks.json"   # your own tickers, shared by the dashboard and the desktop widget
MAX_MY_PICKS = 50        # live prices and the news take 60 symbols at a time (news.MAX_SYMBOLS): these and the one on screen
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


def order_my_tickers(order: list[str]) -> list[str]:
    """Your list in a new order. Only the order changes: tickers it lacks are ignored, and any left out stay, at the end."""
    with _my_lock:
        mine = my_tickers()
        return _save_my(list(dict.fromkeys([*(t for t in order if t in mine), *mine])))


def with_row(result: PicksResult, row: dict) -> PicksResult:
    """`result` with a checked row merged in at its rank, so adding a ticker doesn't re-score all ~60."""
    if row.get("tradable") is False or any(r["ticker"] == row["ticker"] for r in result.picks):
        return result
    pick = {k: v for k, v in row.items() if k not in ("tradable", "t212")}
    return replace(result, picks=sorted([*result.picks, pick], key=sort_key, reverse=True))


def without_ticker(result: PicksResult, ticker: str) -> PicksResult:
    """`result` minus a removed ticker, unless it's one of the built-in candidates or a holding."""
    return replace(result, picks=[r for r in result.picks if not (r["ticker"] == ticker and r["custom"])])


def candidates(extra: list[str] | None = None, held: list[str] | None = None, market: str = "us") -> list[str]:
    """The market's list, what you hold there and your own tickers. London holdings (often the Overnight strategy's
    leveraged ETPs) stay out of the US ranking; the UK ranking is London only."""
    uk = market == "uk"
    held = [t for t in held or [] if U.is_uk(t) == uk]
    extra = [t for t in extra or [] if U.is_uk(t) or not uk]
    return list(dict.fromkeys(t.upper() for t in [*MARKETS[market], *held, *extra]))


def score_ticker(p: pd.Series, regimes_daily: pd.DataFrame, bench_m: pd.Series | None,
                 fund: dict | None = None) -> dict | None:
    p = p.dropna()
    if len(p) < 260:
        return None
    stats = A.month_stats(A.monthly_returns(p), bench_m)
    state = A.current_state(p)
    o20 = next(iter(F.outlook(p, regimes_daily, horizons=(20,))), None)
    checks, score = score_checks(o20, state, stats, "bullish")
    dchecks, dscore, dtone = dip_checks(state, stats, fund=fund)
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
        "off_3m_high": state["off_3m_high"],
        "dip": {"score": dscore, "tone": dtone, "checks": dchecks},
        "fundamentals": fund,
        "_state": state, "_stats": stats,  # kept so the dip verdict can be redone with fundamentals; dropped below
    }


def _finish(row: dict) -> dict:
    row.pop("_state", None)
    row.pop("_stats", None)
    return row


def add_fundamentals(rows: list[dict], only_dips: bool = True) -> None:
    """Read SEC filings for the rows that are Favorable dips on price alone (or every row), and redo their dip verdict.
    Only those few rows: company facts are big downloads, cached for a day (sec_data)."""
    from seasonality.sec import edgar as SD

    for r in rows:
        if r.get("fundamentals") is not None or "_state" not in r:
            continue
        if only_dips and r["dip"]["tone"] != "good":
            continue
        fund = SD.fundamentals(r["ticker"])
        checks, score, tone = dip_checks(r["_state"], r["_stats"], fund=fund)
        r["dip"], r["fundamentals"] = {"score": score, "tone": tone, "checks": checks}, fund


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
    return {"ticker": t, "name": name or ins.get("name") or t, "custom": t not in BASE and t not in U.UK and t not in held,
            "t212_ticker": ins.get("ticker"), "currency": CCY.of(t),
            "held": held.get(t), **row}


STYLES = ("strength", "dip")
_TONE_RANK = {"good": 2, "mixed": 1, "bad": 0}


def sort_key(r: dict) -> tuple:
    return (r["score"], np.nan_to_num(r["expected_20d"], nan=-99), np.nan_to_num(r["prob_up_20d"], nan=0))


def dip_sort_key(r: dict) -> tuple:
    """Favorable dips first, then by dip score, then by the 20-day outlook."""
    return (_TONE_RANK[r["dip"]["tone"]], r["dip"]["score"], *sort_key(r)[1:])


def ranked(result: PicksResult, style: str = "strength") -> list[dict]:
    """The picks in the order of `style`, each with that style's score, tone and checks at the top level."""
    if style == "strength":
        return result.picks
    return [{**r, **r["dip"]} for r in sorted(result.picks, key=dip_sort_key, reverse=True)]


def stock_picks(years: int = 5, extra: list[str] | None = None, market: str = "us") -> PicksResult:
    t212, symbols, held = _t212_state()
    tickers = candidates(extra, [t for t in held if not U.is_uk(t) or symbols.get(t, {}).get("type") == "STOCK"], market)
    if symbols is not None:
        t212["skipped"] = [t for t in tickers if t not in symbols]
        tickers = [t for t in tickers if t in symbols]
    ctx = load_context(tickers, years)
    names = U.all_known()

    rows = []
    for t in tickers:
        if t not in ctx.prices:
            continue
        row = score_ticker(ctx.prices[t], ctx.regimes_daily, bench_returns(ctx, t))
        if row is None:
            continue
        rows.append(_row(t, names.get(t, (None,))[0], row, symbols, held))
    add_fundamentals(rows)
    rows = [_finish(r) for r in rows]
    rows.sort(key=sort_key, reverse=True)
    return PicksResult(rows, macro_snapshot(ctx), t212)


def score_list(tickers: list[str], years: int = 5, names: dict[str, str] | None = None) -> list[dict]:
    """Score a given list (e.g. an investor's 13F holdings) with both styles, best first by Buy strength.
    Unlike the ranking, stocks not on Trading 212 are kept and marked "tradable": False."""
    tickers = list(dict.fromkeys(t.strip().upper() for t in tickers if t and t.strip()))
    t212, symbols, held = _t212_state()
    ctx = load_context(tickers, years)
    known = U.all_known()
    rows = []
    for t in tickers:
        if t not in ctx.prices:
            continue
        row = score_ticker(ctx.prices[t], ctx.regimes_daily, bench_returns(ctx, t))
        if row is None:
            continue
        r = _row(t, (names or {}).get(t) or known.get(t, (None,))[0], row, symbols, held)
        r["tradable"] = None if symbols is None else t in symbols
        rows.append(r)
    add_fundamentals(rows)
    rows = [_finish(r) for r in rows]
    rows.sort(key=sort_key, reverse=True)
    return rows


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
    row = score_ticker(ctx.prices[ticker], ctx.regimes_daily, bench_returns(ctx, ticker))
    if row is None:
        raise ValueError(f"{ticker} has less than a year of prices, not enough to score")
    out = _row(ticker, name or U.all_known().get(ticker, (None,))[0], row, symbols, held)
    add_fundamentals([out], only_dips=False)  # a searched stock always shows its filings
    _finish(out)
    out["tradable"] = None if symbols is None else ticker in symbols
    out["t212"] = t212
    return out


def buy_favorable(result: PicksResult, budget: float, limit: int = 5, style: str = "strength") -> list[dict]:
    """Place paper market buys of ~`budget` (dollars, or pounds for a stock quoted in pence) in each of the top favorable picks
    that aren't already held. Returns one row per attempted order."""
    c = T.client()
    out = []
    for r in [r for r in ranked(result, style) if r["tone"] == "good" and not r["held"] and r["t212_ticker"]][:limit]:
        qty = T.shares_for(budget, CCY.major(r["price"], r["currency"]))
        if qty <= 0:
            continue
        try:
            from seasonality.broker import risk as R
            o, _ = R.place(c, r["t212_ticker"], qty, r["price"], r["ticker"])
            out.append({"ticker": r["ticker"], "quantity": qty, "order_id": (o or {}).get("id"), "error": None})
        except T.T212Error as e:
            out.append({"ticker": r["ticker"], "quantity": qty, "order_id": None, "error": str(e)})
    return out


# ---------------------------------------------------------------- backtest: strength vs dip vs everything
BT_HOLD = 20       # trading days each signal is held
BT_STEP = 10       # re-score every 10 trading days
BT_DAYS = 504      # about two years of signal dates
BT_MIN_HISTORY = 504   # a signal date needs two years of history across the market (one for each stock)


def _state_series(p: pd.Series) -> pd.DataFrame:
    """The parts of analysis.current_state the rules use, for every day at once (each row uses only data to then)."""
    ma50, ma200 = p.rolling(50).mean(), p.rolling(200).mean()
    trend = np.select([(p > ma200) & (ma50 > ma200), (p < ma200) & (ma50 < ma200)],
                      ["Uptrend", "Downtrend"], "Transition")
    return pd.DataFrame({"price": p, "ma200": ma200, "trend": trend, "rsi14": A.rsi_series(p),
                         "off_3m_high": (p / p.rolling(63, min_periods=1).max() - 1) * 100})


def signal_dates(calendar: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Every BT_STEP trading days over the last BT_DAYS, leaving BT_HOLD days to measure the result.
    One calendar for every stock, so each date's picks are compared with the same day's alternatives."""
    end = len(calendar) - 1 - BT_HOLD
    return calendar[max(BT_MIN_HISTORY, end - BT_DAYS): end + 1][::-1][::BT_STEP][::-1]


def backtest_ticker(p: pd.Series, regimes_daily: pd.DataFrame, bench_m: pd.Series | None,
                    dates: pd.DatetimeIndex) -> list[dict]:
    """On each date: both rules' verdicts using only data up to that day, and the next BT_HOLD-day return."""
    p = p.dropna()
    states, mret = _state_series(p), A.monthly_returns(p)
    rows, stats_cache = [], {}
    for day in dates:
        i = p.index.searchsorted(day)
        if i >= len(p) or p.index[i] != day or i < BT_MIN_HISTORY // 2 or i + BT_HOLD >= len(p):
            continue  # not trading that day, under a year of history before it, or no result yet
        month_start = day.to_period("M").start_time
        if month_start not in stats_cache:  # month stats from completed months before this one
            stats_cache[month_start] = A.month_stats(mret[mret.index < month_start], bench_m)
        stats = stats_cache[month_start]
        st = states.iloc[i]
        state = {"price": st.price, "ma200": st.ma200, "rsi14": st.rsi14, "off_3m_high": st.off_3m_high,
                 "trend": str(st.trend)}
        o20 = next(iter(F.outlook(p.iloc[: i + 1], regimes_daily, horizons=(BT_HOLD,))), None)
        _, score = score_checks(o20, state, stats, "bullish", month=day.month)
        _, _, dtone = dip_checks(state, stats, month=day.month)
        rows.append({"date": day, "fwd": (p.iloc[i + BT_HOLD] / p.iloc[i] - 1) * 100,
                     "strength": tone_of(score) == "good", "dip": dtone == "good"})
    return rows


def backtest(years: int = 5, extra: list[str] | None = None, market: str = "us") -> dict:
    """How the Favorable picks of each style did over the next 20 trading days, against every candidate."""
    tickers, bench = candidates(extra, market=market), U.UK_BENCHMARK if market == "uk" else "SPY"
    ctx = load_context(tickers, years)
    if bench not in ctx.prices:
        raise ValueError(f"Couldn't download {bench}, which sets the backtest calendar")
    dates = signal_dates(ctx.prices[bench].dropna().index)
    rows = []
    for t in tickers:
        if t in ctx.prices:
            rows += [{"ticker": t, **r} for r in backtest_ticker(ctx.prices[t], ctx.regimes_daily, bench_returns(ctx, t), dates)]
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("Not enough price history to backtest")

    def summary(sel: pd.DataFrame) -> dict:
        return {"signals": len(sel), "avg_return": sel["fwd"].mean(), "median_return": sel["fwd"].median(),
                "win_rate": (sel["fwd"] > 0).mean() * 100, "worst": sel["fwd"].min()}

    all_ = summary(df)
    out = {"hold_days": BT_HOLD, "step_days": BT_STEP, "start": df["date"].min(), "end": df["date"].max(),
           "dates": df["date"].nunique(), "stocks": df["ticker"].nunique(), "all": all_, "styles": {}}
    for style in STYLES:
        sel = df[df[style]]
        out["styles"][style] = summary(sel) if len(sel) else {"signals": 0}
    return out
