"""Turn an analysis into a plan for a bullish (buy/hold) or bearish (trim/hedge/short) strategy."""
from __future__ import annotations

import pandas as pd

from seasonality.analysis.seasonal import MONTHS
from seasonality.analysis.pipeline import StockResult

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


def score_checks(o20, s: dict, stats: pd.DataFrame, strategy: str,
                 month: int | None = None) -> tuple[list[dict], float]:
    """Score the 20-day outlook, trend, this month's seasonality and RSI for a strategy.

    Shared by the per-stock plan and the stock-picks ranking so both use the same rules.
    `month` (1-12) defaults to the current month; the picks backtest passes past months.
    """
    bull = strategy == "bullish"
    sign = 1 if bull else -1
    this_m = MONTHS[(month or pd.Timestamp.today().month) - 1]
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


# ---------------------------------------------------------------- buy the dip
# A pullback inside a long-term uptrend: still above the 200-day average, but 5-20% below its recent high.
# A stock below its 200-day average isn't a dip; it's a falling stock, and those tend to keep falling for weeks.
DIP_MIN, DIP_SOFT, DIP_MAX = 5.0, 3.0, 20.0   # % below the 3-month high
DIP_FAVORABLE = 2.5


MARGIN_DROP = 5.0  # operating margin points lost vs a year ago that count as "the business got worse"


def fundamentals_check(fund: dict | None) -> tuple[float, str, bool]:
    """(score, detail, veto) from sec_data.fundamentals(). veto = a red-flag 8-K: never call it a dip."""
    if not fund or fund.get("status") != "ok":
        return 0, "not checked: " + ((fund or {}).get("note") or "SEC filings not loaded"), False
    if fund.get("red_flags"):
        f = fund["red_flags"][0]
        return -2, f"8-K item {f['flag']} filed {f['filed']}: wait until it's understood", True
    rev, eps = fund.get("revenue_yoy"), fund.get("eps_yoy") if fund.get("eps_yoy") is not None else fund.get("net_income_yoy")
    om, om0 = fund.get("operating_margin"), fund.get("operating_margin_year_ago")
    when = f"quarter to {fund['period_end']}" if fund.get("period_end") else "latest quarter"
    parts = []
    if rev is not None:
        parts.append(f"revenue {rev:+.1f}%")
    if eps is not None:
        parts.append(f"EPS {eps:+.1f}%")
    if om is not None:
        parts.append(f"operating margin {om:.1f}%" + (f" ({om - om0:+.1f} pts)" if om0 is not None else ""))
    detail = f"{when} vs a year earlier: " + (", ".join(parts) if parts else "no comparable numbers")
    if rev is None and eps is None:
        return 0, detail, False
    if om is not None and om0 is not None and om0 - om > MARGIN_DROP:
        return -1, detail + " — margins fell sharply; the drop may be deserved", False
    if (rev is not None and rev < 0) and (eps is None or eps < 0):
        return -1, detail + " — shrinking; the drop may be deserved", False
    if rev is not None and rev >= 0:
        return 0.5, detail + " — the business is still growing", False
    return 0, detail, False


def dip_checks(s: dict, stats: pd.DataFrame, month: int | None = None,
               fund: dict | None = None) -> tuple[list[dict], float, str]:
    """Score a stock for buying the dip. Returns (checks, score, tone).

    Long-term trend +1 / -1, pullback depth +1 (5-20% off the 3-month high, +0.5 for 3-5%, -0.5 past 20%),
    RSI +1 at 30 or below, +0.5 at 40 or below, -0.5 at 70 or above, and this month's seasonality +1 / -1.
    Favorable needs the uptrend, a pullback of at least 5% and a score of 2.5 or more (so RSI or seasonality
    has to agree too). Anything below its 200-day average is Unfavorable.

    With `fund` (sec_data.fundamentals) a fifth check reads the company's SEC filings: a red-flag 8-K makes it
    Unfavorable, a shrinking business (or a margin collapse) stops it being Favorable, growth adds 0.5.
    Currencies, commodities, ETFs and missing SEC access leave the verdict as the price checks set it.
    """
    this_m = MONTHS[(month or pd.Timestamp.today().month) - 1]
    checks = []

    def check(label: str, score: float, detail: str):
        checks.append({"label": label, "score": score, "detail": detail})

    above = s["price"] > s["ma200"]
    check("Long-term trend", 1 if above else -1,
          f"{'above' if above else 'below'} its 200-day average ({(s['price'] / s['ma200'] - 1) * 100:+.1f}%)"
          + ("" if above else ": a falling stock, not a dip"))
    off = -s["off_3m_high"]
    depth = (1 if DIP_MIN <= off <= DIP_MAX else 0.5 if DIP_SOFT <= off < DIP_MIN else -0.5 if off > DIP_MAX else 0)
    check("Pullback", depth, f"{off:.1f}% below its 3-month high — " + (
        "a real dip" if depth == 1 else "a small dip" if depth == 0.5 else
        "a deep drop; something may have changed" if depth < 0 else "no dip yet"))
    rsi = s["rsi14"]
    rsi_score = 1 if rsi <= 30 else 0.5 if rsi <= 40 else -0.5 if rsi >= 70 else 0
    check("Momentum (RSI)", rsi_score, f"RSI {rsi:.0f} — " + (
        "oversold" if rsi <= 30 else "weak, near oversold" if rsi <= 40 else "overbought" if rsi >= 70 else "neutral"))
    view = stats.loc[this_m, "view"]
    check(f"{this_m} seasonality", {"Bullish": 1, "Bearish": -1}.get(view, 0),
          f"{view}: avg {stats.loc[this_m, 'mean']:+.1f}%, up {stats.loc[this_m, 'win_rate']:.0f}% of years")
    price_score = sum(c["score"] for c in checks)
    tone = ("bad" if not above else
            "good" if off >= DIP_MIN and depth > 0 and price_score >= DIP_FAVORABLE else "mixed")
    if fund is not None:
        fscore, fdetail, veto = fundamentals_check(fund)
        check("Fundamentals (SEC)", fscore, fdetail)
        if veto:
            tone = "bad"
        elif fscore < 0 and tone == "good":
            tone = "mixed"
    return checks, sum(c["score"] for c in checks), tone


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
