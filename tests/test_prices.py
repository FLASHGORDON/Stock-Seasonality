"""Incremental price downloads and the numpy seasonal lookup (offline)."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from seasonality.analysis import forecast as F
from seasonality.market import prices as PR


def _series(start, n, base=100.0):
    idx = pd.bdate_range(start, periods=n)
    return pd.Series(base * np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.01, n))), index=idx)


def test_splice_rescales_history_for_a_dividend():
    old = _series("2024-01-01", 300)
    ex = old.index[-3]
    new = old.iloc[-8:].copy()
    new[new.index < ex] *= 0.98          # Yahoo re-adjusts the days before the ex-date
    new = pd.concat([new, pd.Series([new.iloc[-1] * 1.01], index=[new.index[-1] + pd.offsets.BDay()])])
    out = PR._splice(old, new)
    assert out.index.is_monotonic_increasing and not out.index.duplicated().any()
    assert out.iloc[-1] == new.iloc[-1] and len(out) == len(old) + 1
    assert out.iloc[0] == pytest.approx(old.iloc[0] * 0.98)       # whole history moved by the same factor
    daily = np.log(out).diff().dropna()
    assert np.allclose(daily.iloc[:-10], np.log(old).diff().dropna().iloc[:len(daily) - 10])  # returns unchanged


def test_splice_without_overlap_asks_for_a_full_download():
    old = _series("2024-01-01", 100)
    assert PR._splice(old, _series("2025-06-01", 5)) is None


def test_fetch_prices_downloads_history_once_then_recent_bars(tmp_path, monkeypatch):
    monkeypatch.setattr(PR, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(PR, "_hist", {})
    monkeypatch.setattr(PR, "_full_from", {})
    today = date.today()
    history = _series(today - timedelta(days=int(365.25 * 2) + 7), 530)
    history = history[history.index.date <= today]
    calls = []

    def fake_download(tickers, start):
        calls.append(start)
        return pd.DataFrame({t: history[history.index >= pd.Timestamp(start)] for t in tickers})

    monkeypatch.setattr(PR, "_download", fake_download)
    a = PR.fetch_prices(["AAA"], years=2)
    b = PR.fetch_prices(["AAA"], years=2)
    assert len(calls) == 2 and calls[1] == today - timedelta(days=PR.RECENT_DAYS)   # second call: recent bars only
    pd.testing.assert_series_equal(a["AAA"], b["AAA"])


def test_seasonal_lookup_is_independent_of_the_index_unit():
    s = _series("2019-01-01", 1500)
    fwd = F._forward(np.log(s), 20).dropna()
    asof = s.index[-1]
    ns, n1 = F._seasonal_sample(fwd, asof)
    sec = fwd.copy()
    sec.index = sec.index.as_unit("s")     # what yfinance returns
    s2, n2 = F._seasonal_sample(sec, asof)
    assert n1 == n2 >= 4 and np.allclose(ns, s2)
