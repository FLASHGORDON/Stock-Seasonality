"""Turn an analysis into a plan for a bullish (buy/hold) or bearish (trim/hedge/short) strategy."""
from __future__ import annotations

import pandas as pd

from .analysis import MONTHS
from .pipeline import StockResult

STRATEGIES = ("bullish", "bearish")


def _windows(entry: pd.Series, best: bool, n: int = 3, gap_days: int = 10) -> list[dict]:
    """Up to n dates with the strongest (best=True) or weakest past 20-day returns, spaced apart."""
    e = entry.dropna().sort_values(ascending=not best)
    picks = []
    for d, v in e.items():
        if (best and v <= 0) or (not best and v >= 0):
            break
        if all(abs((d - p).days) >= gap_days for p, _ in picks):
            picks.append((d, v))
        if len(picks) == n:
            break
    return [{"date": d, "avg_return": v} for d, v in sorted(picks)]


def score_checks(o20, s: dict, stats: pd.DataFrame, strategy: str) -> tuple[list[dict], float]:
    """Score the 20-day outlook, trend, this month's seasonality and RSI for a strategy.

    Shared by the per-stock plan and the stock-picks ranking so both use the same rules.
    """
    bull = strategy == "bullish"
    sign = 1 if bull else -1
    this_m = MONTHS[pd.Timestamp.today().month - 1]
    month_view = stats.loc[this_m, "view"]
    uptrend, downtrend = s["trend"].startswith("Uptrend"), s["trend"].startswith("Downtrend")

    checks = []

    def check(label: str, score: float, detail: str):
        checks.append({"label": label, "score": score, "detail": detail})

    sig = o20.signal if o20 else "Neutral"
    check("20-day outlook", sign * {"Bullish": 1, "Bearish": -1}.get(sig, 0),
          f"{sig} ({o20.expected_pct:+.1f}%, {o20.prob_up if bull else 100 - o20.prob_up:.0f}% chance "
          f"{'up' if bull else 'down'})" if o20 else "Not available")
    check("Trend", sign * (1 if uptrend else -1 if downtrend else 0), s["trend"])
    check(f"{this_m} seasonality", sign * {"Bullish": 1, "Bearish": -1}.get(month_view, 0),
          f"{month_view}: avg {stats.loc[this_m, 'mean']:+.1f}%, up {stats.loc[this_m, 'win_rate']:.0f}% of years")
    rsi = s["rsi14"]
    rsi_score = 0.5 if rsi < 30 else -0.5 if rsi > 70 else 0
    check("Momentum (RSI)", sign * rsi_score,
          f"RSI {rsi:.0f} — " + ("oversold, bounces are common" if rsi < 30 else
                                 "overbought, pullbacks are common" if rsi > 70 else "neutral"))
    return checks, sum(c["score"] for c in checks)


def tone_of(score: float) -> str:
    """good = favorable (score >= 2), bad = unfavorable (score <= -1), otherwise mixed."""
    return "good" if score >= 2 else "bad" if score <= -1 else "mixed"


VERDICTS = {
    "bullish": {"good": "Favorable — conditions support buying now.",
                "bad": "Unfavorable — wait for the trend or seasonality to turn.",
                "mixed": "Mixed — no strong edge; scale in over a few weeks."},
    "bearish": {"good": "Favorable — conditions support trimming, hedging or shorting.",
                "bad": "Unfavorable — trend and seasonality are against a bearish bet.",
                "mixed": "Mixed — consider a partial hedge rather than a full short."},
}


def plan(r: StockResult, strategy: str) -> dict:
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    bull = strategy == "bullish"
    o20 = next((x for x in r.outlooks if x.horizon == 20), None)
    checks, score = score_checks(o20, r.state, r.stats, strategy)
    tone = tone_of(score)
    verdict = VERDICTS[strategy][tone]

    targets = []
    for x in r.outlooks:
        if bull:
            targets.append({"horizon": x.horizon, "target": x.target_price, "best_case": x.high_price,
                            "risk_level": x.low_price, "chance": x.prob_up})
        else:
            targets.append({"horizon": x.horizon, "target": x.target_price, "best_case": x.low_price,
                            "risk_level": x.high_price, "chance": 100 - x.prob_up})

    view = "Bullish" if bull else "Bearish"
    return {
        "strategy": strategy,
        "verdict": verdict,
        "tone": tone,
        "score": score,
        "checks": checks,
        "windows": _windows(r.entry, best=bull),
        "windows_label": ("Best entry dates — historically strongest 20-day stretches ahead" if bull else
                          "Weakest stretches ahead — historically best times to trim or hedge"),
        "favorable_months": [m for m in r.stats.index if r.stats.loc[m, "view"] == view],
        "avoid_months": [m for m in r.stats.index if r.stats.loc[m, "view"] == ("Bearish" if bull else "Bullish")],
        "targets": targets,
        "target_labels": (["Expected", "Upside (90th pct)", "Risk level (10th pct)", "Chance up"] if bull else
                          ["Expected", "Downside (10th pct)", "Invalidation (90th pct)", "Chance down"]),
    }
