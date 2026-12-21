"""The opportunity score. Pure rules over an evidence bundle (see evidence.py), so it's cheap and testable.

A stock is a case when one pick style (Buy strength or Buy the dip) calls it Favorable, nothing in its recent 8-K
filings is a red flag, and the other evidence (outlook, analysts, growth, balance sheet) adds up to QUALIFY or more.
"""
from __future__ import annotations

import hashlib
import json
import math

QUALIFY = 5.0           # points needed to present a case: on a typical day only a handful of ~90 stocks reach it
TONE_POINTS = {"good": 2.0, "mixed": 1.0, "bad": 0.0}
STYLE_NAMES = {"strength": "Buy strength", "dip": "Buy the dip"}
EARNINGS_SOON = 10      # days: results this close are a risk worth naming
SMALL_CAP = 10e9


def _num(x) -> float | None:
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _money(x: float) -> str:
    a = abs(x)
    s = f"{a / 1e12:.1f}T" if a >= 1e12 else f"{a / 1e9:.1f}B" if a >= 1e9 else f"{a / 1e6:.0f}M"
    return ("-" if x < 0 else "") + "$" + s


def style_of(signals: dict) -> str:
    """The style that likes the stock more: a Favorable dip beats Favorable strength (it's the rarer signal)."""
    s, d = signals["strength"]["tone"], signals["dip"]["tone"]
    if d == "good":
        return "dip"
    if s == "good":
        return "strength"
    return "dip" if TONE_POINTS[d] > TONE_POINTS[s] else "strength"


def assess(ev: dict) -> dict:
    """{qualifies, score, style, reasons, risks, veto}. reasons/risks are short plain-English lines."""
    sig, co, bal, gr, sec = ev["signals"], ev.get("company") or {}, ev.get("balance") or {}, ev.get("growth") or {}, \
        ev.get("sec") or {}
    style = style_of(sig)
    tone = sig[style]["tone"]
    score = TONE_POINTS[tone]
    reasons: list[str] = [f"{STYLE_NAMES[style]}: {'Favorable' if tone == 'good' else 'Mixed' if tone == 'mixed' else 'Unfavorable'}"
                          f" (score {sig[style]['score']:+.1f})"]
    risks: list[str] = []

    def add(points: float, line: str) -> None:
        nonlocal score
        score += points
        (reasons if points > 0 else risks).append(line)

    # SEC red flags veto the case outright
    flags = sec.get("red_flags") or []
    veto = f"8-K {flags[0]['flag']} filed {flags[0]['filed']}" if flags else None

    # our own 20-day outlook
    pu, exp = _num(sig.get("prob_up_20d")), _num(sig.get("expected_20d"))
    if pu is not None and pu >= 60:
        add(1, f"{pu:.0f}% chance of a gain over 20 trading days in our outlook")
    elif pu is not None and pu >= 55:
        add(0.5, f"{pu:.0f}% chance of a gain over 20 trading days in our outlook")
    if exp is not None and exp <= 0:
        add(-0.5, f"our 20-day outlook expects {exp:+.1f}%")

    # analysts' forecast
    up = _num(co.get("upside_pct"))
    if up is not None and (co.get("analysts") or 0) >= 3:
        if up >= 15:
            add(1, f"analysts' mean target is {up:.0f}% above the price ({co['analysts']} analysts)")
        elif up >= 7:
            add(0.5, f"analysts' mean target is {up:.0f}% above the price ({co['analysts']} analysts)")
        elif up <= -5:
            add(-1, f"analysts' mean target is {abs(up):.0f}% below the price")
    rating = (co.get("rating") or "").lower()
    if rating in ("buy", "strong buy") and (co.get("analysts") or 0) >= 5:
        add(0.5, f"consensus rating: {rating}")
    elif rating in ("sell", "strong sell", "underperform"):
        add(-1, f"consensus rating: {rating}")

    # growth: the SEC filing first, Yahoo's figure if there's no filing
    rev, eps = _num(sec.get("revenue_yoy")), _num(sec.get("eps_yoy"))
    if rev is None and _num(gr.get("revenue_growth")) is not None:
        rev = gr["revenue_growth"] * 100
    if rev is not None and rev >= 5:
        add(0.5, f"revenue {rev:+.0f}% on a year earlier")
    elif rev is not None and rev < 0 and (eps is None or eps < 0):
        add(-1, f"shrinking: revenue {rev:+.0f}%" + (f", EPS {eps:+.0f}%" if eps is not None else ""))
    om, om0 = _num(sec.get("operating_margin")), _num(sec.get("operating_margin_year_ago"))
    if om is not None and om0 is not None and om0 - om > 5:
        add(-1, f"operating margin down {om0 - om:.1f} points on a year ago")

    # balance sheet and cash flow
    cash, debt = _num(bal.get("total_cash")), _num(bal.get("total_debt"))
    if cash is not None and debt is not None and cash > debt:
        add(0.5, f"net cash of {_money(cash - debt)}")
    de, cr, fcf = _num(bal.get("debt_to_equity")), _num(bal.get("current_ratio")), _num(bal.get("free_cashflow"))
    if de is not None and de > 200:
        add(-0.5, f"debt is {de / 100:.1f}× equity")
    if cr is not None and cr < 0.8:
        add(-0.5, f"current ratio {cr:.2f}: short-term bills exceed short-term assets")
    if fcf is not None and fcf < 0:
        add(-0.5, f"negative free cash flow ({_money(fcf)} over the last year)")

    # today's activity
    act = ev.get("activity")
    if act and act.get("hot"):
        if style == "strength" and act["change_pct"] > 0:
            add(0.5, f"heavy buying today: {act['rvol']:.1f}× normal volume, {act['change_pct']:+.1f}%")
        elif act["change_pct"] < 0:
            risks.append(f"heavy selling today: {act['rvol']:.1f}× normal volume, {act['change_pct']:+.1f}%")

    # risks named, but only the last one is scored
    fpe = _num(co.get("forward_pe"))
    if fpe is not None and fpe > 60:
        risks.append(f"expensive: {fpe:.0f}× next year's earnings")
    days = ev.get("earnings_days")
    if days is not None and 0 <= days <= EARNINGS_SOON:
        risks.append(f"results due {ev['earnings_date']} ({days} day{'s' if days != 1 else ''}): the price can gap either way")
    cap = _num(co.get("market_cap"))
    if cap is not None and cap < SMALL_CAP:
        add(-0.5, f"smaller company ({_money(cap)} market cap): bigger swings, thinner coverage")
    if veto:
        risks.insert(0, f"red flag: {veto}")

    score = round(score, 1)
    return {"qualifies": veto is None and tone == "good" and score >= QUALIFY, "score": score, "style": style,
            "reasons": reasons, "risks": risks, "veto": veto}


def fingerprint(ev: dict, a: dict) -> str:
    """What a write-up depends on. Claude is asked again only when this changes (a new style, a whole point of score,
    a new quarter, a new filing flag, a new rating or results date), not on every price tick or headline."""
    sec, co = ev.get("sec") or {}, ev.get("company") or {}
    key = {"style": a["style"], "score": math.floor(a["score"]), "period": sec.get("period_end"),
           "flags": len(sec.get("red_flags") or []), "rating": co.get("rating"), "earnings": ev.get("earnings_date")}
    return hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:16]
