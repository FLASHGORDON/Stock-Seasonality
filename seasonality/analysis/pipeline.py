"""Orchestration: fetch fresh data and run every analysis for a stock or a ticker group."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from seasonality.analysis import seasonal as A
from seasonality.analysis import forecast as F
from seasonality.market import macro as M
from seasonality.market.prices import fetch_earnings_dates, fetch_prices
from seasonality.market.universe import (BENCHMARKS, MAG7, UK_BENCHMARK, Company, all_known, benchmark, group_tickers,
                                         is_uk, related_tickers)

log = logging.getLogger(__name__)


@dataclass
class MarketContext:
    prices: pd.DataFrame
    macro: pd.DataFrame
    regimes: pd.DataFrame
    regimes_daily: pd.DataFrame


@dataclass
class StockResult:
    company: Company
    prices: pd.Series
    state: dict
    grid: pd.DataFrame
    stats: pd.DataFrame
    best_months: list[str]
    worst_months: list[str]
    yearly: pd.DataFrame
    ytd: pd.DataFrame
    weeks: pd.DataFrame
    outlooks: list
    entry: pd.Series
    backtest: pd.DataFrame
    macro_table: pd.DataFrame
    macro_now: dict
    events: dict
    event_table: pd.DataFrame
    upcoming: list
    beta: float
    peers: pd.DataFrame
    context: MarketContext = field(repr=False)


def load_context(tickers: list[str], years: int) -> MarketContext:
    """Download prices for `tickers` + benchmarks + VIX, and the macro tables. Always fresh."""
    wanted = list(dict.fromkeys([*tickers, *BENCHMARKS, *([UK_BENCHMARK] if any(map(is_uk, tickers)) else []), "^VIX"]))
    log.info("Downloading %d tickers from Yahoo Finance...", len(wanted))
    prices = fetch_prices(wanted, years)
    vix = prices.pop("^VIX") if "^VIX" in prices else None
    log.info("Downloading CPI, rates and jobs data from FRED...")
    macro = M.fetch_macro(vix)
    regimes = M.regimes(macro)
    return MarketContext(prices, macro, regimes, F.daily_regimes(regimes, prices.index))


def bench_returns(ctx: MarketContext, ticker: str) -> pd.Series | None:
    """Monthly returns of the market this stock is compared with: the S&P 500, or the FTSE 100 for London."""
    b = benchmark(ticker)[0]
    return A.monthly_returns(ctx.prices[b].dropna()) if b in ctx.prices else None


def macro_snapshot(ctx: MarketContext) -> dict:
    m = ctx.macro
    snap = {}
    for col, label in (("cpi_yoy", "CPI inflation YoY"), ("core_yoy", "Core CPI YoY"), ("fed_funds", "Fed funds rate"),
                       ("unrate", "Unemployment rate"), ("y10", "10-year Treasury"), ("curve", "10y-2y spread"),
                       ("vix", "VIX (month avg)")):
        if col in m and m[col].notna().any():
            s = m[col].dropna()
            snap[label] = f"{s.iloc[-1]:.2f}{'' if col == 'vix' else '%'}"
    measured = ctx.regimes[ctx.regimes.index < pd.Timestamp.today().normalize()].dropna(how="all")
    if len(measured):
        snap["Regimes measured at"] = f"{measured.index[-1]:%b %d, %Y} month end"
        for col, v in measured.iloc[-1].dropna().items():
            snap[f"Regime: {col}"] = v
    return snap


def peer_table(ctx: MarketContext, tickers: list[str]) -> pd.DataFrame:
    """Quick seasonal + outlook snapshot for each ticker."""
    this_m, next_m = pd.Timestamp.today().month, pd.Timestamp.today().month % 12 + 1
    names = all_known()
    rows = []
    for t in tickers:
        if t not in ctx.prices:
            continue
        p = ctx.prices[t].dropna()
        if len(p) < 260:
            continue
        stats = A.month_stats(A.monthly_returns(p))
        st = A.current_state(p)
        o20 = next((o for o in F.outlook(p, ctx.regimes_daily, horizons=(20,))), None)
        rows.append({
            "ticker": t, "name": names.get(t, (t,))[0],
            "ytd": st["ret_ytd"], "1m": st["ret_1m"],
            "this_month_avg": stats.iloc[this_m - 1]["mean"], "this_month_win": stats.iloc[this_m - 1]["win_rate"],
            "next_month_avg": stats.iloc[next_m - 1]["mean"],
            "best_month": stats["score"].idxmax(),
            "above_200dma": st["price"] > st["ma200"],
            "outlook_20d": o20.expected_pct if o20 else np.nan,
            "prob_up_20d": o20.prob_up if o20 else np.nan,
            "signal_20d": o20.signal if o20 else "",
        })
    return pd.DataFrame(rows).set_index("ticker") if rows else pd.DataFrame()


def analyze_stock(company: Company, years: int = 5, run_backtest: bool = True) -> StockResult:
    t = company.ticker
    peers = related_tickers(t, company.sector)
    ctx = load_context([t, *peers], years)
    if t not in ctx.prices or ctx.prices[t].dropna().size < 260:
        raise ValueError(f"Not enough price history for {t} (need at least ~1 year).")
    p = ctx.prices[t].dropna()
    mret = A.monthly_returns(p)
    bench_m = bench_returns(ctx, t)
    stats = A.month_stats(mret, bench_m)
    best, worst = A.best_and_worst_months(stats)

    log.info("Fetching earnings and event dates...")
    events = M.event_calendar(fetch_earnings_dates(t), M.cpi_release_dates())
    outlooks = F.outlook(p, ctx.regimes_daily)
    log.info("Running walk-forward backtest...")
    bt = F.backtest(p, ctx.regimes_daily) if run_backtest else pd.DataFrame()

    return StockResult(
        company=company, prices=p, state=A.current_state(p),
        grid=A.seasonality_grid(mret), stats=stats, best_months=best, worst_months=worst,
        yearly=A.yearly_view(p), ytd=A.ytd_paths(p), weeks=A.week_of_month_stats(p),
        outlooks=outlooks, entry=F.entry_curve(p), backtest=bt,
        macro_table=A.macro_conditioned(mret, ctx.regimes), macro_now=macro_snapshot(ctx),
        events=events, event_table=A.event_study(p, events), upcoming=M.upcoming_events(events),
        beta=A.beta(mret, bench_m) if bench_m is not None else np.nan,
        peers=peer_table(ctx, list(dict.fromkeys([t, *peers, UK_BENCHMARK, "SPY"] if is_uk(t) else [t, *MAG7, *peers, "SPY", "QQQ"]))),
        context=ctx,
    )


@dataclass
class ScanResult:
    group: str
    avg_grid: pd.DataFrame     # ticker x month average return
    win_grid: pd.DataFrame     # ticker x month win rate
    peers: pd.DataFrame
    macro_now: dict
    upcoming: list


def scan_group(group: str, years: int = 5) -> ScanResult:
    tickers = list(group_tickers(group))
    ctx = load_context(tickers, years)
    avg, win = {}, {}
    for t in tickers:
        if t in ctx.prices and ctx.prices[t].dropna().size >= 260:
            s = A.month_stats(A.monthly_returns(ctx.prices[t].dropna()))
            avg[t], win[t] = s["mean"], s["win_rate"]
    events = M.event_calendar(pd.DatetimeIndex([]), M.cpi_release_dates())
    return ScanResult(group, pd.DataFrame(avg).T, pd.DataFrame(win).T,
                      peer_table(ctx, [*tickers, *([UK_BENCHMARK, "SPY"] if group == "uk" else ["SPY", "QQQ"])]), macro_snapshot(ctx), M.upcoming_events(events))
