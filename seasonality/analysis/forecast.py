"""10/20/30 trading-day outlook built from historical analogs, plus a walk-forward backtest.

The outlook blends three conditional views of past forward returns:
  * seasonal - the same calendar window in earlier years
  * trend    - periods when price was on the same side of its 200-day average as now
  * macro    - periods with the same inflation / Fed / yield-curve / VIX regime as now
Each view is shrunk toward the stock's unconditional average in proportion to how little
data backs it, so thin samples can't produce extreme calls.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

HORIZONS = (10, 20, 30)
WEIGHTS = {"seasonal": 0.4, "trend": 0.3, "macro": 0.3}
SHRINK_K = 8          # pseudo-observations pulling each view toward the unconditional mean
SEASONAL_WINDOW = 3   # +/- trading days around the same calendar date in prior years


@dataclass
class Outlook:
    horizon: int
    expected_pct: float
    prob_up: float
    low_pct: float     # 10th percentile
    high_pct: float    # 90th percentile
    target_price: float
    low_price: float
    high_price: float
    signal: str
    components: dict


def _forward(logp: pd.Series, h: int) -> pd.Series:
    return logp.shift(-h) - logp


def _shrunk(sample: pd.Series, n_eff: float, base_mu: float, base_p: float) -> tuple[float, float, float]:
    if sample.empty or n_eff <= 0:
        return base_mu, base_p, 0.0
    w = n_eff / (n_eff + SHRINK_K)
    return w * sample.mean() + (1 - w) * base_mu, w * (sample > 0).mean() + (1 - w) * base_p, n_eff


_DAY_NS = 86_400 * 10**9


def _seasonal_arrays(fwd: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(dates as int64 ns, values, the distinct years) of the non-missing forward returns: built once per series,
    so each date's lookup below is plain numpy instead of pandas indexing."""
    f = fwd.dropna()
    ns = f.index.as_unit("ns").asi8  # pandas may store s or us; Timestamp.value below is always ns
    return ns, f.to_numpy(dtype=float), np.unique(f.index.year)


def _seasonal_values(ns: np.ndarray, vals: np.ndarray, years: np.ndarray, asof: pd.Timestamp) -> tuple[np.ndarray, int]:
    """Forward returns from +/- SEASONAL_WINDOW trading days around `asof`'s calendar date in each earlier year."""
    picks, n = [], 0
    for year in years:
        if year >= asof.year:
            continue
        try:
            anchor = asof.replace(year=int(year)).value
        except ValueError:  # Feb 29
            anchor = asof.replace(year=int(year), day=28).value
        i = int(np.searchsorted(ns, anchor))  # first date on or after the anchor
        if i >= len(ns) or (ns[i] - anchor) // _DAY_NS > 5:
            continue
        picks.append(vals[max(i - SEASONAL_WINDOW, 0):i + SEASONAL_WINDOW + 1])
        n += 1
    return (np.concatenate(picks) if picks else np.empty(0)), n


def _seasonal_sample(fwd: pd.Series, asof: pd.Timestamp) -> tuple[pd.Series, int]:
    vals, n = _seasonal_values(*_seasonal_arrays(fwd), asof)
    return pd.Series(vals, dtype=float), n


def outlook(prices: pd.Series, regimes_daily: pd.DataFrame | None = None,
            horizons=HORIZONS, asof: pd.Timestamp | None = None) -> list[Outlook]:
    """Outlook for each horizon using only data up to `asof` (default: latest)."""
    p = prices.dropna()
    if asof is not None:
        p = p[p.index <= asof]
    asof = p.index[-1]
    logp = np.log(p)
    daily = logp.diff().dropna()
    ma200 = p.rolling(200, min_periods=150).mean()
    above = (p > ma200).where(ma200.notna())
    sigma_d = 0.5 * daily.iloc[-20:].std() + 0.5 * daily.std()  # blend current and long-run vol

    regimes_now = None
    if regimes_daily is not None and not regimes_daily.empty:
        r = regimes_daily[regimes_daily.index <= asof]
        regimes_now = r.iloc[-1] if len(r) else None

    out = []
    for h in horizons:
        fwd = _forward(logp, h).dropna()
        if len(fwd) < 60:
            continue
        base_mu, base_p = fwd.mean(), (fwd > 0).mean()

        seas, n_years = _seasonal_sample(fwd, asof)
        comp = {"seasonal": _shrunk(seas, n_years, base_mu, base_p)}

        if pd.notna(above.iloc[-1]):
            same = fwd[above.reindex(fwd.index) == above.iloc[-1]]
            comp["trend"] = _shrunk(same, len(same) / h, base_mu, base_p)

        if regimes_now is not None:
            rd = regimes_daily.reindex(fwd.index)
            views = []
            for col, label in regimes_now.dropna().items():
                same = fwd[rd[col] == label]
                views.append(_shrunk(same, len(same) / h, base_mu, base_p))
            if views:
                comp["macro"] = tuple(np.mean([v[i] for v in views]) for i in range(3))

        total_w = sum(WEIGHTS[k] for k in comp)
        mu = sum(WEIGHTS[k] * v[0] for k, v in comp.items()) / total_w
        pu = sum(WEIGHTS[k] * v[1] for k, v in comp.items()) / total_w
        sig_h = sigma_d * np.sqrt(h)
        lo, hi = mu - 1.2816 * sig_h, mu + 1.2816 * sig_h
        if mu > 0.2 * sig_h and pu >= 0.55:
            signal = "Bullish"
        elif mu < -0.2 * sig_h and pu <= 0.45:
            signal = "Bearish"
        else:
            signal = "Neutral"
        last = p.iloc[-1]
        out.append(Outlook(
            horizon=h, expected_pct=(np.exp(mu) - 1) * 100, prob_up=pu * 100,
            low_pct=(np.exp(lo) - 1) * 100, high_pct=(np.exp(hi) - 1) * 100,
            target_price=last * np.exp(mu), low_price=last * np.exp(lo), high_price=last * np.exp(hi),
            signal=signal,
            components={k: {"expected_pct": (np.exp(v[0]) - 1) * 100, "prob_up": v[1] * 100, "n_eff": v[2]}
                        for k, v in comp.items()},
        ))
    return out


def daily_regimes(regimes_monthly: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Spread month-end regime labels over the following month's trading days."""
    if regimes_monthly is None or regimes_monthly.empty:
        return pd.DataFrame(index=index)
    return regimes_monthly.reindex(regimes_monthly.index.union(index)).ffill().reindex(index)


def backtest(prices: pd.Series, regimes_daily: pd.DataFrame | None = None,
             horizons=HORIZONS, step: int = 10, min_history: int = 504) -> pd.DataFrame:
    """Walk-forward check: re-run the outlook at past dates with only the data available then."""
    p = prices.dropna()
    rows = []
    for h in horizons:
        hits, calls, call_hits, ups, errs = 0, 0, 0, 0, []
        for i in range(min_history, len(p) - h, step):
            o = outlook(p.iloc[: i + 1], regimes_daily, horizons=(h,))
            if not o:
                continue
            o = o[0]
            actual = (p.iloc[i + h] / p.iloc[i] - 1) * 100
            hit = np.sign(o.expected_pct) == np.sign(actual)
            hits += hit
            ups += actual > 0
            errs.append(abs(o.expected_pct - actual))
            if o.signal != "Neutral":
                calls += 1
                call_hits += (o.signal == "Bullish") == (actual > 0)
        n = len(errs)
        if n:
            rows.append({"horizon": f"{h} days", "tests": n, "direction_hit_rate": hits / n * 100,
                         "always_up_hit_rate": ups / n * 100,
                         "signal_calls": calls, "signal_hit_rate": call_hits / calls * 100 if calls else np.nan,
                         "mean_abs_error_pct": float(np.mean(errs))})
    return pd.DataFrame(rows)


def entry_curve(prices: pd.Series, days_ahead: int = 90, hold: int = 20) -> pd.Series:
    """Average past `hold`-day return when entering on each upcoming calendar date.

    For each business day in the next `days_ahead` days, look up the same calendar date in
    prior years and average the forward return. Lightly smoothed; higher = historically
    better entry.
    """
    p = prices.dropna()
    fwd = (np.exp(_forward(np.log(p), hold)) - 1).dropna() * 100
    future = pd.bdate_range(p.index[-1] + pd.Timedelta(days=1), periods=int(days_ahead * 5 / 7))
    arrays = _seasonal_arrays(fwd)  # once, not once per future date
    vals = {}
    for d in future:
        sample, _ = _seasonal_values(*arrays, d)
        vals[d] = sample.mean() if len(sample) else np.nan
    return pd.Series(vals).rolling(5, center=True, min_periods=1).mean()
