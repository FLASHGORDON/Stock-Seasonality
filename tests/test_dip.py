import numpy as np
import pandas as pd
import pytest

from seasonality.analysis import seasonal as A
from seasonality.strategies import picks as P
from seasonality.analysis.strategy import dip_checks

MONTH = 3  # score as of March


def _stats(view: str = "Mixed") -> pd.DataFrame:
    stats = pd.DataFrame({"mean": 0.5, "win_rate": 50.0, "view": "Mixed"}, index=A.MONTHS)
    stats.loc["Mar", "view"] = view
    return stats


def _state(price=100.0, ma200=90.0, off=-8.0, rsi=45.0) -> dict:
    return {"price": price, "ma200": ma200, "off_3m_high": off, "rsi14": rsi, "trend": "Uptrend"}


def test_pullback_in_uptrend_with_oversold_rsi_is_favorable():
    checks, score, tone = dip_checks(_state(rsi=28), _stats(), MONTH)
    assert tone == "good" and score == 3  # trend 1 + pullback 1 + RSI 1 + month 0
    assert [c["label"] for c in checks] == ["Long-term trend", "Pullback", "Momentum (RSI)", "Mar seasonality"]


def test_falling_stock_is_never_a_dip():
    _, score, tone = dip_checks(_state(price=80, ma200=90, off=-15, rsi=20), _stats("Bullish"), MONTH)
    assert tone == "bad"


def test_no_pullback_is_not_favorable_even_with_everything_else():
    _, score, tone = dip_checks(_state(off=-1, rsi=29), _stats("Bullish"), MONTH)
    assert score == 3 and tone == "mixed"  # needs at least a 5% dip


def test_pullback_alone_is_not_enough():
    _, score, tone = dip_checks(_state(off=-8, rsi=50), _stats(), MONTH)
    assert score == 2 and tone == "mixed"  # RSI or seasonality has to agree


def test_very_deep_drop_is_penalised():
    _, _, tone = dip_checks(_state(off=-30, rsi=25), _stats("Bullish"), MONTH)
    assert tone == "mixed"


def test_ranked_dip_puts_favorable_dips_first():
    def row(t, strength, dip_tone, dip_score):
        return {"ticker": t, "score": strength, "tone": "good", "checks": [], "expected_20d": 1.0, "prob_up_20d": 55,
                "dip": {"score": dip_score, "tone": dip_tone, "checks": []}}
    r = P.PicksResult([row("UP", 3, "mixed", 3.5), row("DIP", 0, "good", 2.5), row("FALL", -2, "bad", -1)], {}, {})
    assert [x["ticker"] for x in P.ranked(r, "strength")] == ["UP", "DIP", "FALL"]
    dips = P.ranked(r, "dip")
    assert [x["ticker"] for x in dips] == ["DIP", "UP", "FALL"]
    assert dips[0]["tone"] == "good" and dips[0]["score"] == 2.5  # the dip verdict is at the top level


@pytest.fixture
def long_prices():
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2019-01-01", periods=1300)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(idx)))), idx)


def test_backtest_uses_only_past_data(long_prices):
    """Changing prices after a signal date must not change that date's verdicts, only its measured return."""
    dates = P.signal_dates(long_prices.index)
    rows = P.backtest_ticker(long_prices, None, None, dates)
    assert len(rows) == len(dates)
    cut = rows[len(rows) // 2]["date"]
    shocked = long_prices.copy()
    shocked[shocked.index > cut] *= 0.5  # crash everything after the cut
    rows2 = P.backtest_ticker(shocked, None, None, dates)
    for a, b in zip(rows, rows2):
        if a["date"] <= cut:
            assert (a["strength"], a["dip"]) == (b["strength"], b["dip"])
    i = long_prices.index.get_loc(rows[0]["date"])
    assert rows[0]["fwd"] == pytest.approx((long_prices.iloc[i + P.BT_HOLD] / long_prices.iloc[i] - 1) * 100)
