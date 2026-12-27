"""Seasonality, year-over-year bull/bear view, trend state, macro and event analysis."""
from __future__ import annotations

import numpy as np
import pandas as pd

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def monthly_returns(prices: pd.Series) -> pd.Series:
    """Month-over-month % returns, indexed by month end. The first (partial) month is dropped;
    the current month is kept as month-to-date."""
    m = prices.resample("ME").last()
    return (m.pct_change(fill_method=None) * 100).dropna()


def _complete(mret: pd.Series) -> pd.Series:
    """Drop the in-progress current month so it doesn't skew seasonal stats."""
    return mret[mret.index < pd.Timestamp.today().normalize()]


def seasonality_grid(mret: pd.Series) -> pd.DataFrame:
    """Year x month table of monthly % returns (current month is month-to-date)."""
    df = pd.DataFrame({"year": mret.index.year, "month": mret.index.month, "ret": mret.values})
    grid = df.pivot(index="year", columns="month", values="ret").reindex(columns=range(1, 13))
    grid.columns = MONTHS
    return grid


def month_stats(mret: pd.Series, bench_mret: pd.Series | None = None) -> pd.DataFrame:
    """Per calendar month: mean, median, win rate, spread, and a bull/bear label."""
    mret = _complete(mret)
    g = mret.groupby(mret.index.month)
    stats = pd.DataFrame({
        "mean": g.mean(),
        "median": g.median(),
        "win_rate": g.apply(lambda s: (s > 0).mean() * 100),
        "std": g.std(),
        "best": g.max(),
        "worst": g.min(),
        "years": g.count(),
    }).reindex(range(1, 13))
    if bench_mret is not None:
        excess = (mret - _complete(bench_mret).reindex(mret.index)).dropna()
        stats["vs_market"] = excess.groupby(excess.index.month).mean()
    # Blend mean and median so one outlier year can't dominate the ranking.
    stats["score"] = (stats["mean"] + stats["median"]) / 2
    stats["view"] = np.select(
        [(stats["win_rate"] >= 60) & (stats["score"] > 0), (stats["win_rate"] <= 40) & (stats["score"] < 0)],
        ["Bullish", "Bearish"], "Mixed")
    stats.index = MONTHS
    return stats


def best_and_worst_months(stats: pd.DataFrame, n: int = 3) -> tuple[list[str], list[str]]:
    ranked = stats.sort_values(["score", "win_rate"], ascending=False)
    return list(ranked.index[:n]), list(ranked.index[::-1][:n])


def max_drawdown(prices: pd.Series) -> float:
    return float((prices / prices.cummax() - 1).min() * 100)


def yearly_view(prices: pd.Series) -> pd.DataFrame:
    """Calendar-year bull/bear view: return, drawdown, up months, time above 200-day average."""
    ma200 = prices.rolling(200, min_periods=150).mean()
    mret = monthly_returns(prices)
    rows = []
    for year, p in prices.groupby(prices.index.year):
        # Use the prior year's last close as the base so each year's return is complete.
        prev = prices[prices.index.year < year]
        base = prev.iloc[-1] if len(prev) else p.iloc[0]
        ret = (p.iloc[-1] / base - 1) * 100
        months = mret[mret.index.year == year]
        above = (p > ma200.reindex(p.index)).where(ma200.reindex(p.index).notna())
        partial = not len(prev) or year == pd.Timestamp.today().year
        rows.append({
            "year": f"{year}{' (partial)' if partial else ''}",
            "return": ret,
            "max_drawdown": max_drawdown(pd.concat([pd.Series([base]), p])),
            "up_months": f"{int((months > 0).sum())}/{len(months)}",
            "pct_above_200dma": above.mean() * 100 if above.notna().any() else np.nan,
            "best_month": MONTHS[months.idxmax().month - 1] if len(months) else "",
            "worst_month": MONTHS[months.idxmin().month - 1] if len(months) else "",
            "view": "–" if not len(prev) else "Bull" if ret >= 10 else "Bear" if ret <= -10 else "Sideways",
        })
    return pd.DataFrame(rows).set_index("year")


def ytd_paths(prices: pd.Series) -> pd.DataFrame:
    """Cumulative % return through each year, indexed by trading day of year."""
    paths = {}
    for year, p in prices.groupby(prices.index.year):
        prev = prices[prices.index.year < year]
        base = prev.iloc[-1] if len(prev) else p.iloc[0]
        s = (p / base - 1) * 100
        s.index = s.index.dayofyear
        paths[year] = s
    return pd.DataFrame(paths)


def ytd_average(paths: pd.DataFrame) -> pd.Series:
    """Average path of the completed past years, on a common day-of-year grid."""
    past = paths.drop(columns=paths.columns.max())
    full = past.loc[:, past.count() > 200].reindex(range(1, 367)).ffill()
    return full.mean(axis=1).dropna().rolling(5, min_periods=1).mean()


def rsi_series(prices: pd.Series, n: int = 14) -> pd.Series:
    """RSI for every day; each value uses only prices up to that day."""
    d = prices.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = -d.clip(upper=0).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / down)


def rsi(prices: pd.Series, n: int = 14) -> float:
    return float(rsi_series(prices, n).iloc[-1])


def current_state(prices: pd.Series) -> dict:
    p = prices.dropna()
    last = p.iloc[-1]
    ma50, ma200 = p.rolling(50).mean().iloc[-1], p.rolling(200).mean().iloc[-1]
    daily = np.log(p).diff()

    def ret(days):
        return (last / p.iloc[-days - 1] - 1) * 100 if len(p) > days else np.nan

    ytd_base = p[p.index.year < p.index[-1].year]
    if last > ma200 and ma50 > ma200:
        trend = "Uptrend (price and 50-day above 200-day)"
    elif last < ma200 and ma50 < ma200:
        trend = "Downtrend (price and 50-day below 200-day)"
    else:
        trend = "Transition (mixed moving-average signals)"
    return {
        "date": p.index[-1],
        "price": last,
        "ma50": ma50,
        "ma200": ma200,
        "rsi14": rsi(p),
        "ret_1m": ret(21),
        "ret_3m": ret(63),
        "ret_ytd": (last / ytd_base.iloc[-1] - 1) * 100 if len(ytd_base) else np.nan,
        "off_52w_high": (last / p.iloc[-252:].max() - 1) * 100,
        "off_3m_high": (last / p.iloc[-63:].max() - 1) * 100,
        "vol_20d": daily.iloc[-20:].std() * np.sqrt(252) * 100,
        "trend": trend,
    }


def week_of_month_stats(prices: pd.Series) -> pd.DataFrame:
    """Average daily return by trading week of the month (turn-of-month effect)."""
    r = prices.pct_change(fill_method=None).dropna() * 100
    tdom = r.groupby([r.index.year, r.index.month]).cumcount()
    week = (tdom // 5 + 1).clip(upper=4)
    g = r.groupby(week.values)
    out = pd.DataFrame({"avg_daily_return": g.mean(), "win_rate": g.apply(lambda s: (s > 0).mean() * 100)})
    out.index = ["Days 1-5", "Days 6-10", "Days 11-15", "Days 16+"]
    return out


def macro_conditioned(mret: pd.Series, regimes: pd.DataFrame) -> pd.DataFrame:
    """Average next-month return under each macro regime label known at the prior month end."""
    mret = _complete(mret)
    prior = regimes.shift(1).reindex(mret.index)
    rows = []
    for col in prior.columns:
        for label, s in mret.groupby(prior[col]):
            rows.append({"factor": col, "regime": label, "avg_month": s.mean(),
                         "win_rate": (s > 0).mean() * 100, "months": len(s)})
    return pd.DataFrame(rows)


def beta(mret: pd.Series, bench_mret: pd.Series) -> float:
    df = pd.concat([mret, bench_mret], axis=1).dropna()
    if len(df) < 12:
        return np.nan
    return float(df.cov().iloc[0, 1] / df.iloc[:, 1].var())


def event_study(prices: pd.Series, events: dict[str, pd.DatetimeIndex]) -> pd.DataFrame:
    """Move from the close before an event to the close after it, vs a typical 2-day move."""
    p = prices.dropna()
    two_day = (p.shift(-1) / p.shift(1) - 1).dropna() * 100
    rows = []
    for name, dates in events.items():
        moves = []
        for d in dates:
            i = p.index.searchsorted(d)
            if 1 <= i < len(p) - 1:
                moves.append((p.iloc[i + 1] / p.iloc[i - 1] - 1) * 100)
        if moves:
            m = np.array(moves)
            rows.append({"event": name, "count": len(m), "avg_move": m.mean(), "avg_abs_move": np.abs(m).mean(),
                         "up_rate": (m > 0).mean() * 100, "typical_abs_2day": two_day.abs().mean()})
    return pd.DataFrame(rows)
